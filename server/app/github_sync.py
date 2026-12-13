import base64
from pathlib import Path
import time
import httpx
from app.models import ProgressLog, QuizHistoryItem


def merge_progress(local: ProgressLog, remote: ProgressLog) -> ProgressLog:
    completed = sorted(set(remote.completed_days) | set(local.completed_days))
    inferred_next = (max(completed) + 1) if completed else 1
    next_day = max(remote.next_day, local.next_day, inferred_next)

    seen_quizzes: set[tuple[str, str]] = set()
    merged_quizzes: list[QuizHistoryItem] = []
    for item in [*remote.quiz_history, *local.quiz_history]:
        key = (item.topic.strip(), item.score.strip())
        if key not in seen_quizzes:
            seen_quizzes.add(key)
            merged_quizzes.append(item)

    ordered_spots: dict[str, str] = {}
    for spot in [*remote.weak_spots_to_drill, *local.weak_spots_to_drill]:
        norm = spot.strip()
        if not norm:
            continue
        key = norm.lower()
        ordered_spots.pop(key, None)
        ordered_spots[key] = norm
    merged_spots = list(ordered_spots.values())[-12:]

    return ProgressLog(
        completed_days=completed,
        next_day=next_day,
        study_time_cet=local.study_time_cet or remote.study_time_cet,
        quiz_history=merged_quizzes,
        weak_spots_to_drill=merged_spots,
    )


class GithubSyncService:
    def __init__(
        self,
        repo: str,
        token: str,
        cache_dir: Path,
        client: httpx.AsyncClient | None = None,
        github_path: str = "progress_log.json",
        sync_enabled: bool = True,
        cache_seconds: int = 0,
    ):
        self.repo = repo
        self.token = token
        self.github_path = github_path.lstrip("/") or "progress_log.json"
        self.sync_enabled = sync_enabled and bool(repo)
        self.local_file = cache_dir / "progress_log.json"
        self._client = client
        self.cache_seconds = max(0, cache_seconds)
        self._cached_progress: ProgressLog | None = None
        self._last_pull_ts: float | None = None

    def invalidate_cache(self) -> None:
        self._cached_progress = None
        self._last_pull_ts = None

    def load_local(self, fallback: ProgressLog) -> ProgressLog:
        if self.local_file.exists():
            return ProgressLog.model_validate_json(self.local_file.read_text(encoding="utf-8"))
        return fallback

    def save_local(self, progress: ProgressLog) -> None:
        self.local_file.parent.mkdir(parents=True, exist_ok=True)
        self.local_file.write_text(progress.model_dump_json(indent=2) + "\n", encoding="utf-8")

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    def _contents_url(self) -> str:
        return f"https://api.github.com/repos/{self.repo}/contents/{self.github_path}"

    async def _fetch_remote(self) -> tuple[ProgressLog | None, str | None]:
        if not self.sync_enabled:
            return None, None
        url = self._contents_url()
        try:
            if self._client is not None:
                resp = await self._client.get(url, headers=self._headers(), timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(url, headers=self._headers())
            if resp.status_code != 200:
                return None, None
            payload = resp.json()
            decoded = base64.b64decode(payload["content"].replace("\n", "")).decode("utf-8")
            return ProgressLog.model_validate_json(decoded), payload.get("sha")
        except (httpx.HTTPError, ValueError, KeyError):
            return None, None

    async def pull_progress(self, fallback: ProgressLog, force_refresh: bool = False) -> ProgressLog:
        now = time.monotonic()
        if (
            not force_refresh
            and self.cache_seconds > 0
            and self._cached_progress is not None
            and self._last_pull_ts is not None
            and (now - self._last_pull_ts) < self.cache_seconds
        ):
            return self._cached_progress
        local = self.load_local(fallback)
        remote, _ = await self._fetch_remote()
        merged = merge_progress(local, remote) if remote else local
        self.save_local(merged)
        self._cached_progress = merged
        self._last_pull_ts = now
        return merged

    async def push_progress(self, local_update: ProgressLog) -> tuple[ProgressLog, bool]:
        current_local = self.load_local(local_update)
        combined = merge_progress(local_update, current_local)
        remote, sha = await self._fetch_remote()
        merged = merge_progress(combined, remote) if remote else combined
        self.save_local(merged)
        self._cached_progress = merged
        self._last_pull_ts = time.monotonic()

        if not self.sync_enabled or not self.token:
            return merged, False

        url = self._contents_url()
        content_b64 = base64.b64encode((merged.model_dump_json(indent=2) + "\n").encode("utf-8")).decode("ascii")
        body: dict[str, object] = {
            "message": f"Update Cabri G2 progress (Next: Day {merged.next_day})",
            "content": content_b64,
        }
        if sha:
            body["sha"] = sha

        try:
            if self._client is not None:
                resp = await self._client.put(url, headers=self._headers(), json=body, timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.put(url, headers=self._headers(), json=body)
            return merged, resp.status_code in (200, 201)
        except httpx.HTTPError:
            return merged, False
