from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.ehle_weather import parse_ehle_metar
from app.gemini_service import GeminiCoachService
from app.main import create_app
from app.models import ProgressLog
from app.rt_drills import RT_DRILL_IDS, get_rt_drill, list_rt_drills


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    original_send = httpx.AsyncClient.send

    async def _guarded_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await original_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)


def _make_client(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
    )
    app = create_app(settings)
    return TestClient(app), {"Authorization": "Bearer secret-tok"}


def test_rt_drills_progression_adapts_to_rwy_05_and_23():
    wx23 = parse_ehle_metar("EHLE 131225Z 24011KT 9999 FEW030 10/04 Q1018")
    drills23 = list_rt_drills(wx23)
    assert len(drills23) == 11
    assert tuple(d.id for d in drills23) == RT_DRILL_IDS
    assert drills23[0].level_badge == "BASICS"
    assert drills23[9].level_badge == "URGENCY"
    assert drills23[10].level_badge == "MAYDAY"
    assert "RWY 23" in drills23[3].situation
    assert "right-hand" in drills23[2].situation.lower()
    assert "1018" in drills23[1].example_call
    # ATIS letter rotates deterministically from METAR UTC (12:25Z -> index 24 -> Y / Yankee)
    assert wx23.atis_letter == "Y"
    assert wx23.atis_phonetic == "Yankee"
    assert "Information Yankee" in wx23.atis_script
    assert "Information Yankee" in drills23[1].example_call
    assert "Information Yankee" in drills23[6].situation

    wx05 = parse_ehle_metar("EHLE 131225Z 06012KT 9999 FEW030 08/04 Q1004")
    drills05 = list_rt_drills(wx05)
    assert "RWY 05" in drills05[3].situation
    assert "left-hand" in drills05[2].situation.lower()
    assert "1004" in drills05[1].example_call

    assert get_rt_drill("pan_pan_urgency", wx23).stage_num == 9
    assert get_rt_drill("unknown_stage", wx23).id == "rt_basics"
    assert get_rt_drill(None, wx23).id == "rt_basics"


def test_rt_drill_endpoints_screens_example_audio_and_ptt_grading(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    # 1. Catalog endpoint
    resp = client.get("/api/v1/rt_drills", headers=headers)
    assert resp.status_code == 200
    body = resp.json()
    assert len(body["drills"]) == 11
    assert body["drills"][0]["id"] == "rt_basics"
    assert body["drills"][10]["id"] == "mayday_engine_failure"

    # 2. Screen endpoint across all 11 stages in both portrait and landscape
    for orient in ("portrait", "landscape"):
        for page in (0, 3, 9, 10):
            scr = client.get(f"/api/v1/screen/rt_drill?orientation={orient}&page={page}", headers=headers)
            assert scr.status_code == 200
            assert len(scr.content) == 48000
            assert scr.headers["X-Pixel-Format"] == "1bit"
            assert scr.headers["X-Orientation"] == orient
            assert scr.headers["X-Total-Pages"] == "11"

    # 3. Example spoken audio endpoint + PCM retrieval
    ex = client.post("/api/v1/rt_drills/0/example_audio", headers=headers)
    assert ex.status_code == 200
    ex_data = ex.json()
    assert ex_data["drill_id"] == "rt_basics"
    assert ex_data["audio_id"].startswith("rt_ex_rt_basics_")
    pcm = client.get(f"/api/v1/audio/{ex_data['audio_id']}", headers=headers)
    assert pcm.status_code == 200
    assert len(pcm.content) > 0 and len(pcm.content) % 2 == 0

    # 4. PTT voice grading with explicit drill_id (mock mode)
    ptt = client.post(
        "/api/v1/voice/ptt?mode=rt_drill&drill_id=pan_pan_urgency",
        content=b"RIFF0000WAVE",
        headers=headers,
    )
    assert ptt.status_code == 200
    ptt_json = ptt.json()
    assert "PAN-PAN" in ptt_json["transcript_summary"]
    assert "PH-HCC" in ptt_json["transcript_summary"]
    ptt_pcm = client.get(f"/api/v1/audio/{ptt_json['audio_id']}", headers=headers)
    assert ptt_pcm.status_code == 200 and len(ptt_pcm.content) > 0


@pytest.mark.asyncio
async def test_gemini_ptt_rt_drill_injects_scenario_context():
    captured_payloads: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_payloads.append(json.loads(request.content.decode("utf-8")))
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {"text": "Roger Mayday, PH-HCC. Good distress call — clear position and POB."}
                            ]
                        }
                    }
                ]
            },
        )

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            tts_model="gemini-2.5-flash-preview-tts",
            allow_mock=False,
            client=http_client,
        )
        wx = parse_ehle_metar("EHLE 131225Z 24011KT 9999 FEW030 10/04 Q1018")
        mayday = get_rt_drill("mayday_engine_failure", wx)
        reply_text, pages = await svc.answer_voice_ptt(
            b"RIFF0000WAVE",
            "rt_drill",
            ProgressLog(),
            "Cabri G2 CFI",
            weather=wx,
            rt_drill=mayday,
        )
        assert "Mayday" in reply_text
        assert len(pages) >= 1
        assert len(captured_payloads) == 1
        prompt_text = captured_payloads[0]["contents"][0]["parts"][0]["text"]
        assert "10. MAYDAY: ENGINE FAILURE" in prompt_text
        assert "PH-HCC" in prompt_text
        assert "MAYDAY, MAYDAY, MAYDAY" in prompt_text


def test_rt_drill_grade_endpoint_and_progress_viewer_screens(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        device_token="rt-grade-secret",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
    )
    app = create_app(settings)
    client = TestClient(app)
    headers = {"Authorization": "Bearer rt-grade-secret"}

    # Record a voice turn then press Grade via POST /api/v1/rt_drills/{stage_idx}/grade
    before_p0 = client.get("/api/v1/screen/progress?orientation=portrait&page=0", headers=headers).content
    before_p1 = client.get("/api/v1/screen/progress?orientation=portrait&page=1", headers=headers).content

    ptt = client.post(
        "/api/v1/voice/ptt?mode=rt_drill&drill_id=downwind_report&freq=twr",
        content=b"RIFF0000WAVE",
        headers=headers,
    )
    assert ptt.status_code == 200

    grade = client.post("/api/v1/rt_drills/3/grade?freq=twr", headers=headers)
    assert grade.status_code == 200
    g_data = grade.json()
    assert g_data["drill_complete"] is True
    assert g_data["drill_id"] == "downwind_report"
    assert g_data["verdict"] == "PASS"
    assert g_data["score"] == 9
    assert "RT GRADE" in g_data["summary"]

    # Grade screen renders as 48,000-byte 1-bit E-Ink frame with playable audio
    g_scr = client.get(
        f"/api/v1/screen/ptt?reply_id={g_data['reply_id']}&orientation=portrait",
        headers=headers,
    )
    assert g_scr.status_code == 200
    assert len(g_scr.content) == 48000
    assert g_scr.headers["X-Audio-Id"] == g_data["audio_id"]

    # Progress Viewer JSON includes persisted RT drill progress & isolates per profile
    prog_json = client.get("/api/v1/progress", headers=headers)
    assert prog_json.status_code == 200
    pj = prog_json.json()
    assert pj["total_days"] == 37
    assert pj["rt_progress"]["passed_count"] == 1
    assert pj["rt_progress"]["practiced_count"] == 1
    assert pj["rt_progress"]["stages"]["downwind_report"]["best_score"] == 9

    sandbox_prog = client.get("/api/v1/progress", headers={**headers, "X-Profile-Id": "sandbox"}).json()
    assert sandbox_prog["rt_progress"]["passed_count"] == 0

    for orient in ("portrait", "landscape"):
        for page in (0, 1):
            p_scr = client.get(
                f"/api/v1/screen/progress?orientation={orient}&page={page}",
                headers=headers,
            )
            assert p_scr.status_code == 200
            assert len(p_scr.content) == 48000
            assert p_scr.headers["X-Pixel-Format"] == "1bit"
            assert p_scr.headers["X-Orientation"] == orient
            assert p_scr.headers["X-Total-Pages"] == "2"

    # Rendered progress pages visually reflect the newly passed RT stage
    after_p0 = client.get("/api/v1/screen/progress?orientation=portrait&page=0", headers=headers).content
    after_p1 = client.get("/api/v1/screen/progress?orientation=portrait&page=1", headers=headers).content
    assert after_p0 != before_p0
    assert after_p1 != before_p1

    # Home screen now supports 7 categories (cursor=0..6)
    h6 = client.get("/api/v1/screen/home?orientation=portrait&cursor=6", headers=headers)
    assert h6.status_code == 200 and len(h6.content) == 48000


def test_rt_progress_store_parsing_persistence_and_corrupt_recovery(tmp_path: Path):
    from app.rt_progress import RtProgressStore, parse_rt_grade_result

    assert parse_rt_grade_result("## RT GRADE: PASS (9/10)") == ("PASS", 9)
    assert parse_rt_grade_result("## RT GRADE: PRACTICE (5/10)") == ("PRACTICE", 5)
    assert parse_rt_grade_result("Readback correct, PH-HCC. Drill complete!") == ("PASS", None)

    store = RtProgressStore(tmp_path / "alice")
    r1 = store.record_result("downwind_report", 3, "PRACTICE", 6)
    assert not r1.passed and r1.attempts == 1 and r1.best_score == 6
    r2 = store.record_result("downwind_report", 3, "PASS", 9)
    assert r2.passed and r2.attempts == 2 and r2.best_score == 9
    # Later lower retry preserves passed=True and best_score=9
    r3 = store.record_result("downwind_report", 3, "PRACTICE", 7)
    assert r3.passed and r3.attempts == 3 and r3.best_score == 9
    assert store.summary()["passed_count"] == 1

    # Corrupt file recovers cleanly without crashing
    store.path.write_text("{corrupt json", encoding="utf-8")
    assert store.summary()["passed_count"] == 0

