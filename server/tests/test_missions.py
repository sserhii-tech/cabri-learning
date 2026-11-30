import math
import httpx
import pytest

from app.missions import (
    EHLE_RWY_TRUE_DEG,
    MISSION_IDS,
    build_mission_brief,
    enu_to_rwy_frame,
    list_mission_briefs,
    recommend_mission_id,
    rwy_frame_to_enu,
)
from app.models import (
    MissionBrief,
    MissionCatalogItem,
    MissionCheckResult,
    MissionEvaluation,
    MissionSelectRequest,
    MissionState,
    MissionWaypoint,
    MsfsFlightSummary,
    ProgressLog,
)


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    real_send = httpx.AsyncClient.send

    async def _fail_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await real_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _fail_send)


def test_rwy_frame_transform_roundtrip_and_south_apron() -> None:
    assert EHLE_RWY_TRUE_DEG == 49.0

    # South apron (-325, -550) must be well on the south side (south_m > 150)
    along_apron, south_apron = enu_to_rwy_frame(-325.0, -550.0)
    assert south_apron > 150.0
    assert along_apron < 0.0

    east_back, north_back = rwy_frame_to_enu(along_apron, south_apron)
    assert math.isclose(east_back, -325.0, abs_tol=1e-9)
    assert math.isclose(north_back, -550.0, abs_tol=1e-9)

    # Arbitrary coordinates roundtrip cleanly in both directions
    for east_m, north_m in [(0.0, 0.0), (900.0, 200.0), (-750.0, 520.0), (412.5, -187.25)]:
        along, south = enu_to_rwy_frame(east_m, north_m)
        e2, n2 = rwy_frame_to_enu(along, south)
        assert math.isclose(e2, east_m, abs_tol=1e-9)
        assert math.isclose(n2, north_m, abs_tol=1e-9)


def test_mission_catalog_instantiates_all_seven_for_both_runways() -> None:
    assert len(MISSION_IDS) == 7
    assert MISSION_IDS == (
        "hover_box",
        "precision_setdowns",
        "takeoff_vy_climb",
        "ehle_circuit_3tng",
        "steep_approach",
        "crosswind_hover_turns",
        "ppl_checkride_sortie",
    )

    briefs_05 = list_mission_briefs(rwy="05")
    briefs_23 = list_mission_briefs(rwy="23")
    assert [b.id for b in briefs_05] == list(MISSION_IDS)
    assert [b.id for b in briefs_23] == list(MISSION_IDS)

    for b05, b23 in zip(briefs_05, briefs_23):
        assert isinstance(b05, MissionBrief)
        assert isinstance(b23, MissionBrief)
        assert b05.rwy == "05"
        assert b05.circuit_dir == "LH"
        assert b23.rwy == "23"
        assert b23.circuit_dir == "RH"
        assert b05.title and b05.short_title and b05.summary
        assert b05.syllabus_days
        assert len(b05.criteria_lines) == 4
        assert len(b23.criteria_lines) == 4
        assert len(b05.waypoints) >= 1
        assert len(b23.waypoints) >= 1

    # Circuit waypoints flip along-runway sign between RWY 05 and RWY 23 while keeping south_m > 0
    ckt_05 = build_mission_brief("ehle_circuit_3tng", rwy="05")
    ckt_23 = build_mission_brief("ehle_circuit_3tng", rwy="23")
    assert [wp.code for wp in ckt_05.waypoints] == ["DEP", "DW", "BASE", "FINAL"]
    assert [wp.code for wp in ckt_23.waypoints] == ["DEP", "DW", "BASE", "FINAL"]

    expected_frame = [
        ("DEP", 900.0, 200.0, 350.0, 300.0, 50.0),
        ("DW", 0.0, 680.0, 350.0, 500.0, 70.0),
        ("BASE", -750.0, 520.0, 350.0, 400.0, 60.0),
        ("FINAL", -700.0, 90.0, 320.0, 250.0, 45.0),
    ]
    for wp05, wp23, (code, dep_along, south_m, radius, agl, ias) in zip(
        ckt_05.waypoints, ckt_23.waypoints, expected_frame
    ):
        assert wp05.code == code
        assert wp05.radius_m == radius
        assert wp05.target_agl_ft == agl
        assert wp05.target_ias_kt == ias
        a05, s05 = enu_to_rwy_frame(wp05.east_m, wp05.north_m)
        a23, s23 = enu_to_rwy_frame(wp23.east_m, wp23.north_m)
        assert math.isclose(a05, dep_along, abs_tol=1e-6)
        assert math.isclose(s05, south_m, abs_tol=1e-6)
        assert math.isclose(a23, -dep_along, abs_tol=1e-6)
        assert math.isclose(s23, south_m, abs_tol=1e-6)

    # Helipad reference waypoint check
    hover = build_mission_brief("hover_box", rwy="23")
    pad_wps = [wp for wp in hover.waypoints if wp.code == "PAD"]
    assert len(pad_wps) == 1
    assert pad_wps[0].east_m == -325.0
    assert pad_wps[0].north_m == -550.0
    assert pad_wps[0].radius_m == 250.0

    with pytest.raises(KeyError):
        build_mission_brief("nonexistent_mission", rwy="23")

    # Verify new mission Pydantic models and additive MsfsFlightSummary fields
    summary = MsfsFlightSummary(
        session_id="20261130-100000-abc123",
        started_at_utc="2026-11-30T10:00:00+00:00",
        ended_at_utc="2026-11-30T10:15:00+00:00",
        duration_s=900.0,
        airborne_s=800.0,
        aircraft_title="Cabri G2",
        overall_score=88,
        mission_id="hover_box",
        mission_verdict="PASS",
        mission_score=91,
    )
    assert summary.mission_id == "hover_box"
    assert summary.mission_verdict == "PASS"
    assert summary.mission_score == 91

    check = MissionCheckResult(
        id="drift",
        category="hover",
        label="Drift box",
        status="pass",
        measured="1.2 m",
        target="<= 3.0 m",
        extra_ignored="ok",
    )
    eval_obj = MissionEvaluation(
        mission_id="hover_box",
        mission_title=hover.title,
        rwy="23",
        circuit_dir="RH",
        session_id="20261130-100000-abc123",
        evaluated_at_utc="2026-11-30T10:16:00+00:00",
        score=91,
        verdict="PASS",
        checks=[check],
        gates_hit=["PAD"],
        completed_laps=0,
        failed_weak_spots=[],
        extra_ignored="ok",
    )
    state = MissionState(
        armed_mission_id="hover_box",
        rwy_override="auto",
        evaluations={"hover_box": eval_obj},
        extra_ignored="ok",
    )
    sel = MissionSelectRequest(mission_id="hover_box", rwy_override="23", extra_ignored="ok")
    item = MissionCatalogItem(
        mission=hover,
        is_armed=True,
        is_recommended=True,
        last_verdict="PASS",
        last_score=91,
        attempt_count=1,
        extra_ignored="ok",
    )
    assert state.armed_mission_id == "hover_box"
    assert sel.rwy_override == "23"
    assert item.attempt_count == 1
    assert isinstance(hover.waypoints[0], MissionWaypoint)


def test_recommend_mission_prioritizes_weak_spots_then_syllabus_day() -> None:
    # Most recent weak spot wins (reversed order)
    p_recent = ProgressLog(
        next_day=3,
        weak_spots_to_drill=[
            "Hover box drift over 3 m",
            "Steep approach VRS risk",
        ],
    )
    assert recommend_mission_id(p_recent) == "steep_approach"

    # Keyword mapping across all 7 categories
    cases = [
        ("VRS descent warning", "steep_approach"),
        ("Hard touchdown with skid bounce", "precision_setdowns"),
        ("Wide downwind in EHLE south pattern", "ehle_circuit_3tng"),
        ("Pedal heading yaw in crosswind", "crosswind_hover_turns"),
        ("NR low during takeoff climb", "takeoff_vy_climb"),
        ("Excessive hover drift", "hover_box"),
        ("Mock checkride prep", "ppl_checkride_sortie"),
    ]
    for weak_spot, expected_id in cases:
        assert recommend_mission_id(ProgressLog(next_day=1, weak_spots_to_drill=[weak_spot])) == expected_id

    # Fallback by syllabus next_day when no weak spots match
    day_cases = [
        (1, "hover_box"),
        (5, "hover_box"),
        (6, "precision_setdowns"),
        (10, "precision_setdowns"),
        (11, "takeoff_vy_climb"),
        (15, "takeoff_vy_climb"),
        (16, "ehle_circuit_3tng"),
        (22, "ehle_circuit_3tng"),
        (23, "steep_approach"),
        (27, "steep_approach"),
        (28, "crosswind_hover_turns"),
        (32, "crosswind_hover_turns"),
        (33, "ppl_checkride_sortie"),
        (37, "ppl_checkride_sortie"),
    ]
    for day, expected_id in day_cases:
        assert recommend_mission_id(ProgressLog(next_day=day, weak_spots_to_drill=["Unmatched note"])) == expected_id
        assert recommend_mission_id(ProgressLog(next_day=day, weak_spots_to_drill=[])) == expected_id
