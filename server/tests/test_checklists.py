from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.checklists import CABRI_CHECKLISTS, ChecklistStore, get_checklist
from app.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    async def _fail_send(self, request: httpx.Request, *args, **kwargs):
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_send)


def test_cabri_checklists_cover_all_flight_phases():
    ids = [c.id for c in CABRI_CHECKLISTS]
    for expected in ("preflight", "engine_start", "runup_clutch", "hover_taxi", "takeoff", "landing", "shutdown", "emergency"):
        assert expected in ids
    assert all(len(c.items) >= 5 for c in CABRI_CHECKLISTS)


def test_checklist_store_toggles_advances_cursor_and_resets(tmp_path: Path):
    store = ChecklistStore(tmp_path)
    cl = get_checklist("preflight")

    # Toggle item 0 -> checks item 0 and suggests next unchecked item 1
    res = store.toggle_item("preflight", 0)
    assert res["checked"] == [0]
    assert res["completed_count"] == 1
    assert res["all_done"] is False
    assert res["next_cursor"] == 1

    # Toggle all remaining items -> all_done becomes True
    for idx in range(1, len(cl.items)):
        res = store.toggle_item("preflight", idx)
    assert res["all_done"] is True
    assert res["completed_count"] == len(cl.items)

    # Reset clears all ticks
    reset = store.reset_list("preflight")
    assert reset["checked"] == []
    assert reset["all_done"] is False


def test_api_checklists_toggle_render_and_profile_isolation(tmp_path: Path):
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

    lists = client.get("/api/v1/checklists", headers=headers)
    assert lists.status_code == 200
    assert len(lists.json()["checklists"]) == 8

    # Render checklist screen before and after toggling item 0
    s_before = client.get("/api/v1/screen/checklist?list_id=preflight&cursor=0&orientation=portrait", headers=headers)
    assert s_before.status_code == 200 and len(s_before.content) == 48000

    tog = client.post("/api/v1/checklists/preflight/toggle?item=0", headers=headers)
    assert tog.status_code == 200
    assert tog.json()["checked"] == [0]
    assert tog.json()["next_cursor"] == 1

    s_after = client.get("/api/v1/screen/checklist?list_id=preflight&cursor=1&orientation=portrait", headers=headers)
    assert s_after.status_code == 200 and len(s_after.content) == 48000
    assert s_after.content != s_before.content

    # Landscape orientation renders cleanly too
    s_land = client.get("/api/v1/screen/checklist?list_id=emergency&cursor=0&orientation=landscape", headers=headers)
    assert s_land.status_code == 200 and len(s_land.content) == 48000

    # Sandbox profile has isolated checklist state
    sandbox_lists = client.get("/api/v1/checklists", headers={**headers, "X-Profile-Id": "sandbox"}).json()
    sandbox_preflight = next(c for c in sandbox_lists["checklists"] if c["id"] == "preflight")
    assert sandbox_preflight["checked"] == []

    # Offline bundle includes checklists.json
    man = client.get("/api/v1/offline/manifest", headers=headers).json()
    assert any(a["name"] == "checklists.json" for a in man["assets"])
    cl_json = client.get("/api/v1/offline/asset/checklists.json", headers=headers)
    assert cl_json.status_code == 200 and "preflight" in cl_json.text
