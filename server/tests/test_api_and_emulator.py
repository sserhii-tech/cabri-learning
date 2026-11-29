from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""

    async def _fail_send(self, request: httpx.Request, *args, **kwargs):
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_send)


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


def test_auth_rejects_missing_token(tmp_path: Path):
    client, _ = _make_client(tmp_path)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 401

    wrong = client.get("/api/v1/health", headers={"Authorization": "Bearer wrong-tok"})
    assert wrong.status_code == 401


def test_core_endpoints_and_screen_frames(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    health = client.get("/api/v1/health", headers=headers)
    assert health.status_code == 200
    assert health.json()["ok"] is True

    # Home screen binary .epd frame
    home = client.get("/api/v1/screen/home?orientation=portrait", headers=headers)
    assert home.status_code == 200
    assert len(home.content) == 48000
    assert home.headers["X-Pixel-Format"] == "1bit"

    # EHLE circuit 4-gray binary frame
    circuit = client.get("/api/v1/screen/ehle_circuit?orientation=landscape", headers=headers)
    assert circuit.status_code == 200
    assert len(circuit.content) == 96000
    assert circuit.headers["X-Pixel-Format"] == "4gray"

    # Lesson prepare + render + complete
    prep = client.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers)
    assert prep.status_code == 200 and prep.json()["pages"] >= 1
    lp = client.get("/api/v1/screen/lesson?orientation=portrait&page=0", headers=headers)
    assert lp.status_code == 200 and len(lp.content) == 48000

    # Quiz generate + question + explanation + submit
    qz = client.post("/api/v1/quiz/generate", json={"count": 4}, headers=headers)
    assert qz.status_code == 200
    qid = qz.json()["quiz_id"]
    qq = client.get(f"/api/v1/screen/quiz_q?quiz_id={qid}&page=0&orientation=portrait", headers=headers)
    assert qq.status_code == 200 and len(qq.content) == 48000
    qe = client.get(f"/api/v1/screen/quiz_e?quiz_id={qid}&page=0&chosen=B&orientation=portrait", headers=headers)
    assert qe.status_code == 200 and len(qe.content) == 48000
    qa = client.post(f"/api/v1/quiz/{qid}/audio?page=0&chosen=B", headers=headers)
    assert qa.status_code == 200 and qa.json()["audio_id"].startswith("quiz_")
    qa_pcm = client.get(f"/api/v1/audio/{qa.json()['audio_id']}", headers=headers)
    assert qa_pcm.status_code == 200 and len(qa_pcm.content) > 0 and len(qa_pcm.content) % 2 == 0
    sub = client.post(
        "/api/v1/quiz/submit",
        json={"topic": "Day 6 Drill", "score": "3/4", "missed_concepts": ["ETL blowback"]},
        headers=headers,
    )
    assert sub.status_code == 200 and sub.json()["ok"] is True

    # PTT voice upload + PCM audio playback
    ptt = client.post("/api/v1/voice/ptt?mode=rt_drill", content=b"RIFF0000WAVE", headers=headers)
    assert ptt.status_code == 200
    audio_id = ptt.json()["audio_id"]
    pcm = client.get(f"/api/v1/audio/{audio_id}", headers=headers)
    assert pcm.status_code == 200 and len(pcm.content) > 0 and len(pcm.content) % 2 == 0

    # Offline bundle manifest & asset download
    man = client.get("/api/v1/offline/manifest", headers=headers)
    assert man.status_code == 200 and len(man.json()["assets"]) >= 8
    asset = client.get("/api/v1/offline/asset/ehle_circuit.epd", headers=headers)
    assert asset.status_code == 200 and len(asset.content) == 96000

    # Debug PNG preview & Emulator HTML
    root = client.get("/")
    assert root.status_code == 200 and root.json() == {"service": "cabri-bridge", "ok": True}
    assert client.get("/debug/preview/ehle_circuit?orientation=landscape").status_code == 401
    png = client.get("/debug/preview/ehle_circuit?orientation=landscape", headers=headers)
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    emu = client.get("/emulator")
    assert emu.status_code == 200 and "Cabri G2 Hardware Emulator" in emu.text


def test_lesson_cache_complete_and_atis_audio(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    prep1 = client.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers)
    assert prep1.status_code == 200
    assert prep1.json()["cached"] is False
    day = prep1.json()["day"]

    prep2 = client.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers)
    assert prep2.status_code == 200
    assert prep2.json()["cached"] is True

    prep3 = client.post("/api/v1/lesson/prepare", json={"force_refresh": True}, headers=headers)
    assert prep3.status_code == 200
    assert prep3.json()["cached"] is False

    done = client.post("/api/v1/lesson/complete", json={"day": day}, headers=headers)
    assert done.status_code == 200
    assert done.json()["ok"] is True
    assert done.json()["next_day"] == day + 1
    assert done.json()["synced_github"] is False

    atis = client.get("/api/v1/ehle/atis?include_audio=true", headers=headers)
    assert atis.status_code == 200
    data = atis.json()
    assert data["station"] == "EHLE"
    assert data["audio_id"].startswith("atis_")
    pcm = client.get(f"/api/v1/audio/{data['audio_id']}", headers=headers)
    assert pcm.status_code == 200 and len(pcm.content) > 0 and len(pcm.content) % 2 == 0


def test_all_screens_error_paths_and_emulator_injection(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    # PTT reply screen
    ptt = client.post("/api/v1/voice/ptt?mode=coach", content=b"RIFF0000WAVE", headers=headers)
    assert ptt.status_code == 200
    reply_id = ptt.json()["reply_id"]
    ptt_screen = client.get(f"/api/v1/screen/ptt?reply_id={reply_id}&page=0&orientation=portrait", headers=headers)
    assert ptt_screen.status_code == 200
    assert len(ptt_screen.content) == 48000
    assert ptt_screen.headers["X-Audio-Id"] == ptt.json()["audio_id"]

    # Remaining kneeboard / dashboard screens
    for screen_id, orient, expected_len, expected_fmt in [
        ("ehle_atis", "landscape", 48000, "1bit"),
        ("cabri_limits", "landscape", 48000, "1bit"),
        ("cabri_flows", "portrait", 48000, "1bit"),
        ("weak_spots", "portrait", 48000, "1bit"),
        ("idle", "landscape", 96000, "4gray"),
    ]:
        resp = client.get(f"/api/v1/screen/{screen_id}?orientation={orient}", headers=headers)
        assert resp.status_code == 200, f"{screen_id} failed"
        assert len(resp.content) == expected_len
        assert resp.headers["X-Pixel-Format"] == expected_fmt
        assert resp.headers["X-Orientation"] == orient

    # 404 cases
    assert client.get("/api/v1/screen/does_not_exist", headers=headers).status_code == 404
    assert client.get("/api/v1/screen/quiz_q?quiz_id=missing", headers=headers).status_code == 404
    assert client.get("/api/v1/screen/quiz_e?quiz_id=missing", headers=headers).status_code == 404
    assert client.get("/api/v1/screen/ptt?reply_id=missing", headers=headers).status_code == 404
    assert client.get("/api/v1/audio/missing", headers=headers).status_code == 404
    assert client.get("/api/v1/offline/asset/missing.epd", headers=headers).status_code == 404
    assert client.get("/api/v1/offline/asset/..%2Fmanifest.json", headers=headers).status_code == 404

    # Emulator HTML token injection and clean JS/UTF-8 check
    emu = client.get("/emulator")
    assert emu.status_code == 200
    assert "secret-tok" not in emu.text
    assert "cabri_device_token" in emu.text
    assert "__DEFAULT_TOKEN__" not in emu.text
    assert "async def" not in emu.text
    assert "Rotate 90°" in emu.text
    assert 'resp.headers.get("X-Orientation")' in emu.text
    assert "pttKeyed" in emu.text
    assert "withBusy(" in emu.text
    assert "drawEinkLoadingBanner(" in emu.text
    assert "stopPcmAudio(" in emu.text
    assert "playChime(" in emu.text


def test_idle_screen_forces_landscape_orientation_header_and_frame(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    resp = client.get("/api/v1/screen/idle?orientation=portrait", headers=headers)
    assert resp.status_code == 200
    assert resp.headers["X-Orientation"] == "landscape"
    assert resp.headers["X-Pixel-Format"] == "4gray"
    assert len(resp.content) == 96000


def test_offline_manifest_rebuild_regenerates_lesson_when_day_advances(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    man1 = client.get("/api/v1/offline/manifest", headers=headers)
    assert man1.status_code == 200
    meta1 = client.get("/api/v1/offline/asset/lesson_meta.json", headers=headers).json()
    initial_day = meta1["day"]

    done = client.post("/api/v1/lesson/complete", json={"day": initial_day}, headers=headers)
    assert done.status_code == 200
    assert done.json()["next_day"] == initial_day + 1

    man2 = client.get("/api/v1/offline/manifest?rebuild=true", headers=headers)
    assert man2.status_code == 200
    meta2 = client.get("/api/v1/offline/asset/lesson_meta.json", headers=headers).json()
    assert meta2["day"] == initial_day + 1

    # Also test stale state["lesson"] when progress_log.json advances externally without lesson_complete
    prog_file = tmp_path / "profiles" / "alice" / "progress_log.json"
    prog_data = prog_file.read_text(encoding="utf-8")
    prog_file.write_text(prog_data.replace(f'"next_day": {initial_day + 1}', f'"next_day": {initial_day + 2}'), encoding="utf-8")

    man3 = client.get("/api/v1/offline/manifest?rebuild=true", headers=headers)
    assert man3.status_code == 200
    meta3 = client.get("/api/v1/offline/asset/lesson_meta.json", headers=headers).json()
    assert meta3["day"] == initial_day + 2


def test_cors_allows_localhost_and_exposes_epd_headers(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    origin = "http://localhost:5173"
    pre = client.options(
        "/api/v1/screen/home",
        headers={
            "Origin": origin,
            "Access-Control-Request-Method": "GET",
            "Access-Control-Request-Headers": "Authorization",
        },
    )
    assert pre.status_code == 200
    assert pre.headers["access-control-allow-origin"] == origin

    resp = client.get("/api/v1/screen/home?orientation=portrait", headers={**headers, "Origin": origin})
    assert resp.status_code == 200
    exposed = resp.headers.get("access-control-expose-headers", "")
    for hdr in ("X-Pixel-Format", "X-Orientation", "X-Total-Pages", "X-Audio-Id"):
        assert hdr in exposed

    emu = client.get("/emulator")
    assert 'id="baseUrlInput"' in emu.text
    assert "apiUrl(" in emu.text


def test_rotary_encoder_cursor_highlights_home_settings_and_quiz_options(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    h0 = client.get("/api/v1/screen/home?orientation=portrait&cursor=0", headers=headers)
    h4 = client.get("/api/v1/screen/home?orientation=portrait&cursor=4", headers=headers)
    assert h0.status_code == 200 and h4.status_code == 200
    assert len(h0.content) == 48000 and len(h4.content) == 48000
    assert h0.content != h4.content

    qz = client.post("/api/v1/quiz/generate", json={"count": 4}, headers=headers).json()
    q0 = client.get(f"/api/v1/screen/quiz_q?quiz_id={qz['quiz_id']}&page=0&cursor=0", headers=headers)
    q2 = client.get(f"/api/v1/screen/quiz_q?quiz_id={qz['quiz_id']}&page=0&cursor=2", headers=headers)
    assert q0.status_code == 200 and q2.status_code == 200
    assert q0.content != q2.content


def _make_wav(duration_s: float, sample_rate: int = 16000) -> bytes:
    import struct
    pcm_len = int(duration_s * sample_rate) * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF", 36 + pcm_len, b"WAVE",
        b"fmt ", 16, 1, 1, sample_rate, sample_rate * 2, 2, 16,
        b"data", pcm_len,
    )
    return header + (b"\x00\x00" * (pcm_len // 2))


def test_ptt_rejects_clips_shorter_than_two_seconds(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    short_resp = client.post("/api/v1/voice/ptt?mode=coach", content=_make_wav(1.2), headers=headers)
    assert short_resp.status_code == 400
    assert "2.0s" in short_resp.json()["detail"]

    ok_resp = client.post("/api/v1/voice/ptt?mode=coach", content=_make_wav(2.1), headers=headers)
    assert ok_resp.status_code == 200

    emu = client.get("/emulator")
    assert "MIN_PTT_HOLD_MS = 2000" in emu.text
