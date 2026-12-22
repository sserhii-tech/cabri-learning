from __future__ import annotations

import hashlib
import json
import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path

from pydantic import BaseModel, Field

from app.gemini_service import validate_quiz_quality
from app.models import LessonData, ProgressLog, QuizData
from app.poh_focus import ACTIVE_FOCUS_VERSION

_SAFE_AUDIO_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,96}\Z")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def _atomic_write_bytes(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + f".{uuid.uuid4().hex[:8]}.tmp")
    try:
        tmp.write_bytes(data)
        os.replace(tmp, path)
    finally:
        if tmp.exists():
            try:
                tmp.unlink()
            except OSError:
                pass


def _atomic_write_text(path: Path, text: str) -> None:
    _atomic_write_bytes(path, text.encode("utf-8"))


def compute_context_signature(
    progress: ProgressLog,
    latest_flight_id: str | None = None,
    rwy: str | None = None,
    focus_version: str = ACTIVE_FOCUS_VERSION,
) -> str:
    """Compact digest of the learning state that influences lesson/quiz adaptation."""
    payload = {
        "next_day": progress.next_day,
        "completed_days": sorted(progress.completed_days),
        "weak_spots": progress.weak_spots_to_drill,
        "quiz_count": len(progress.quiz_history),
        "last_quiz": progress.quiz_history[-1].model_dump() if progress.quiz_history else None,
        "latest_flight_id": latest_flight_id or "",
        "rwy": rwy or "",
        "focus_version": focus_version or "",
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()[:16]


class PrefetchedLessonRecord(BaseModel):
    lesson: LessonData
    generated_at: str = Field(default_factory=_utc_now_iso)
    context_sig: str = ""
    focus_version: str = ""
    stale: bool = False


class QueuedQuizRecord(BaseModel):
    slot_id: str = Field(default_factory=lambda: uuid.uuid4().hex[:10])
    count: int
    quiz: QuizData
    generated_at: str = Field(default_factory=_utc_now_iso)
    context_sig: str = ""
    focus_version: str = ""
    stale: bool = False


class QuizQueueState(BaseModel):
    items: list[QueuedQuizRecord] = Field(default_factory=list)
    updated_at: str = Field(default_factory=_utc_now_iso)


class PrefetchStore:
    """Atomic, isolated per-profile disk cache for pre-generated lessons and adaptive quiz queues."""

    def __init__(self, profile_dir: Path):
        self.root = profile_dir / "prefetch"
        self.lessons_dir = self.root / "lessons"
        self.quiz_queue_path = self.root / "quiz_queue.json"
        self.lessons_dir.mkdir(parents=True, exist_ok=True)

    # ── Lessons ──────────────────────────────────────────────────────────

    def _lesson_path(self, day: int) -> Path:
        return self.lessons_dir / f"day_{day:03d}.json"

    def get_lesson_record(self, day: int) -> PrefetchedLessonRecord | None:
        path = self._lesson_path(day)
        if not path.exists():
            return None
        try:
            return PrefetchedLessonRecord.model_validate_json(path.read_text(encoding="utf-8"))
        except Exception:
            return None

    def get_lesson(self, day: int) -> LessonData | None:
        rec = self.get_lesson_record(day)
        return rec.lesson if rec is not None else None

    def save_lesson(
        self,
        lesson: LessonData,
        context_sig: str = "",
        stale: bool = False,
        focus_version: str = "",
    ) -> None:
        rec = PrefetchedLessonRecord(
            lesson=lesson,
            context_sig=context_sig,
            focus_version=focus_version,
            stale=stale,
        )
        _atomic_write_text(self._lesson_path(lesson.day), rec.model_dump_json(indent=2))

    def mark_lessons_stale(self, min_day: int) -> int:
        """Flag future pre-generated lessons (>= min_day) as stale so background worker refreshes them."""
        marked = 0
        for path in sorted(self.lessons_dir.glob("day_*.json")):
            try:
                rec = PrefetchedLessonRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.lesson.day >= min_day and not rec.stale:
                rec.stale = True
                _atomic_write_text(path, rec.model_dump_json(indent=2))
                marked += 1
        return marked

    def delete_lesson(self, day: int) -> None:
        path = self._lesson_path(day)
        if path.exists():
            try:
                path.unlink()
            except OSError:
                pass

    def prune_lessons(self, min_day: int, max_day: int | None = None) -> None:
        for path in list(self.lessons_dir.glob("day_*.json")):
            try:
                rec = PrefetchedLessonRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:
                try:
                    path.unlink()
                except OSError:
                    pass
                continue
            day = rec.lesson.day
            if day < min_day or (max_day is not None and day > max_day):
                try:
                    path.unlink()
                except OSError:
                    pass

    def list_lesson_records(self) -> list[PrefetchedLessonRecord]:
        records: list[PrefetchedLessonRecord] = []
        for path in sorted(self.lessons_dir.glob("day_*.json")):
            try:
                records.append(PrefetchedLessonRecord.model_validate_json(path.read_text(encoding="utf-8")))
            except Exception:
                continue
        records.sort(key=lambda r: r.lesson.day)
        return records

    def clear(self) -> None:
        for path in list(self.lessons_dir.glob("day_*.json")):
            try:
                path.unlink()
            except OSError:
                pass
        if self.quiz_queue_path.exists():
            try:
                self.quiz_queue_path.unlink()
            except OSError:
                pass

    # ── Adaptive Quiz Queue ──────────────────────────────────────────────

    def load_quiz_queue(self) -> QuizQueueState:
        if not self.quiz_queue_path.exists():
            return QuizQueueState()
        try:
            return QuizQueueState.model_validate_json(self.quiz_queue_path.read_text(encoding="utf-8"))
        except Exception:
            return QuizQueueState()

    def save_quiz_queue(self, queue: QuizQueueState) -> None:
        queue.updated_at = _utc_now_iso()
        _atomic_write_text(self.quiz_queue_path, queue.model_dump_json(indent=2))

    def pop_quiz(self, count: int, expected_focus_version: str | None = None) -> QuizData | None:
        """Pop the best matching pre-generated quiz (preferring fresh, rejecting outdated focus or corrupted quizzes)."""
        queue = self.load_quiz_queue()
        changed = False
        cleaned: list[QueuedQuizRecord] = []
        for item in queue.items:
            try:
                validate_quiz_quality(item.quiz)
            except ValueError:
                changed = True
                continue
            cleaned.append(item)
        queue.items = cleaned

        def _focus_ok(item: QueuedQuizRecord) -> bool:
            return expected_focus_version is None or item.focus_version == expected_focus_version

        match_idx: int | None = None
        for idx, item in enumerate(queue.items):
            if item.count == count and not item.stale and _focus_ok(item):
                match_idx = idx
                break
        if match_idx is None:
            for idx, item in enumerate(queue.items):
                if item.count == count and _focus_ok(item):
                    match_idx = idx
                    break
        if match_idx is None:
            if changed:
                self.save_quiz_queue(queue)
            return None
        chosen = queue.items.pop(match_idx)
        self.save_quiz_queue(queue)
        return chosen.quiz

    def append_quiz(
        self,
        quiz: QuizData,
        count: int,
        context_sig: str = "",
        max_items: int = 8,
        focus_version: str = "",
    ) -> QueuedQuizRecord:
        queue = self.load_quiz_queue()
        rec = QueuedQuizRecord(
            count=count,
            quiz=quiz,
            context_sig=context_sig,
            focus_version=focus_version,
            stale=False,
        )
        queue.items.append(rec)
        if len(queue.items) > max_items:
            queue.items = queue.items[-max_items:]
        self.save_quiz_queue(queue)
        return rec

    def replace_quiz_slot(
        self,
        slot_id: str,
        quiz: QuizData,
        count: int,
        context_sig: str = "",
        focus_version: str = "",
    ) -> bool:
        """Replace a stale queued quiz in-place with an updated version adapted to new weak spots."""
        queue = self.load_quiz_queue()
        for idx, item in enumerate(queue.items):
            if item.slot_id == slot_id:
                queue.items[idx] = QueuedQuizRecord(
                    slot_id=slot_id,
                    count=count,
                    quiz=quiz,
                    context_sig=context_sig,
                    focus_version=focus_version,
                    stale=False,
                )
                self.save_quiz_queue(queue)
                return True
        return False

    def mark_quizzes_stale(self) -> int:
        """Mark all currently queued quizzes stale so background worker incrementally updates them."""
        queue = self.load_quiz_queue()
        marked = 0
        for item in queue.items:
            if not item.stale:
                item.stale = True
                marked += 1
        if marked:
            self.save_quiz_queue(queue)
        return marked

    def mark_outdated_focus_stale(self, expected_focus_version: str) -> tuple[int, int]:
        """Flag cached lessons and quizzes generated under a different curriculum focus as stale."""
        lessons_marked = 0
        for path in sorted(self.lessons_dir.glob("day_*.json")):
            try:
                rec = PrefetchedLessonRecord.model_validate_json(path.read_text(encoding="utf-8"))
            except Exception:
                continue
            if rec.focus_version != expected_focus_version and not rec.stale:
                rec.stale = True
                _atomic_write_text(path, rec.model_dump_json(indent=2))
                lessons_marked += 1

        queue = self.load_quiz_queue()
        quizzes_marked = 0
        for item in queue.items:
            if item.focus_version != expected_focus_version and not item.stale:
                item.stale = True
                quizzes_marked += 1
        if quizzes_marked:
            self.save_quiz_queue(queue)
        return lessons_marked, quizzes_marked

    def queued_concepts(self, exclude_slot_id: str | None = None) -> list[str]:
        """Collect concepts already covered by other queued quizzes so newly generated quizzes stay diverse."""
        queue = self.load_quiz_queue()
        seen: set[str] = set()
        out: list[str] = []
        for item in queue.items:
            if exclude_slot_id and item.slot_id == exclude_slot_id:
                continue
            for q in item.quiz.questions:
                c = " ".join(q.concept.split()).strip()
                key = c.lower()
                if c and key not in seen:
                    seen.add(key)
                    out.append(c)
        return out

    def status_summary(self) -> dict:
        lessons = self.list_lesson_records()
        queue = self.load_quiz_queue()
        fresh_q = sum(1 for i in queue.items if not i.stale)
        stale_q = sum(1 for i in queue.items if i.stale)
        return {
            "ready_lesson_days": [r.lesson.day for r in lessons],
            "ready_lessons": len(lessons),
            "queued_quizzes": len(queue.items),
            "fresh_quizzes": fresh_q,
            "stale_quizzes": stale_q,
            "updated_at": queue.updated_at,
        }


def coach_tts_cache_key(text: str) -> str:
    """Stable disk-safe cache key for a short spoken TTS phrase."""
    norm = " ".join((text or "").split()).strip().lower()
    digest = hashlib.sha256(norm.encode("utf-8")).hexdigest()[:14]
    return f"tts_{digest}"


class StaticAudioCache:
    """Persistent disk cache for reusable static PCM16 clips (EHLE ATIS, RT examples & Live Coach cues)."""

    def __init__(self, cache_dir: Path, max_files: int = 160):
        self.cache_dir = cache_dir
        self.max_files = max_files
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    def _path_for(self, audio_id: str) -> Path | None:
        if not _SAFE_AUDIO_ID_RE.fullmatch(audio_id):
            return None
        return self.cache_dir / f"{audio_id}.v2.pcm"

    def get(self, audio_id: str) -> bytes | None:
        path = self._path_for(audio_id)
        if path is None or not path.exists():
            return None
        try:
            data = path.read_bytes()
            return data if data else None
        except OSError:
            return None

    def put(self, audio_id: str, pcm: bytes) -> None:
        if not pcm:
            return
        path = self._path_for(audio_id)
        if path is None:
            return
        _atomic_write_bytes(path, pcm)
        self._prune()

    def has(self, audio_id: str) -> bool:
        path = self._path_for(audio_id)
        return path is not None and path.exists()

    def _prune(self) -> None:
        files = sorted(self.cache_dir.glob("*.pcm"), key=lambda p: p.stat().st_mtime, reverse=True)
        for old in files[self.max_files :]:
            try:
                old.unlink()
            except OSError:
                pass
