import os
import tempfile
from pathlib import Path
from typing import Literal
from pydantic import ValidationError
from app.models import MissionEvaluation, MissionState
from app.msfs_store import _parse_utc_epoch


class MissionStore:
    """Per-profile atomic JSON store for armed mission selection and evaluations."""

    def __init__(self, profile_dir: Path):
        self.profile_dir = profile_dir
        self.state_path = profile_dir / "mission_state.json"

    def load(self) -> MissionState:
        """Load mission state from disk, returning empty MissionState if missing or corrupt."""
        if not self.state_path.exists():
            return MissionState()
        try:
            return MissionState.model_validate_json(self.state_path.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            return MissionState()

    def save(self, state: MissionState) -> MissionState:
        """Atomically persist mission state to mission_state.json."""
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        payload = state.model_dump_json(indent=2) + "\n"

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.profile_dir,
                prefix=".mission_state.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, self.state_path)
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        return state

    def set_armed(
        self,
        mission_id: str | None,
        rwy_override: Literal["auto", "05", "23"] | None = None,
    ) -> MissionState:
        """Update the armed mission id (and optional runway override) and persist."""
        state = self.load()
        state.armed_mission_id = mission_id
        if rwy_override is not None:
            state.rwy_override = rwy_override
        return self.save(state)

    def save_evaluation(
        self,
        session_id: str,
        evaluation: MissionEvaluation,
        valid_session_ids: set[str] | None = None,
    ) -> MissionState:
        """Store a mission evaluation, optionally pruning stale session keys, and persist."""
        state = self.load()
        state.evaluations[session_id] = evaluation
        if valid_session_ids is not None:
            keep = valid_session_ids | {session_id}
            state.evaluations = {sid: ev for sid, ev in state.evaluations.items() if sid in keep}
        return self.save(state)

    def get_evaluation(self, session_id: str) -> MissionEvaluation | None:
        """Return the saved evaluation for session_id, or None."""
        return self.load().evaluations.get(session_id)

    def latest_for_mission(self, mission_id: str) -> tuple[MissionEvaluation | None, int]:
        """Return (newest_evaluation_by_evaluated_at_utc, total_count) for mission_id."""
        matches = [ev for ev in self.load().evaluations.values() if ev.mission_id == mission_id]
        if not matches:
            return (None, 0)
        newest = max(
            matches,
            key=lambda ev: (_parse_utc_epoch(ev.evaluated_at_utc), ev.evaluated_at_utc, ev.session_id),
        )
        return (newest, len(matches))
