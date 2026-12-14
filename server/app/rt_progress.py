from __future__ import annotations

import os
import re
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.rt_drills import RT_DRILL_IDS

_SCORE_RE = re.compile(r"\b(\d{1,2})\s*/\s*10\b")


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")


def parse_rt_grade_result(grade_text: str) -> tuple[Literal["PASS", "PRACTICE"], int | None]:
    """Extract (verdict, score_out_of_10) from an AI or mock RT drill grade transcript."""
    txt = (grade_text or "").strip()
    upper = txt.upper()

    score: int | None = None
    m = _SCORE_RE.search(txt)
    if m:
        val = int(m.group(1))
        if 0 <= val <= 10:
            score = val

    if "PRACTICE" in upper or "NEEDS WORK" in upper or "FAIL" in upper or "NO CALL" in upper:
        verdict: Literal["PASS", "PRACTICE"] = "PRACTICE"
    elif "PASS" in upper or "DRILL COMPLETE" in upper or "READBACK CORRECT" in upper:
        verdict = "PASS"
    elif score is not None:
        verdict = "PASS" if score >= 7 else "PRACTICE"
    else:
        verdict = "PRACTICE"

    if score is not None and score < 7 and verdict == "PASS" and "PASS" not in upper:
        verdict = "PRACTICE"
    return verdict, score


class RtStageProgress(BaseModel):
    drill_id: str
    stage_num: int = Field(ge=0, le=10)
    verdict: Literal["PASS", "PRACTICE"] = "PRACTICE"
    last_score: int | None = None
    best_score: int | None = None
    attempts: int = 0
    passed: bool = False
    last_practiced_utc: str = Field(default_factory=_utc_now_iso)


class RtProgressState(BaseModel):
    stages: dict[str, RtStageProgress] = Field(default_factory=dict)
    updated_at: str = Field(default_factory=_utc_now_iso)


class RtProgressStore:
    """Atomic, isolated per-profile disk store for 11-stage EHLE RT drill progress."""

    def __init__(self, profile_dir: Path):
        self.path = profile_dir / "rt_progress.json"

    def load(self) -> RtProgressState:
        if not self.path.exists():
            return RtProgressState()
        try:
            return RtProgressState.model_validate_json(self.path.read_text(encoding="utf-8"))
        except Exception:
            return RtProgressState()

    def save(self, state: RtProgressState) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        state.updated_at = _utc_now_iso()
        tmp = self.path.with_suffix(f".{uuid.uuid4().hex[:8]}.tmp")
        try:
            tmp.write_text(state.model_dump_json(indent=2), encoding="utf-8")
            os.replace(tmp, self.path)
        finally:
            if tmp.exists():
                try:
                    tmp.unlink()
                except OSError:
                    pass

    def record_result(
        self,
        drill_id: str,
        stage_num: int,
        verdict: Literal["PASS", "PRACTICE"],
        score: int | None = None,
    ) -> RtStageProgress:
        state = self.load()
        prev = state.stages.get(drill_id)
        attempts = (prev.attempts if prev else 0) + 1
        passed = bool((prev.passed if prev else False) or verdict == "PASS")
        best_score = prev.best_score if prev else None
        if score is not None:
            best_score = score if best_score is None else max(best_score, score)
        rec = RtStageProgress(
            drill_id=drill_id,
            stage_num=stage_num,
            verdict=verdict,
            last_score=score,
            best_score=best_score,
            attempts=attempts,
            passed=passed,
            last_practiced_utc=_utc_now_iso(),
        )
        state.stages[drill_id] = rec
        self.save(state)
        return rec

    def summary(self) -> dict:
        state = self.load()
        passed = sum(1 for did in RT_DRILL_IDS if state.stages.get(did) and state.stages[did].passed)
        practiced = sum(1 for did in RT_DRILL_IDS if did in state.stages)
        total_attempts = sum(r.attempts for r in state.stages.values())
        return {
            "passed_count": passed,
            "practiced_count": practiced,
            "total_stages": len(RT_DRILL_IDS),
            "total_attempts": total_attempts,
            "stages": {k: v.model_dump() for k, v in state.stages.items()},
        }
