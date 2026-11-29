from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.github_sync import GithubSyncService
from app.main import create_app
from app.models import ProgressLog, ProfileCreateRequest
from app.profiles import ProfileStore


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fail_send(self, request: httpx.Request, *args, **kwargs):
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_send)


def test_profile_store_seeds_defaults_migrates_legacy_and_isolates_dirs(tmp_path: Path):
    legacy = ProgressLog(completed_days=[1, 2, 3, 4, 5, 6], next_day=7)
    (tmp_path / "progress_log.json").write_text(legacy.model_dump_json(), encoding="utf-8")

    store = ProfileStore(tmp_path, default_github_repo="yaroslawaalice-W/cabri-g2-coach")
    profiles = store.list_profiles()
    ids = [p.id for p in profiles]
    assert ids == ["alice", "sandbox"]
    assert store.active_profile_id == "alice"
    assert store.get_profile("alice").sync_github is True
    assert store.get_profile("sandbox").sync_github is False

    # Legacy progress migrated into alice profile directory
    alice_prog = ProgressLog.model_validate_json(
        (store.profile_dir("alice") / "progress_log.json").read_text(encoding="utf-8")
    )
    assert alice_prog.next_day == 7

    # Create new custom profile and switch active
    created = store.create_or_update_profile(
        ProfileCreateRequest(id="serhii", display_name="Serhii", sync_github=False)
    )
    assert created.id == "serhii"
    store.set_active_profile("serhii")
    assert store.active_profile_id == "serhii"

    # Reject path-traversal IDs
    with pytest.raises(ValueError):
        ProfileCreateRequest(id="../evil", display_name="Evil")


async def test_github_sync_disabled_makes_zero_http_calls(tmp_path: Path):
    called = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal called
        called += 1
        return httpx.Response(200, json={})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GithubSyncService(
            "owner/repo",
            "ghp_secret",
            tmp_path,
            client=client,
            sync_enabled=False,
        )
        p1 = await svc.pull_progress(ProgressLog(next_day=1))
        merged, synced = await svc.push_progress(ProgressLog(completed_days=[1], next_day=2))

    assert called == 0
    assert p1.next_day == 1
    assert merged.next_day == 2
    assert synced is False


def test_api_profiles_isolation_settings_screen_and_emulator(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
    )
    client = TestClient(create_app(settings))
    headers = {"Authorization": "Bearer secret-tok"}

    # List default profiles
    listing = client.get("/api/v1/profiles", headers=headers)
    assert listing.status_code == 200
    data = listing.json()
    assert data["active_profile_id"] == "alice"
    assert {p["id"] for p in data["profiles"]} == {"alice", "sandbox"}

    # Create a new profile and select sandbox
    create = client.post(
        "/api/v1/profiles",
        json={"id": "guest", "display_name": "Guest Pilot", "sync_github": False},
        headers=headers,
    )
    assert create.status_code == 200
    assert create.json()["id"] == "guest"

    sel = client.post("/api/v1/profiles/sandbox/select", headers=headers)
    assert sel.status_code == 200 and sel.json()["active_profile_id"] == "sandbox"

    # Advance sandbox day 1 -> verify alice is untouched!
    h_alice_before = client.get("/api/v1/health", headers={**headers, "X-Profile-Id": "alice"}).json()
    done = client.post("/api/v1/lesson/complete", json={"day": 10}, headers=headers)
    assert done.status_code == 200 and done.json()["next_day"] == 11
    h_sandbox = client.get("/api/v1/health", headers=headers).json()
    h_alice_after = client.get("/api/v1/health", headers={**headers, "X-Profile-Id": "alice"}).json()
    assert h_sandbox["active_profile_id"] == "sandbox"
    assert h_sandbox["next_day"] == 11
    assert h_alice_after["next_day"] == h_alice_before["next_day"]

    # Reset sandbox profile
    reset = client.post("/api/v1/profiles/sandbox/reset", headers=headers)
    assert reset.status_code == 200 and reset.json()["next_day"] == 1

    # E-ink Settings screen in portrait & landscape
    s_port = client.get(
        "/api/v1/screen/settings?orientation=portrait&wifi_ssid=HomeWiFi&bridge_url=https://cabri.oliebol.synology.me&sound=true",
        headers=headers,
    )
    assert s_port.status_code == 200 and len(s_port.content) == 48000
    s_land = client.get("/api/v1/screen/settings?orientation=landscape", headers=headers)
    assert s_land.status_code == 200 and len(s_land.content) == 48000

    # CORS allows X-Profile-Id header
    pre = client.options(
        "/api/v1/profiles",
        headers={
            "Origin": "http://localhost:5173",
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization, X-Profile-Id",
        },
    )
    assert pre.status_code == 200

    # Emulator includes Settings page controls (Wi-Fi selector, Bridge URL, Profiles)
    emu = client.get("/emulator")
    assert emu.status_code == 200
    assert 'id="settingsModal"' in emu.text
    assert 'id="wifiSsidSelect"' in emu.text
    assert 'id="wifiPasswordInput"' in emu.text
    assert 'id="profileList"' in emu.text
