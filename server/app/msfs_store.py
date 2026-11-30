import os
import tempfile
from datetime import datetime, timezone
from pathlib import Path
from pydantic import ValidationError
from app.models import SESSION_ID_RE, MsfsFlightDebrief, MsfsFlightSummary


def _parse_utc_epoch(iso_ts: str) -> float:
    """Parse an ISO-8601 timestamp to UTC epoch seconds, returning 0.0 if malformed."""
    try:
        dt = datetime.fromisoformat(iso_ts.strip().replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.timestamp()
    except ValueError:
        return 0.0


def _sort_key(debrief: MsfsFlightDebrief) -> tuple[float, str, str]:
    return (_parse_utc_epoch(debrief.started_at_utc), debrief.started_at_utc, debrief.session_id)


class MsfsFlightStore:
    """Per-profile store of synced MSFS 2024 flight debrief JSON records."""

    def __init__(self, profile_dir: Path, max_flights: int = 50):
        self.profile_dir = profile_dir
        self.flights_dir = profile_dir / "msfs_flights"
        self.max_flights = max(1, max_flights)

    def _session_path(self, session_id: str) -> Path:
        if not isinstance(session_id, str) or not SESSION_ID_RE.fullmatch(session_id):
            raise ValueError(f"Invalid session_id: {session_id!r}")
        base = self.flights_dir.resolve()
        target = (base / f"{session_id}.json").resolve()
        if target.parent != base:
            raise ValueError(f"Session path escapes flights directory: {session_id!r}")
        return target

    def _load_all_sorted(self) -> list[MsfsFlightDebrief]:
        if not self.flights_dir.exists():
            return []
        records: list[MsfsFlightDebrief] = []
        for path in self.flights_dir.glob("*.json"):
            try:
                records.append(MsfsFlightDebrief.model_validate_json(path.read_text(encoding="utf-8")))
            except (OSError, ValueError, ValidationError):
                continue
        records.sort(key=_sort_key, reverse=True)
        return records

    def _enforce_retention(self) -> None:
        records = self._load_all_sorted()
        for stale in records[self.max_flights :]:
            try:
                self._session_path(stale.session_id).unlink(missing_ok=True)
            except (OSError, ValueError):
                pass

    def save(self, debrief: MsfsFlightDebrief) -> MsfsFlightDebrief:
        """Atomically persist a flight debrief and enforce max retention count."""
        self.flights_dir.mkdir(parents=True, exist_ok=True)
        target = self._session_path(debrief.session_id)
        payload = debrief.model_dump_json(indent=2) + "\n"

        tmp_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                mode="w",
                encoding="utf-8",
                dir=self.flights_dir,
                prefix=f".{debrief.session_id}.",
                suffix=".tmp",
                delete=False,
            ) as tmp:
                tmp_path = Path(tmp.name)
                tmp.write(payload)
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp_path, target)
        finally:
            if tmp_path is not None and tmp_path.exists():
                tmp_path.unlink(missing_ok=True)

        self._enforce_retention()
        return debrief

    def list_debriefs(self, limit: int = 20) -> list[MsfsFlightDebrief]:
        """Return stored flight debriefs ordered newest-first by started_at_utc."""
        if limit <= 0:
            return []
        return self._load_all_sorted()[:limit]

    def list_summaries(self, limit: int = 20) -> list[MsfsFlightSummary]:
        """Return compact flight summaries ordered newest-first by started_at_utc."""
        return [
            MsfsFlightSummary(
                session_id=d.session_id,
                started_at_utc=d.started_at_utc,
                ended_at_utc=d.ended_at_utc,
                duration_s=d.duration_s,
                airborne_s=d.airborne_s,
                aircraft_title=d.aircraft_title,
                airport_icao=d.airport_icao,
                overall_score=d.overall_score,
                inferred_rwy=d.ehle.inferred_rwy,
                weak_spot_count=len(d.detected_weak_spots),
                touchdown_count=len(d.touchdowns),
                hover_count=len(d.hover_segments),
            )
            for d in self.list_debriefs(limit=limit)
        ]

    def get_latest(self) -> MsfsFlightDebrief | None:
        """Return the most recent flight debrief by started_at_utc, or None if empty."""
        records = self._load_all_sorted()
        return records[0] if records else None

    def get_by_id(self, session_id: str) -> MsfsFlightDebrief | None:
        """Load a specific flight debrief by validated session_id, or None if missing/corrupt."""
        target = self._session_path(session_id)
        if not target.exists():
            return None
        try:
            return MsfsFlightDebrief.model_validate_json(target.read_text(encoding="utf-8"))
        except (OSError, ValueError, ValidationError):
            return None

    def count(self) -> int:
        """Return the number of valid stored flight debriefs."""
        return len(self._load_all_sorted())
