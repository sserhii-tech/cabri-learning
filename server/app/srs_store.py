from __future__ import annotations

import os
import random
import re
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

RECENT_QUESTION_CAP = 40
MAX_STEMS_PER_CONCEPT = 3
FIRST_CORRECT_COOLDOWN_QUIZZES = 2
FIRST_CORRECT_COOLDOWN_HOURS = 24
GRADUATED_MIN_DAYS = 7
GRADUATED_MAX_DAYS = 14
LONG_TERM_MIN_DAYS = 21
LONG_TERM_MAX_DAYS = 30

_STOPWORDS = frozenset(
    {
        "a",
        "an",
        "and",
        "are",
        "as",
        "at",
        "be",
        "by",
        "cabri",
        "do",
        "does",
        "for",
        "from",
        "g2",
        "helicopter",
        "how",
        "if",
        "in",
        "into",
        "is",
        "it",
        "its",
        "of",
        "on",
        "or",
        "should",
        "that",
        "the",
        "their",
        "this",
        "to",
        "what",
        "when",
        "where",
        "which",
        "while",
        "why",
        "with",
        "you",
        "your",
    }
)


def _utc_now(now: datetime | None = None) -> datetime:
    if now is None:
        return datetime.now(timezone.utc)
    if now.tzinfo is None:
        return now.replace(tzinfo=timezone.utc)
    return now.astimezone(timezone.utc)


def _to_iso(dt: datetime) -> str:
    return _utc_now(dt).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _parse_iso(val: str) -> datetime | None:
    if not val:
        return None
    try:
        return datetime.fromisoformat(val.replace("Z", "+00:00")).astimezone(timezone.utc)
    except ValueError:
        return None


def _atomic_write_text(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_text(text, encoding="utf-8")
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def normalize_concept_key(text: str) -> str:
    cleaned = re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()
    return " ".join(cleaned.split())


def content_tokens(text: str) -> frozenset[str]:
    raw = re.findall(r"[a-z0-9]+", (text or "").lower())
    return frozenset(tok for tok in raw if tok not in _STOPWORDS and (len(tok) > 1 or tok.isdigit()))


def concepts_match(a: str, b: str) -> bool:
    """True when two concept labels refer to the same topic (exact or high token overlap)."""
    ka = normalize_concept_key(a)
    kb = normalize_concept_key(b)
    if not ka or not kb:
        return False
    if ka == kb:
        return True
    ta = content_tokens(ka)
    tb = content_tokens(kb)
    if not ta or not tb:
        return False
    inter = len(ta & tb)
    if inter == 0:
        return False
    union = len(ta | tb)
    jaccard = inter / union
    if jaccard >= 0.6:
        return True
    smaller = min(len(ta), len(tb))
    if smaller >= 2 and (inter / smaller) >= 0.8:
        return True
    return False


def stem_similarity(a: str, b: str) -> float:
    """Content-token Jaccard similarity between two question stems (0.0 .. 1.0)."""
    ta = content_tokens(a)
    tb = content_tokens(b)
    if len(ta) < 4 or len(tb) < 4:
        return 0.0
    union = len(ta | tb)
    return (len(ta & tb) / union) if union else 0.0


class SrsConceptRecord(BaseModel):
    key: str
    label: str
    streak: int = 0
    total_correct: int = 0
    total_missed: int = 0
    cooldown_until_quiz: int = 0
    due_after_utc: str = ""
    last_seen_utc: str = ""
    last_stems: list[str] = Field(default_factory=list)
    status: Literal["active_weak", "cooling_down", "graduated"] = "active_weak"


class RecentQuestionRecord(BaseModel):
    concept: str
    stem: str
    asked_at_utc: str


class SrsState(BaseModel):
    quizzes_completed: int = 0
    concepts: dict[str, SrsConceptRecord] = Field(default_factory=dict)
    recent_questions: list[RecentQuestionRecord] = Field(default_factory=list)
    updated_at: str = Field(default_factory=lambda: _to_iso(datetime.now(timezone.utc)))


@dataclass(frozen=True)
class DueConceptTarget:
    label: str
    status: str
    streak: int
    previous_stems: tuple[str, ...]


@dataclass(frozen=True)
class QuizSrsPlan:
    due_targets: tuple[DueConceptTarget, ...]
    suppressed_concepts: tuple[str, ...]
    recent_stems: tuple[str, ...]


def max_weak_spots_for_quiz(count: int) -> int:
    """Hard cap on weak-spot / SRS review slots per quiz (~20%, max 3)."""
    if count <= 4:
        return 1
    if count <= 10:
        return 2
    return 3


class SrsStore:
    """Per-profile spaced-repetition scheduler and recent-question history store."""

    def __init__(self, profile_dir: Path, rng: random.Random | None = None):
        self.path = profile_dir / "srs_state.json"
        self._rng = rng or random.Random()

    def load(self) -> SrsState:
        if not self.path.exists():
            return SrsState()
        try:
            return SrsState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except Exception:
            return SrsState()

    def save(self, state: SrsState, now: datetime | None = None) -> None:
        state.updated_at = _to_iso(_utc_now(now))
        _atomic_write_text(self.path, state.model_dump_json(indent=2))

    def clear(self) -> None:
        if self.path.exists():
            try:
                self.path.unlink()
            except OSError:
                pass

    @staticmethod
    def _find_record(state: SrsState, concept_label: str) -> SrsConceptRecord | None:
        key = normalize_concept_key(concept_label)
        if not key:
            return None
        if key in state.concepts:
            return state.concepts[key]
        for rec in state.concepts.values():
            if concepts_match(rec.label, concept_label):
                return rec
        return None

    @staticmethod
    def _append_stem(rec: SrsConceptRecord, stem: str) -> None:
        cleaned = " ".join((stem or "").split()).strip()
        if not cleaned:
            return
        if cleaned in rec.last_stems:
            rec.last_stems.remove(cleaned)
        rec.last_stems.append(cleaned)
        if len(rec.last_stems) > MAX_STEMS_PER_CONCEPT:
            rec.last_stems = rec.last_stems[-MAX_STEMS_PER_CONCEPT:]

    def _sync_external_weak_spots_inplace(
        self,
        state: SrsState,
        external_weak_spots: list[str] | None,
    ) -> bool:
        """Seed untracked weak spots from progress_log.json without resurrecting cooling/graduated ones."""
        if not external_weak_spots:
            return False
        changed = False
        for raw in external_weak_spots:
            label = " ".join((raw or "").split()).strip()
            if not label:
                continue
            if self._find_record(state, label) is not None:
                continue
            key = normalize_concept_key(label)
            if not key:
                continue
            state.concepts[key] = SrsConceptRecord(
                key=key,
                label=label[:160],
                streak=0,
                status="active_weak",
            )
            changed = True
        return changed

    @staticmethod
    def _is_due(rec: SrsConceptRecord, quizzes_completed: int, now_dt: datetime) -> bool:
        if rec.status == "active_weak":
            due_dt = _parse_iso(rec.due_after_utc)
            return due_dt is None or now_dt >= due_dt
        if rec.status == "cooling_down":
            # Eligible again after EITHER 24h OR 2 intervening quizzes
            if quizzes_completed >= rec.cooldown_until_quiz:
                return True
            due_dt = _parse_iso(rec.due_after_utc)
            return due_dt is not None and now_dt >= due_dt
        # graduated: strictly time-based spaced-repetition check-in (7-14d, then 21-30d)
        due_dt = _parse_iso(rec.due_after_utc)
        return due_dt is not None and now_dt >= due_dt

    def record_quiz_outcome(
        self,
        *,
        missed: list[tuple[str, str]],
        correct: list[tuple[str, str]],
        external_weak_spots: list[str] | None = None,
        now: datetime | None = None,
    ) -> SrsState:
        """Update per-concept SRS streaks/cooldowns and append asked stems to recent history."""
        now_dt = _utc_now(now)
        now_iso = _to_iso(now_dt)
        state = self.load()
        self._sync_external_weak_spots_inplace(state, external_weak_spots)
        state.quizzes_completed += 1

        # Process correct answers first so if the same concept appears in both lists, missed wins
        for raw_concept, raw_stem in correct:
            label = " ".join((raw_concept or "").split()).strip()
            stem = " ".join((raw_stem or "").split()).strip()
            if not label:
                continue
            if stem:
                state.recent_questions.append(
                    RecentQuestionRecord(concept=label[:160], stem=stem[:320], asked_at_utc=now_iso)
                )
            rec = self._find_record(state, label)
            if rec is None:
                key = normalize_concept_key(label)
                if not key:
                    continue
                rec = SrsConceptRecord(
                    key=key,
                    label=label[:160],
                    streak=1,
                    total_correct=1,
                    cooldown_until_quiz=state.quizzes_completed + FIRST_CORRECT_COOLDOWN_QUIZZES,
                    due_after_utc=_to_iso(now_dt + timedelta(hours=FIRST_CORRECT_COOLDOWN_HOURS)),
                    last_seen_utc=now_iso,
                    status="cooling_down",
                )
                self._append_stem(rec, stem)
                state.concepts[key] = rec
                continue

            rec.streak += 1
            rec.total_correct += 1
            rec.last_seen_utc = now_iso
            self._append_stem(rec, stem)
            if rec.streak == 1:
                rec.status = "cooling_down"
                rec.cooldown_until_quiz = state.quizzes_completed + FIRST_CORRECT_COOLDOWN_QUIZZES
                rec.due_after_utc = _to_iso(now_dt + timedelta(hours=FIRST_CORRECT_COOLDOWN_HOURS))
            elif rec.streak == 2:
                rec.status = "graduated"
                snooze_days = self._rng.randint(GRADUATED_MIN_DAYS, GRADUATED_MAX_DAYS)
                rec.cooldown_until_quiz = 0
                rec.due_after_utc = _to_iso(now_dt + timedelta(days=snooze_days))
            else:
                rec.status = "graduated"
                snooze_days = self._rng.randint(LONG_TERM_MIN_DAYS, LONG_TERM_MAX_DAYS)
                rec.cooldown_until_quiz = 0
                rec.due_after_utc = _to_iso(now_dt + timedelta(days=snooze_days))

        for raw_concept, raw_stem in missed:
            label = " ".join((raw_concept or "").split()).strip()
            stem = " ".join((raw_stem or "").split()).strip()
            if not label:
                continue
            if stem:
                state.recent_questions.append(
                    RecentQuestionRecord(concept=label[:160], stem=stem[:320], asked_at_utc=now_iso)
                )
            rec = self._find_record(state, label)
            if rec is None:
                key = normalize_concept_key(label)
                if not key:
                    continue
                rec = SrsConceptRecord(key=key, label=label[:160])
                state.concepts[key] = rec
            rec.streak = 0
            rec.total_missed += 1
            rec.status = "active_weak"
            rec.cooldown_until_quiz = state.quizzes_completed
            rec.due_after_utc = ""
            rec.last_seen_utc = now_iso
            self._append_stem(rec, stem)

        if len(state.recent_questions) > RECENT_QUESTION_CAP:
            state.recent_questions = state.recent_questions[-RECENT_QUESTION_CAP:]

        self.save(state, now=now_dt)
        return state

    def build_quiz_plan(
        self,
        *,
        external_weak_spots: list[str] | None = None,
        count: int = 10,
        slot_index: int = 0,
        exclude_concepts: list[str] | None = None,
        now: datetime | None = None,
    ) -> QuizSrsPlan:
        """Select <=2 due weak/review targets for this quiz slot + list suppressed concepts & recent stems."""
        now_dt = _utc_now(now)
        state = self.load()
        if self._sync_external_weak_spots_inplace(state, external_weak_spots):
            self.save(state, now=now_dt)

        excluded = list(exclude_concepts or [])
        due_candidates: list[SrsConceptRecord] = []
        suppressed: list[str] = []

        for rec in state.concepts.values():
            if self._is_due(rec, state.quizzes_completed, now_dt):
                # Only treat as a review target if it has ever been missed (or seeded as active_weak)
                if rec.status == "active_weak" or rec.total_missed > 0:
                    due_candidates.append(rec)
            else:
                suppressed.append(rec.label)

        # Priority order: active_weak (oldest seen first) -> due cooling_down -> due graduated check-ins
        status_rank = {"active_weak": 0, "cooling_down": 1, "graduated": 2}
        due_candidates.sort(key=lambda r: (status_rank.get(r.status, 3), r.last_seen_utc or "", r.key))

        # Filter out concepts already covered in other queued quiz slots
        available_due = [
            rec for rec in due_candidates if not any(concepts_match(rec.label, ex) for ex in excluded)
        ]

        budget = max_weak_spots_for_quiz(count)
        chosen: list[SrsConceptRecord] = []
        if available_due:
            start = (slot_index * budget) % len(available_due)
            rotated = available_due[start:] + available_due[:start]
            chosen = rotated[:budget]

        # Any due weak spots NOT selected for this quiz go into suppressed so Gemini sticks to the cap
        chosen_keys = {r.key for r in chosen}
        for rec in due_candidates:
            if rec.key not in chosen_keys:
                suppressed.append(rec.label)

        # Also suppress recently asked concepts (last 15) unless explicitly chosen as due_targets
        for rq in reversed(state.recent_questions[-15:]):
            if any(concepts_match(rq.concept, c.label) for c in chosen):
                continue
            if not any(concepts_match(rq.concept, s) for s in suppressed):
                suppressed.append(rq.concept)

        due_targets = tuple(
            DueConceptTarget(
                label=rec.label,
                status=rec.status,
                streak=rec.streak,
                previous_stems=tuple(rec.last_stems),
            )
            for rec in chosen
        )
        recent_stems = tuple(rq.stem for rq in state.recent_questions[-RECENT_QUESTION_CAP:] if rq.stem)
        return QuizSrsPlan(
            due_targets=due_targets,
            suppressed_concepts=tuple(suppressed[:30]),
            recent_stems=recent_stems,
        )

    def summary(self, external_weak_spots: list[str] | None = None, now: datetime | None = None) -> dict:
        now_dt = _utc_now(now)
        state = self.load()
        if self._sync_external_weak_spots_inplace(state, external_weak_spots):
            self.save(state, now=now_dt)
        active = 0
        cooling = 0
        graduated = 0
        due_now = 0
        for rec in state.concepts.values():
            if rec.status == "active_weak":
                active += 1
            elif rec.status == "cooling_down":
                cooling += 1
            else:
                graduated += 1
            if (rec.status == "active_weak" or rec.total_missed > 0) and self._is_due(
                rec, state.quizzes_completed, now_dt
            ):
                due_now += 1
        return {
            "quizzes_completed": state.quizzes_completed,
            "active_weak": active,
            "cooling_down": cooling,
            "graduated": graduated,
            "due_now": due_now,
            "recent_questions": len(state.recent_questions),
        }
