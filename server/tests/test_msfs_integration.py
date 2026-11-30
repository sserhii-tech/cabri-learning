import json
import struct
from pathlib import Path
import httpx
import pytest
from fastapi.testclient import TestClient
from app.config import Settings
from app.epd_pack import FRAME_BYTES_4GRAY, unpack_4gray
from app.gemini_service import GeminiCoachService
from app.main import create_app
from app.models import (
    MsfsEhleSummary,
    MsfsEnvelopeSummary,
    MsfsFlightDebrief,
    MsfsHoverSegment,
    MsfsTouchdownEvent,
    MsfsTrackPointENU,
    ProgressLog,
)
from app.msfs_store import MsfsFlightStore
from app.renderer import EinkRenderer


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    real_send = httpx.AsyncClient.send

    async def _fail_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await real_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_send)


def _sample_debrief(
    session_id: str = "20261130-100000-abc123",
    started_at_utc: str = "2026-11-30T10:00:00+00:00",
    score: int = 84,
    weak_spots: list[str] | None = None,
    near_ehle: bool = True,
    with_track: bool = True,
) -> dict:
    track = (
        [
            {"t_rel_s": 0.0, "east_m": -325.0, "north_m": -550.0, "skid_agl_ft": 0.1, "ias_kt": 1.0, "phase": "ground"},
            {"t_rel_s": 15.0, "east_m": -320.0, "north_m": -540.0, "skid_agl_ft": 3.2, "ias_kt": 2.0, "phase": "hover"},
            {"t_rel_s": 90.0, "east_m": -120.0, "north_m": -420.0, "skid_agl_ft": 310.0, "ias_kt": 68.0, "phase": "climb"},
            {"t_rel_s": 180.0, "east_m": 180.0, "north_m": -220.0, "skid_agl_ft": 480.0, "ias_kt": 70.0, "phase": "cruise"},
            {"t_rel_s": 240.0, "east_m": -280.0, "north_m": -510.0, "skid_agl_ft": 4.0, "ias_kt": 12.0, "phase": "descent_approach"},
            {"t_rel_s": 295.0, "east_m": -322.0, "north_m": -548.0, "skid_agl_ft": 0.0, "ias_kt": 0.5, "phase": "ground"},
        ]
        if with_track
        else []
    )
    return {
        "schema_version": "1.0",
        "session_id": session_id,
        "started_at_utc": started_at_utc,
        "ended_at_utc": "2026-11-30T10:05:00+00:00",
        "duration_s": 300.0,
        "airborne_s": 240.0,
        "aircraft_title": "Cabri G2 Passengers",
        "airport_icao": "EHLE" if near_ehle else None,
        "overall_score": score,
        "phase_seconds": {"hover": 120.0, "ground": 60.0, "cruise": 120.0},
        "hover_segments": [
            {
                "start_s": 10.0,
                "end_s": 70.0,
                "duration_s": 60.0,
                "kind": "spot_hover",
                "mean_skid_agl_ft": 3.1,
                "std_skid_agl_ft": 0.4,
                "min_skid_agl_ft": 2.4,
                "max_skid_agl_ft": 4.0,
                "mean_drift_radius_m": 1.6,
                "max_drift_radius_m": 3.2,
                "box_ew_m": 3.0,
                "box_ns_m": 2.8,
                "heading_span_deg": 7.5,
                "cyclic_workload_std": 4.2,
                "pedal_workload_std": 3.8,
                "score": 88,
            }
        ],
        "touchdowns": [
            {
                "t_rel_s": 292.0,
                "vertical_speed_fpm": -95.0,
                "groundspeed_kt": 4.8,
                "lateral_speed_kt": 2.4,
                "pitch_deg": 1.5,
                "bank_deg": -0.8,
                "grade": "drifting",
            }
        ],
        "envelope": {
            "nr_min_rpm": 526.9,
            "nr_max_rpm": 531.6,
            "nr_in_green_pct": 100.0,
            "nr_low_events": 0,
            "nr_high_events": 0,
            "vrs_risk_events": 0,
            "vrs_risk_seconds": 0.0,
            "max_map_inhg": 23.91,
            "max_torque_ft_lb": 246.0,
            "max_wind_kt": 8.0,
            "wind_limit_exceeded": False,
            "autorotation_seconds": 0.0,
            "skid_bounce_count": 1,
        },
        "ehle": {
            "near_ehle": near_ehle,
            "min_distance_nm": 0.3 if near_ehle else 45.0,
            "inferred_rwy": "23" if near_ehle else "unknown",
            "south_side_pct": 100.0 if near_ehle else None,
            "max_agl_ft": 480.0,
        },
        "detected_weak_spots": (
            ["Zero-drift vertical set-down (lateral/forward drift on touchdown)"]
            if weak_spots is None
            else weak_spots
        ),
        "coach_prompt_context": (
            f"MSFS 2024 Cabri G2 Passengers flight at EHLE (RWY 23). "
            f"Score {score}/100, NR 526.9-531.6 RPM, peak MAP 23.9 inHg."
        ),
        "track_enu_m": track,
    }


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


def _make_wav(duration_s: float, sample_rate: int = 16000) -> bytes:
    pcm_len = int(duration_s * sample_rate) * 2
    header = struct.pack(
        "<4sI4s4sIHHIIHH4sI",
        b"RIFF",
        36 + pcm_len,
        b"WAVE",
        b"fmt ",
        16,
        1,
        1,
        sample_rate,
        sample_rate * 2,
        2,
        16,
        b"data",
        pcm_len,
    )
    return header + (b"\x00\x00" * (pcm_len // 2))


def test_msfs_store_safety_ordering_idempotency_and_retention(tmp_path: Path):
    store = MsfsFlightStore(tmp_path / "alice")
    assert store.count() == 0
    assert store.get_latest() is None

    # Extra unknown fields from future companion versions are ignored cleanly
    payload = _sample_debrief(session_id="20261130-090000-first", started_at_utc="2026-11-30T09:00:00Z", score=79)
    payload["future_field"] = {"ignored": True}
    d1 = MsfsFlightDebrief.model_validate(payload)
    store.save(d1)
    assert list((tmp_path / "alice" / "msfs_flights").glob("*.tmp")) == []

    # Save a newer flight, then save an even older flight -> newest-first by started_at_utc
    d_newest = MsfsFlightDebrief.model_validate(
        _sample_debrief(session_id="20261130-110000-newest", started_at_utc="2026-11-30T11:00:00+00:00", score=92)
    )
    d_oldest = MsfsFlightDebrief.model_validate(
        _sample_debrief(session_id="20261129-220000-oldest", started_at_utc="2026-11-29T22:00:00+00:00", score=70)
    )
    store.save(d_newest)
    store.save(d_oldest)

    assert store.count() == 3
    assert [s.session_id for s in store.list_summaries(limit=10)] == [
        "20261130-110000-newest",
        "20261130-090000-first",
        "20261129-220000-oldest",
    ]
    assert store.get_latest().session_id == "20261130-110000-newest"
    assert store.get_by_id("20261130-090000-first").overall_score == 79
    assert store.get_by_id("missing-session") is None

    # Idempotent overwrite of existing session_id keeps count == 3 and updates score
    updated = d1.model_copy(update={"overall_score": 85})
    store.save(updated)
    assert store.count() == 3
    assert store.get_by_id("20261130-090000-first").overall_score == 85

    # Corrupt JSON file in directory doesn't break listing/count
    (tmp_path / "alice" / "msfs_flights" / "corrupt.json").write_text("{not-json", encoding="utf-8")
    assert store.count() == 3

    # Strict session_id validation rejects path traversal and invalid chars
    for bad_id in ("../evil", "foo/bar", ".hidden", "has space", "x" * 65, ""):
        with pytest.raises(ValueError):
            store.get_by_id(bad_id)
        with pytest.raises(ValueError):
            MsfsFlightDebrief.model_validate(_sample_debrief(session_id=bad_id))

    # Max retention cap (50 flights)
    ret_store = MsfsFlightStore(tmp_path / "retention_test")
    for idx in range(52):
        # Mix insertion order so retention drops by started_at_utc, not mtime
        day = 1 + (idx // 24)
        hour = idx % 24
        sid = f"flt-{idx:03d}"
        ts = f"2026-11-{day:02d}T{hour:02d}:00:00+00:00"
        ret_store.save(MsfsFlightDebrief.model_validate(_sample_debrief(session_id=sid, started_at_utc=ts, score=80)))
    assert ret_store.count() == 50
    remaining_ids = {s.session_id for s in ret_store.list_summaries(limit=50)}
    assert "flt-000" not in remaining_ids
    assert "flt-001" not in remaining_ids
    assert "flt-051" in remaining_ids


def test_api_flights_endpoints_auth_isolation_and_weak_spot_merge(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    # Auth required
    assert client.post("/api/v1/flights/debrief", json=_sample_debrief()).status_code == 401
    assert client.get("/api/v1/flights").status_code == 401
    assert client.get("/api/v1/flights/latest").status_code == 401
    assert client.get("/api/v1/flights/some-id").status_code == 401

    # Initial health & empty latest
    h0 = client.get("/api/v1/health", headers=headers)
    assert h0.status_code == 200
    assert h0.json()["msfs_flight_count"] == 0
    assert h0.json()["latest_msfs_score"] is None
    assert client.get("/api/v1/flights/latest", headers=headers).status_code == 404

    # Invalid session_id rejected cleanly
    bad_post = client.post("/api/v1/flights/debrief", json=_sample_debrief(session_id="../evil"), headers=headers)
    assert bad_post.status_code == 422
    assert client.get("/api/v1/flights/..%2Fevil", headers=headers).status_code in (400, 404)
    assert client.get("/api/v1/flights/.hidden", headers=headers).status_code == 400

    # Post flight to alice with duplicate/whitespace weak spots
    d1 = _sample_debrief(
        session_id="20261130-100000-alice1",
        started_at_utc="2026-11-30T10:00:00+00:00",
        score=84,
        weak_spots=[
            "  Zero-drift   vertical set-down (lateral/forward drift on touchdown) ",
            "zero-drift vertical set-down (lateral/forward drift on touchdown)",
            "Cabri G2 Rotor NR discipline",
        ],
    )
    r1 = client.post("/api/v1/flights/debrief", json=d1, headers=headers)
    assert r1.status_code == 200
    body1 = r1.json()
    assert body1 == {
        "ok": True,
        "session_id": "20261130-100000-alice1",
        "profile_id": "alice",
        "overall_score": 84,
        "weak_spots_added": 2,
        "synced_github": False,
        "total_flights": 1,
    }

    # Idempotent re-post adds 0 duplicate weak spots and keeps total_flights == 1
    r1_dup = client.post("/api/v1/flights/debrief", json=d1, headers=headers)
    assert r1_dup.status_code == 200
    assert r1_dup.json()["weak_spots_added"] == 0
    assert r1_dup.json()["total_flights"] == 1

    # merge_weak_spots=false stores flight without modifying weak_spots_to_drill
    d2 = _sample_debrief(
        session_id="20261130-110000-alice2",
        started_at_utc="2026-11-30T11:00:00+00:00",
        score=91,
        weak_spots=["VRS avoidance (should not merge)"],
    )
    r2 = client.post("/api/v1/flights/debrief?merge_weak_spots=false", json=d2, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["weak_spots_added"] == 0
    assert r2.json()["total_flights"] == 2

    alice_prog = json.loads((tmp_path / "profiles" / "alice" / "progress_log.json").read_text(encoding="utf-8"))
    assert "Zero-drift vertical set-down (lateral/forward drift on touchdown)" in alice_prog["weak_spots_to_drill"]
    assert "Cabri G2 Rotor NR discipline" in alice_prog["weak_spots_to_drill"]
    assert "VRS avoidance (should not merge)" not in alice_prog["weak_spots_to_drill"]

    # Health & listing endpoints reflect newest flight
    h1 = client.get("/api/v1/health", headers=headers).json()
    assert h1["msfs_flight_count"] == 2
    assert h1["latest_msfs_score"] == 91

    listing = client.get("/api/v1/flights?limit=1", headers=headers).json()
    assert listing["profile_id"] == "alice"
    assert len(listing["flights"]) == 1
    assert listing["flights"][0]["session_id"] == "20261130-110000-alice2"

    latest = client.get("/api/v1/flights/latest", headers=headers).json()
    assert latest["session_id"] == "20261130-110000-alice2"

    by_id = client.get("/api/v1/flights/20261130-100000-alice1", headers=headers).json()
    assert by_id["overall_score"] == 84
    assert client.get("/api/v1/flights/missing-id", headers=headers).status_code == 404

    # Profile isolation: sandbox remains untouched and has independent flight list
    sb_headers = {**headers, "X-Profile-Id": "sandbox"}
    h_sb = client.get("/api/v1/health", headers=sb_headers).json()
    assert h_sb["active_profile_id"] == "sandbox"
    assert h_sb["msfs_flight_count"] == 0
    assert h_sb["latest_msfs_score"] is None
    assert client.get("/api/v1/flights/latest", headers=sb_headers).status_code == 404
    assert client.get("/api/v1/flights/latest?profile=sandbox", headers=headers).status_code == 404

    sb_post = client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="20261130-120000-sb", score=77, weak_spots=["Sandbox drift"]),
        headers=sb_headers,
    )
    assert sb_post.status_code == 200 and sb_post.json()["profile_id"] == "sandbox"
    assert client.get("/api/v1/health", headers=sb_headers).json()["msfs_flight_count"] == 1
    assert client.get("/api/v1/health", headers=headers).json()["msfs_flight_count"] == 2


async def test_gemini_ptt_injects_latest_msfs_telemetry_mock_and_http(tmp_path: Path):
    debrief = MsfsFlightDebrief.model_validate(
        _sample_debrief(
            session_id="20261130-104500-ptt",
            score=82,
            weak_spots=["Zero-drift vertical set-down (lateral/forward drift on touchdown)"],
        )
    )

    # 1. Mock mode includes flight telemetry when provided, remains backwards-compatible when None
    mock_svc = GeminiCoachService(api_key="", model="gemini-test", tts_model="tts-test", allow_mock=True)
    generic_reply, _ = await mock_svc.answer_voice_ptt(b"RIFF....", "coach", ProgressLog(next_day=6), "instructions")
    assert "leftward translating tendency" in generic_reply

    telemetry_reply, pages = await mock_svc.answer_voice_ptt(
        b"RIFF....", "coach", ProgressLog(next_day=6), "instructions", latest_flight=debrief
    )
    assert "20261130-104500-ptt" in telemetry_reply
    assert "82/100" in telemetry_reply
    assert "Zero-drift vertical set-down" in telemetry_reply
    assert len(pages) >= 1

    rwy05_flight = debrief.model_copy(update={"ehle": MsfsEhleSummary(near_ehle=True, inferred_rwy="05")})
    rt_reply, _ = await mock_svc.answer_voice_ptt(
        b"RIFF....", "rt_drill", ProgressLog(next_day=6), "instructions", latest_flight=rwy05_flight
    )
    assert "Runway 05" in rt_reply and "left-hand" in rt_reply

    # 2. HTTP mode captures exact Gemini JSON payload and confirms telemetry in systemInstruction
    captured_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured_bodies.append(json.loads(request.content))
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "## Debrief\nGood NR discipline at EHLE."}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        live_svc = GeminiCoachService(
            api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=http_client
        )
        reply, _ = await live_svc.answer_voice_ptt(
            b"RIFF0000WAVE",
            "coach",
            ProgressLog(next_day=6),
            "Base instructions",
            latest_flight=debrief,
        )
        assert "EHLE" in reply
        await live_svc.generate_lesson(ProgressLog(next_day=6), "Base instructions", latest_flight=debrief)

    assert len(captured_bodies) == 2
    for body in captured_bodies:
        sys_text = body["systemInstruction"]["parts"][0]["text"]
        assert "Latest MSFS 2024 Flight Telemetry" in sys_text
        assert "20261130-104500-ptt" in sys_text
        assert "82/100" in sys_text
        assert "526.9-531.6 RPM" in sys_text
        assert "23.9 inHg" in sys_text
        assert "Zero-drift vertical set-down" in sys_text

    # 3. End-to-end API POST /api/v1/voice/ptt uses profile's synced flight and stays isolated from sandbox
    client, headers = _make_client(tmp_path)
    client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="20261130-104500-api", score=86),
        headers=headers,
    )
    ptt_alice = client.post("/api/v1/voice/ptt?mode=coach", content=_make_wav(2.1), headers=headers)
    assert ptt_alice.status_code == 200
    assert "20261130-104500-api" in ptt_alice.json()["transcript_summary"]

    ptt_sandbox = client.post(
        "/api/v1/voice/ptt?mode=coach",
        content=_make_wav(2.1),
        headers={**headers, "X-Profile-Id": "sandbox"},
    )
    assert ptt_sandbox.status_code == 200
    assert "20261130-104500-api" not in ptt_sandbox.json()["transcript_summary"]


def test_msfs_debrief_renderer_screen_and_emulator(tmp_path: Path):
    renderer = EinkRenderer()

    # Empty state renders cleanly in landscape and portrait with valid 4gray frames
    for orient in ("landscape", "portrait"):
        empty_img = renderer.render_msfs_debrief(None, 0, 0, orientation=orient)
        raw_empty = renderer.encode(empty_img, orient, "4gray")
        assert len(raw_empty) == FRAME_BYTES_4GRAY == 96000
        restored = unpack_4gray(raw_empty)
        assert restored.size == (800, 480)

    # Populated state (EHLE + track, no-track, single-point, off-EHLE)
    full_debrief = MsfsFlightDebrief.model_validate(_sample_debrief())
    no_track = MsfsFlightDebrief.model_validate(
        _sample_debrief(session_id="no-track", weak_spots=[], near_ehle=False, with_track=False)
    )
    single_pt = MsfsFlightDebrief(
        session_id="single-pt",
        started_at_utc="2026-11-30T10:00:00Z",
        ended_at_utc="2026-11-30T10:01:00Z",
        duration_s=60.0,
        overall_score=95,
        ehle=MsfsEhleSummary(near_ehle=True, inferred_rwy="05", south_side_pct=100.0),
        envelope=MsfsEnvelopeSummary(nr_min_rpm=528.0, nr_max_rpm=531.0, nr_in_green_pct=100.0),
        hover_segments=[MsfsHoverSegment(score=95, mean_drift_radius_m=0.8)],
        touchdowns=[MsfsTouchdownEvent(vertical_speed_fpm=-60.0, grade="smooth")],
        track_enu_m=[MsfsTrackPointENU(t_rel_s=0.0, east_m=-300.0, north_m=-500.0, phase="hover")],
    )

    for db, orient in [
        (full_debrief, "landscape"),
        (full_debrief, "portrait"),
        (no_track, "landscape"),
        (single_pt, "portrait"),
    ]:
        img = renderer.render_msfs_debrief(db, index=0, total=2, orientation=orient)
        raw = renderer.encode(img, orient, "4gray")
        assert len(raw) == FRAME_BYTES_4GRAY == 96000
        restored = unpack_4gray(raw)
        levels = set(restored.get_flattened_data())
        # Verify genuine 4-gray usage (black, dark/light gray, white)
        assert {0, 85, 170, 255}.issubset(levels)

    # HTTP screen endpoint & debug preview & emulator HTML
    client, headers = _make_client(tmp_path)

    empty_screen = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0", headers=headers)
    assert empty_screen.status_code == 200
    assert empty_screen.headers["X-Pixel-Format"] == "4gray"
    assert empty_screen.headers["X-Orientation"] == "landscape"
    assert empty_screen.headers["X-Total-Pages"] == "1"
    assert len(empty_screen.content) == 96000

    client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="flt-older", started_at_utc="2026-11-30T09:00:00Z", score=72),
        headers=headers,
    )
    client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="flt-newer", started_at_utc="2026-11-30T11:00:00Z", score=93),
        headers=headers,
    )

    p0 = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0", headers=headers)
    p1 = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=1", headers=headers)
    p_port = client.get("/api/v1/screen/msfs_debrief?orientation=portrait&page=0", headers=headers)
    assert p0.status_code == 200 and p1.status_code == 200 and p_port.status_code == 200
    assert p0.headers["X-Total-Pages"] == "2"
    assert p0.headers["X-Pixel-Format"] == "4gray"
    assert p_port.headers["X-Orientation"] == "portrait"
    assert len(p0.content) == 96000 and len(p1.content) == 96000 and len(p_port.content) == 96000
    assert p0.content != p1.content

    png = client.get("/debug/preview/msfs_debrief?orientation=landscape&page=0", headers=headers)
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")

    emu = client.get("/emulator")
    assert emu.status_code == 200
    assert 'id="msfsDebriefBtn"' in emu.text
    assert "msfs_debrief" in emu.text
    assert "triggerDemoCoachPtt" in emu.text
    assert "buildSilentWav16k" in emu.text
async def test_msfs_debrief_mode_selected_flight_and_quiz_telemetry(tmp_path: Path):
    debrief = MsfsFlightDebrief.model_validate(
        _sample_debrief(session_id="20261130-130000-sel", score=89, weak_spots=["NR stability on flare"])
    )

    # 1. Live HTTP mode: mode="debrief" sends text-only prompt (no silent WAV inlineData) + quiz injects telemetry
    captured_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_bodies.append(body)
        if "quiz me:" in body["contents"][0]["parts"][0]["text"]:
            quiz_json = json.dumps(
                {
                    "topic": "MSFS Quiz",
                    "questions": [
                        {
                            "id": 1,
                            "stem": "Cabri NR green arc?",
                            "options": {"A": "470-510", "B": "515-540", "C": "550-580", "D": "400-450"},
                            "correct": "B",
                            "explanation": "515-540 RPM.",
                            "concept": "NR green arc",
                        }
                    ],
                }
            )
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": f"<quiz_json>{quiz_json}</quiz_json>"}]}}]},
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "## Debrief\nSolid NR discipline at EHLE."}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        live_svc = GeminiCoachService(
            api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=http_client
        )
        reply, _ = await live_svc.answer_voice_ptt(
            b"",
            "debrief",
            ProgressLog(next_day=6),
            "Base instructions",
            latest_flight=debrief,
        )
        assert "Solid NR discipline" in reply
        quiz = await live_svc.generate_quiz(
            ProgressLog(next_day=6), "Base instructions", count=1, latest_flight=debrief
        )
        assert len(quiz.questions) == 1

    assert len(captured_bodies) == 2
    debrief_parts = captured_bodies[0]["contents"][0]["parts"]
    assert len(debrief_parts) == 1 and "inlineData" not in debrief_parts[0]
    assert "20261130-130000-sel" in captured_bodies[0]["systemInstruction"]["parts"][0]["text"]
    assert "Latest MSFS 2024 Flight Telemetry" in captured_bodies[1]["systemInstruction"]["parts"][0]["text"]
    assert "NR stability on flare" in captured_bodies[1]["systemInstruction"]["parts"][0]["text"]

    # 2. API mode=debrief accepts empty body and targets selected flight via flight_index / session_id
    client, headers = _make_client(tmp_path)
    client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="flt-older-id", started_at_utc="2026-11-30T08:00:00Z", score=71),
        headers=headers,
    )
    client.post(
        "/api/v1/flights/debrief",
        json=_sample_debrief(session_id="flt-newer-id", started_at_utc="2026-11-30T12:00:00Z", score=94),
        headers=headers,
    )

    resp_idx1 = client.post("/api/v1/voice/ptt?mode=debrief&flight_index=1", content=b"", headers=headers)
    assert resp_idx1.status_code == 200
    assert "flt-older-id" in resp_idx1.json()["transcript_summary"]
    assert "71/100" in resp_idx1.json()["transcript_summary"]

    resp_sid = client.post("/api/v1/voice/ptt?mode=debrief&session_id=flt-older-id", content=b"", headers=headers)
    assert resp_sid.status_code == 200
    assert "flt-older-id" in resp_sid.json()["transcript_summary"]

    assert client.post("/api/v1/voice/ptt?mode=debrief&session_id=.bad", content=b"", headers=headers).status_code == 400
    assert client.post("/api/v1/voice/ptt?mode=debrief&session_id=missing", content=b"", headers=headers).status_code == 404

    # Regular voice mode still rejects <2.0s WAV
    assert client.post("/api/v1/voice/ptt?mode=coach", content=_make_wav(0.5), headers=headers).status_code == 400


def test_corrupt_flight_json_get_by_id_returns_404_not_400(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    flights_dir = tmp_path / "profiles" / "alice" / "msfs_flights"
    flights_dir.mkdir(parents=True, exist_ok=True)
    (flights_dir / "corrupt-flt.json").write_text("{broken json", encoding="utf-8")

    store = MsfsFlightStore(tmp_path / "profiles" / "alice")
    assert store.get_by_id("corrupt-flt") is None

    assert client.get("/api/v1/flights/corrupt-flt", headers=headers).status_code == 404
    assert client.get("/api/v1/flights/.hidden", headers=headers).status_code == 400


def test_conditional_github_sync_only_when_new_weak_spots_added(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    from app.github_sync import GithubSyncService

    push_calls: list[list[str]] = []
    real_push = GithubSyncService.push_progress

    async def _spy_push(self, local_update: ProgressLog):
        push_calls.append(list(local_update.weak_spots_to_drill))
        merged, _ = await real_push(self, local_update)
        return merged, True

    monkeypatch.setattr(GithubSyncService, "push_progress", _spy_push)

    client, headers = _make_client(tmp_path)
    d1 = _sample_debrief(session_id="gh-sync-1", weak_spots=["Hover box drift control"])
    r1 = client.post("/api/v1/flights/debrief", json=d1, headers=headers)
    assert r1.status_code == 200
    assert r1.json()["weak_spots_added"] == 1
    assert r1.json()["synced_github"] is True
    assert len(push_calls) == 1

    # Duplicate weak spot should NOT trigger another GitHub push
    r2 = client.post("/api/v1/flights/debrief", json=d1, headers=headers)
    assert r2.status_code == 200
    assert r2.json()["weak_spots_added"] == 0
    assert r2.json()["synced_github"] is False
    assert len(push_calls) == 1

    # merge_weak_spots=false should NOT trigger GitHub push
    d3 = _sample_debrief(session_id="gh-sync-2", weak_spots=["Another new spot"])
    r3 = client.post("/api/v1/flights/debrief?merge_weak_spots=false", json=d3, headers=headers)
    assert r3.status_code == 200
    assert r3.json()["synced_github"] is False
    assert len(push_calls) == 1


def test_msfs_debrief_cursor_forwarding_and_long_values(tmp_path: Path):
    client, headers = _make_client(tmp_path)
    long_debrief = _sample_debrief(
        session_id="long-text-flt",
        score=88,
        weak_spots=["Very long weak spot description covering cyclic control, pedal coordination, and EHLE south-side circuit altitude"],
    )
    long_debrief["aircraft_title"] = "Guimbal Cabri G2 Super Long Variant Name Edition 2026"
    long_debrief["touchdowns"][0]["grade"] = "hard-drifting-bounce"
    client.post("/api/v1/flights/debrief", json=long_debrief, headers=headers)

    base = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0", headers=headers)
    with_cursor = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0&cursor=2", headers=headers)
    assert base.status_code == 200 and with_cursor.status_code == 200
    assert len(base.content) == FRAME_BYTES_4GRAY == len(with_cursor.content)
    assert base.content != with_cursor.content
