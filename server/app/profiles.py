import json
import shutil
from pathlib import Path
from app.models import PROFILE_ID_RE, ProfileConfig, ProfileCreateRequest, ProgressLog


class ProfileStore:
    """Manages multiple isolated pilot profiles and their per-profile JSON directories."""

    def __init__(self, data_dir: Path, default_github_repo: str):
        self.data_dir = data_dir
        self.profiles_root = data_dir / "profiles"
        self.config_file = data_dir / "profiles.json"
        self.default_github_repo = default_github_repo
        self._profiles: dict[str, ProfileConfig] = {}
        self.active_profile_id: str = "alice"
        self._load_or_seed()

    def _load_or_seed(self) -> None:
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.profiles_root.mkdir(parents=True, exist_ok=True)
        if self.config_file.exists():
            try:
                raw = json.loads(self.config_file.read_text(encoding="utf-8"))
                loaded = [ProfileConfig.model_validate(item) for item in raw.get("profiles", [])]
                if loaded:
                    self._profiles = {p.id: p for p in loaded}
                    active = raw.get("active_profile_id", loaded[0].id)
                    self.active_profile_id = active if active in self._profiles else loaded[0].id
                    return
            except (ValueError, KeyError):
                pass

        # Default profiles: Alice (synced with her GitHub repo) + Sandbox (local JSON only)
        defaults = [
            ProfileConfig(
                id="alice",
                display_name="Alice (PPL-H)",
                sync_github=True,
                github_repo=self.default_github_repo,
                github_path="progress_log.json",
            ),
            ProfileConfig(
                id="sandbox",
                display_name="Sandbox (Local)",
                sync_github=False,
                github_repo="",
                github_path="progress_log.json",
            ),
        ]
        self._profiles = {p.id: p for p in defaults}
        self.active_profile_id = "alice"

        # Migrate legacy single-user progress_log.json into alice's profile dir if present
        legacy_prog = self.data_dir / "progress_log.json"
        alice_prog = self.profile_dir("alice") / "progress_log.json"
        if legacy_prog.exists() and not alice_prog.exists():
            shutil.copy2(legacy_prog, alice_prog)

        self._save()

    def _save(self) -> None:
        payload = {
            "active_profile_id": self.active_profile_id,
            "profiles": [p.model_dump() for p in self._profiles.values()],
        }
        self.config_file.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")

    def list_profiles(self) -> list[ProfileConfig]:
        return list(self._profiles.values())

    def get_profile(self, profile_id: str | None = None) -> ProfileConfig:
        pid = (profile_id or self.active_profile_id).strip().lower()
        if pid not in self._profiles:
            raise KeyError(f"Unknown profile: {pid}")
        return self._profiles[pid]

    def set_active_profile(self, profile_id: str) -> ProfileConfig:
        prof = self.get_profile(profile_id)
        self.active_profile_id = prof.id
        self._save()
        return prof

    def create_or_update_profile(self, req: ProfileCreateRequest) -> ProfileConfig:
        repo = req.github_repo.strip()
        if req.sync_github and not repo:
            repo = self.default_github_repo
        prof = ProfileConfig(
            id=req.id,
            display_name=req.display_name.strip() or req.id,
            sync_github=req.sync_github,
            github_repo=repo,
            github_path=req.github_path.strip() or "progress_log.json",
        )
        self._profiles[prof.id] = prof
        self.profile_dir(prof.id)
        self._save()
        return prof

    def profile_dir(self, profile_id: str) -> Path:
        pid = profile_id.strip().lower()
        if not PROFILE_ID_RE.fullmatch(pid):
            raise ValueError(f"Invalid profile id: {profile_id}")
        pdir = self.profiles_root / pid
        pdir.mkdir(parents=True, exist_ok=True)
        return pdir

    def reset_profile_progress(self, profile_id: str, initial: ProgressLog | None = None) -> ProgressLog:
        prof = self.get_profile(profile_id)
        fresh = initial or ProgressLog(completed_days=[], next_day=1)
        prog_file = self.profile_dir(prof.id) / "progress_log.json"
        prog_file.write_text(fresh.model_dump_json(indent=2) + "\n", encoding="utf-8")
        return fresh
