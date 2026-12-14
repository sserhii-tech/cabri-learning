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
    assert len(MISSION_IDS) == 9
    assert MISSION_IDS == (
        "hover_box",
        "precision_setdowns",
        "takeoff_vy_climb",
        "ehle_circuit_3tng",
        "steep_approach",
        "gusty_wind_hover",
        "crosswind_landings",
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

    # Keyword mapping across all 7 categories (including grader weak spots & plurals)
    cases = [
        ("VRS descent warning", "steep_approach"),
        ("Steep approaches below 25 kt", "steep_approach"),
        ("Hard touchdown with skid bounce", "precision_setdowns"),
        ("Complete 3 touchdowns without bounces", "precision_setdowns"),
        ("Controlled set-downs on pad", "precision_setdowns"),
        ("Wide downwind in EHLE south pattern", "ehle_circuit_3tng"),
        ("Practice circuits at EHLE", "ehle_circuit_3tng"),
        ("Pedal heading yaw in crosswind", "crosswind_hover_turns"),
        ("Hover pedal turns in wind", "crosswind_hover_turns"),
        ("NR low during takeoff climb", "takeoff_vy_climb"),
        ("Cabri G2 manifold pressure limit discipline (<=26 inHg)", "takeoff_vy_climb"),
        ("Excessive hover drift", "hover_box"),
        ("Spot hovering over pad", "hover_box"),
        ("Mock checkride prep", "ppl_checkride_sortie"),
    ]
    for weak_spot, expected_id in cases:
        assert recommend_mission_id(ProgressLog(next_day=1, weak_spots_to_drill=[weak_spot])) == expected_id

    # Word-boundary protection: substrings inside unrelated words must NOT match
    assert recommend_mission_id(ProgressLog(next_day=1, weak_spots_to_drill=["Review example return procedure"])) == "hover_box"
    assert recommend_mission_id(ProgressLog(next_day=16, weak_spots_to_drill=["Review example return procedure"])) == "ehle_circuit_3tng"

    # Fallback by syllabus next_day when no weak spots match
    day_cases = [
        (1, "hover_box"),
        (5, "hover_box"),
        (6, "precision_setdowns"),
        (9, "precision_setdowns"),
        (10, "takeoff_vy_climb"),
        (14, "takeoff_vy_climb"),
        (15, "ehle_circuit_3tng"),
        (20, "ehle_circuit_3tng"),
        (21, "steep_approach"),
        (24, "steep_approach"),
        (25, "gusty_wind_hover"),
        (27, "gusty_wind_hover"),
        (28, "crosswind_landings"),
        (30, "crosswind_landings"),
        (31, "crosswind_hover_turns"),
        (33, "crosswind_hover_turns"),
        (34, "ppl_checkride_sortie"),
        (37, "ppl_checkride_sortie"),
    ]
    for day, expected_id in day_cases:
        assert recommend_mission_id(ProgressLog(next_day=day, weak_spots_to_drill=["Unmatched note"])) == expected_id
        assert recommend_mission_id(ProgressLog(next_day=day, weak_spots_to_drill=[])) == expected_id


def test_mission_criteria_lines_match_grader_thresholds() -> None:
    expected_tokens = {
        "hover_box": ("45", "2-5", "2.0", "20", "95%", "0 VRS"),
        "precision_setdowns": ("3", "150", "3.5", "1.5", "1 bounce", "95%", "0 VRS"),
        "takeoff_vy_climb": ("1 takeoff", "40-60", "26.0", "95%", "0 VRS"),
        "ehle_circuit_3tng": ("3 T&Gs", "180", "2.0", "350-700", "55-82", "90%", "95%", "0 VRS"),
        "steep_approach": ("250", "160", "4.0", "1.8", "1 bnc", "95%", "0 VRS"),
        "gusty_wind_hover": ("60", "3.0", "2-6", "25", "95%", "0 VRS"),
        "crosswind_landings": ("3", "180", "4.5", "2.0", "1 bnc", "95%", "0 VRS"),
        "crosswind_hover_turns": ("60", "180", "2.5", "2-6", "95%", "0 VRS"),
        "ppl_checkride_sortie": ("30s", "2.0m", "4/4", "2", "150", "1.5", "95%", "97%", "26", "0 VRS"),
    }
    for mission_id, tokens in expected_tokens.items():
        brief = build_mission_brief(mission_id, rwy="23")
        joined = " | ".join(brief.criteria_lines)
        for token in tokens:
            assert token in joined, f"{mission_id} criteria_lines missing {token!r}: {brief.criteria_lines}"


def _make_debrief(**overrides):
    from app.models import (
        MsfsEhleSummary,
        MsfsEnvelopeSummary,
        MsfsFlightDebrief,
    )

    defaults = dict(
        session_id="20261130-120000-test01",
        started_at_utc="2026-11-30T12:00:00+00:00",
        ended_at_utc="2026-11-30T12:15:00+00:00",
        duration_s=900.0,
        airborne_s=820.0,
        overall_score=90,
        hover_segments=[],
        touchdowns=[],
        envelope=MsfsEnvelopeSummary(
            nr_min_rpm=520.0,
            nr_max_rpm=535.0,
            nr_in_green_pct=98.5,
            nr_low_events=0,
            nr_high_events=0,
            vrs_risk_events=0,
            max_map_inhg=24.5,
            skid_bounce_count=0,
        ),
        ehle=MsfsEhleSummary(
            near_ehle=True,
            min_distance_nm=0.2,
            inferred_rwy="23",
            south_side_pct=98.0,
            max_agl_ft=520.0,
        ),
        track_enu_m=[],
    )
    defaults.update(overrides)
    return MsfsFlightDebrief(**defaults)


def _build_circuit_track(mission: MissionBrief, laps: int = 3, skip_codes: set[str] | None = None):
    from app.models import MsfsTouchdownEvent, MsfsTrackPointENU

    skip = skip_codes or set()
    track: list[MsfsTrackPointENU] = []
    touchdowns: list[MsfsTouchdownEvent] = []
    t = 0.0
    for _lap in range(laps):
        track.append(MsfsTrackPointENU(t_rel_s=t, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, ias_kt=0.0, phase="ground"))
        t += 10.0
        for wp in mission.waypoints:
            if wp.code in skip or wp.code == "PAD":
                continue
            phase = "climb" if wp.code == "DEP" else ("cruise" if wp.code == "DW" else "descent_approach")
            agl = wp.target_agl_ft if wp.target_agl_ft is not None else 500.0
            ias = wp.target_ias_kt if wp.target_ias_kt is not None else 70.0
            track.append(
                MsfsTrackPointENU(
                    t_rel_s=t,
                    east_m=wp.east_m,
                    north_m=wp.north_m,
                    skid_agl_ft=agl,
                    ias_kt=ias,
                    phase=phase,
                )
            )
            t += 40.0
        track.append(MsfsTrackPointENU(t_rel_s=t, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, ias_kt=2.0, phase="ground"))
        touchdowns.append(
            MsfsTouchdownEvent(
                t_rel_s=t,
                vertical_speed_fpm=-90.0,
                groundspeed_kt=2.0,
                lateral_speed_kt=0.6,
            )
        )
        t += 10.0
    return track, touchdowns


def test_grade_ehle_circuit_3tng_passes_on_clean_rwy23_and_rwy05() -> None:
    from app.mission_grader import evaluate_mission

    for rwy, expected_dir in (("23", "RH"), ("05", "LH")):
        mission = build_mission_brief("ehle_circuit_3tng", rwy=rwy)
        track, touchdowns = _build_circuit_track(mission, laps=3)
        debrief = _make_debrief(
            ehle={
                "near_ehle": True,
                "min_distance_nm": 0.1,
                "inferred_rwy": rwy,
                "south_side_pct": 97.5,
                "max_agl_ft": 520.0,
            },
            track_enu_m=track,
            touchdowns=touchdowns,
        )
        ev = evaluate_mission(debrief, mission)
        assert ev.mission_id == "ehle_circuit_3tng"
        assert ev.rwy == rwy
        assert ev.circuit_dir == expected_dir
        assert ev.verdict == "PASS"
        assert ev.score == 100
        assert ev.completed_laps == 3
        assert ev.gates_hit == ["DEP", "DW", "BASE", "FINAL"]
        assert ev.failed_weak_spots == []
        assert ev.evaluated_at_utc
        assert all(c.status == "pass" for c in ev.checks)


def test_grade_ehle_circuit_3tng_fails_on_north_side_skipped_gate_few_tngs_drift_and_vrs() -> None:
    from app.mission_grader import evaluate_mission
    from app.models import MsfsTouchdownEvent, MsfsTrackPointENU

    mission = build_mission_brief("ehle_circuit_3tng", rwy="23")
    clean_track, clean_tds = _build_circuit_track(mission, laps=3)

    # 1. North-side violation (<75% south -> critical fail)
    north_debrief = _make_debrief(
        ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": 45.0, "max_agl_ft": 500.0},
        track_enu_m=clean_track,
        touchdowns=clean_tds,
    )
    ev_north = evaluate_mission(north_debrief, mission)
    assert ev_north.verdict == "NEEDS WORK"
    south_chk = next(c for c in ev_north.checks if c.id == "ehle_south")
    assert south_chk.status == "fail" and south_chk.critical is True

    # 2. Skipped BASE gate -> circuit_gates fails with 0 laps
    skip_track, skip_tds = _build_circuit_track(mission, laps=3, skip_codes={"BASE"})
    ev_skip = evaluate_mission(_make_debrief(track_enu_m=skip_track, touchdowns=skip_tds), mission)
    gate_chk = next(c for c in ev_skip.checks if c.id == "circuit_gates")
    assert gate_chk.status == "fail"
    assert ev_skip.completed_laps == 0
    assert "BASE" not in ev_skip.gates_hit

    # 2b. Wrong-order circuit (FINAL -> BASE -> DW -> DEP) -> 0 laps, fails
    rev_track = [
        MsfsTrackPointENU(
            t_rel_s=float(i * 30),
            east_m=wp.east_m,
            north_m=wp.north_m,
            skid_agl_ft=wp.target_agl_ft or 500.0,
            ias_kt=wp.target_ias_kt or 70.0,
            phase="cruise",
        )
        for i, wp in enumerate(reversed(mission.waypoints))
    ]
    ev_rev = evaluate_mission(_make_debrief(track_enu_m=rev_track, touchdowns=clean_tds), mission)
    assert next(c for c in ev_rev.checks if c.id == "circuit_gates").status == "fail"
    assert ev_rev.completed_laps == 0

    # 3. Double bounce must not inflate T&G count (2 real T&Gs + 1 bounce = 2, fails >=3)
    two_lap_track, two_tds = _build_circuit_track(mission, laps=2)
    bounce_td = MsfsTouchdownEvent(
        t_rel_s=two_tds[0].t_rel_s + 1.0,
        vertical_speed_fpm=-110.0,
        groundspeed_kt=2.5,
        lateral_speed_kt=0.8,
    )
    ev_bounce = evaluate_mission(
        _make_debrief(track_enu_m=two_lap_track, touchdowns=[two_tds[0], bounce_td, two_tds[1]]),
        mission,
    )
    td_cnt_chk = next(c for c in ev_bounce.checks if c.id == "td_count")
    assert td_cnt_chk.status == "fail"
    assert any("touch-and-gos" in ws.lower() for ws in ev_bounce.failed_weak_spots)

    # 4. Excessive touchdown drift + VSI -> td_smooth fails
    bad_tds = [
        MsfsTouchdownEvent(t_rel_s=td.t_rel_s, vertical_speed_fpm=-280.0, groundspeed_kt=8.5, lateral_speed_kt=3.5)
        for td in clean_tds
    ]
    ev_drift = evaluate_mission(_make_debrief(track_enu_m=clean_track, touchdowns=bad_tds), mission)
    smooth_chk = next(c for c in ev_drift.checks if c.id == "td_smooth")
    assert smooth_chk.status == "fail"

    # 5. VRS event on an otherwise perfect flight forces NEEDS WORK despite score >= 75
    ev_vrs = evaluate_mission(
        _make_debrief(
            track_enu_m=clean_track,
            touchdowns=clean_tds,
            envelope={"nr_in_green_pct": 99.0, "vrs_risk_events": 1, "max_map_inhg": 24.0, "skid_bounce_count": 0},
        ),
        mission,
    )
    assert ev_vrs.score >= 75
    assert ev_vrs.verdict == "NEEDS WORK"
    vrs_chk = next(c for c in ev_vrs.checks if c.id == "env_vrs")
    assert vrs_chk.status == "fail" and vrs_chk.critical is True

    # 6. Multi-failure + empty track / zero touchdowns caps failed_weak_spots at 3 and deduplicates
    ev_multi = evaluate_mission(
        _make_debrief(
            ehle={"near_ehle": False, "south_side_pct": 10.0, "max_agl_ft": 100.0},
            track_enu_m=[],
            touchdowns=[],
            envelope={"nr_in_green_pct": 70.0, "nr_low_events": 2, "vrs_risk_events": 2, "skid_bounce_count": 4},
        ),
        mission,
    )
    assert ev_multi.verdict == "NEEDS WORK"
    assert len(ev_multi.failed_weak_spots) == 3
    assert len({ws.lower() for ws in ev_multi.failed_weak_spots}) == 3


def test_grade_hover_box_precision_setdowns_and_takeoff_vy() -> None:
    from app.mission_grader import evaluate_mission
    from app.models import MsfsHoverSegment, MsfsTouchdownEvent, MsfsTrackPointENU

    # --- hover_box ---
    hover_mission = build_mission_brief("hover_box", rwy="23")
    pad = hover_mission.waypoints[0]
    good_hover = _make_debrief(
        hover_segments=[
            MsfsHoverSegment(
                duration_s=55.0,
                mean_skid_agl_ft=3.2,
                mean_drift_radius_m=1.2,
                heading_span_deg=12.0,
            )
        ],
        track_enu_m=[
            MsfsTrackPointENU(t_rel_s=10.0, east_m=pad.east_m, north_m=pad.north_m, skid_agl_ft=3.2, phase="hover")
        ],
    )
    ev_hover_ok = evaluate_mission(good_hover, hover_mission)
    assert ev_hover_ok.verdict == "PASS"
    assert ev_hover_ok.score == 100
    assert ev_hover_ok.gates_hit == ["PAD"]

    ev_hover_bad = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(
                    duration_s=20.0,
                    mean_skid_agl_ft=8.5,
                    mean_drift_radius_m=4.2,
                    heading_span_deg=45.0,
                )
            ]
        ),
        hover_mission,
    )
    assert ev_hover_bad.verdict == "NEEDS WORK"
    assert len(ev_hover_bad.failed_weak_spots) == 3

    ev_hover_zero = evaluate_mission(_make_debrief(hover_segments=[]), hover_mission)
    assert ev_hover_zero.verdict == "NEEDS WORK"
    assert any(c.critical and c.status == "fail" for c in ev_hover_zero.checks)

    # --- precision_setdowns ---
    td_mission = build_mission_brief("precision_setdowns", rwy="23")
    good_tds = [
        MsfsTouchdownEvent(t_rel_s=30.0, vertical_speed_fpm=-100.0, groundspeed_kt=2.0, lateral_speed_kt=0.5),
        MsfsTouchdownEvent(t_rel_s=90.0, vertical_speed_fpm=-130.0, groundspeed_kt=3.0, lateral_speed_kt=1.0),
        MsfsTouchdownEvent(t_rel_s=150.0, vertical_speed_fpm=-90.0, groundspeed_kt=1.5, lateral_speed_kt=0.4),
    ]
    ev_td_ok = evaluate_mission(_make_debrief(touchdowns=good_tds), td_mission)
    assert ev_td_ok.verdict == "PASS"
    assert ev_td_ok.score == 100

    ev_td_bad = evaluate_mission(
        _make_debrief(
            touchdowns=[
                MsfsTouchdownEvent(t_rel_s=30.0, vertical_speed_fpm=-240.0, groundspeed_kt=6.5, lateral_speed_kt=2.8),
                MsfsTouchdownEvent(t_rel_s=90.0, vertical_speed_fpm=-120.0, groundspeed_kt=2.0, lateral_speed_kt=0.5),
            ]
        ),
        td_mission,
    )
    assert ev_td_bad.verdict == "NEEDS WORK"
    assert next(c for c in ev_td_bad.checks if c.id == "td_count").status == "fail"
    assert next(c for c in ev_td_bad.checks if c.id == "td_smooth").status == "fail"

    ev_td_zero = evaluate_mission(_make_debrief(touchdowns=[]), td_mission)
    assert ev_td_zero.verdict == "NEEDS WORK"
    assert next(c for c in ev_td_zero.checks if c.id == "td_count").critical is True
    assert next(c for c in ev_td_zero.checks if c.id == "td_smooth").critical is True

    # --- takeoff_vy_climb ---
    vy_mission = build_mission_brief("takeoff_vy_climb", rwy="05")
    vy_track = [
        MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, ias_kt=0.0, phase="ground"),
        MsfsTrackPointENU(t_rel_s=5.0, east_m=10.0, north_m=10.0, skid_agl_ft=4.0, ias_kt=5.0, phase="hover"),
        MsfsTrackPointENU(t_rel_s=15.0, east_m=150.0, north_m=150.0, skid_agl_ft=120.0, ias_kt=48.0, phase="climb"),
        MsfsTrackPointENU(t_rel_s=25.0, east_m=400.0, north_m=400.0, skid_agl_ft=300.0, ias_kt=52.0, phase="climb"),
    ]
    ev_vy_ok = evaluate_mission(_make_debrief(track_enu_m=vy_track), vy_mission)
    assert ev_vy_ok.verdict == "PASS"
    assert ev_vy_ok.score == 100

    ev_vy_bad = evaluate_mission(
        _make_debrief(
            track_enu_m=[
                MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=120.0, ias_kt=28.0, phase="climb"),
            ],
            envelope={"nr_in_green_pct": 98.0, "nr_low_events": 1, "max_map_inhg": 28.0, "vrs_risk_events": 0},
        ),
        vy_mission,
    )
    assert ev_vy_bad.verdict == "NEEDS WORK"
    assert next(c for c in ev_vy_bad.checks if c.id == "to_count").status == "fail"
    assert next(c for c in ev_vy_bad.checks if c.id == "to_count").critical is True
    assert next(c for c in ev_vy_bad.checks if c.id == "climb_ias").status == "fail"
    assert next(c for c in ev_vy_bad.checks if c.id == "env_nr").critical is True
    assert next(c for c in ev_vy_bad.checks if c.id == "env_map").status == "fail"


def test_grade_steep_approach_pedal_turns_and_checkride() -> None:
    from app.mission_grader import evaluate_mission
    from app.models import MsfsHoverSegment, MsfsTouchdownEvent

    # --- steep_approach ---
    steep_mission = build_mission_brief("steep_approach", rwy="23")
    steep_tds = [
        MsfsTouchdownEvent(t_rel_s=60.0, vertical_speed_fpm=-110.0, groundspeed_kt=2.5, lateral_speed_kt=0.8),
        MsfsTouchdownEvent(t_rel_s=180.0, vertical_speed_fpm=-140.0, groundspeed_kt=3.2, lateral_speed_kt=1.2),
    ]
    ev_steep_ok = evaluate_mission(
        _make_debrief(
            ehle={"near_ehle": True, "south_side_pct": 96.0, "max_agl_ft": 320.0},
            touchdowns=steep_tds,
        ),
        steep_mission,
    )
    assert ev_steep_ok.verdict == "PASS"
    assert ev_steep_ok.score == 100

    ev_steep_vrs = evaluate_mission(
        _make_debrief(
            ehle={"near_ehle": True, "south_side_pct": 96.0, "max_agl_ft": 320.0},
            touchdowns=steep_tds,
            envelope={"nr_in_green_pct": 99.0, "vrs_risk_events": 1, "skid_bounce_count": 0},
        ),
        steep_mission,
    )
    assert ev_steep_vrs.verdict == "NEEDS WORK"
    assert next(c for c in ev_steep_vrs.checks if c.id == "env_vrs").critical is True

    ev_steep_low = evaluate_mission(
        _make_debrief(
            ehle={"near_ehle": True, "south_side_pct": 96.0, "max_agl_ft": 180.0},
            touchdowns=steep_tds,
        ),
        steep_mission,
    )
    assert next(c for c in ev_steep_low.checks if c.id == "steep_approaches").status == "fail"

    # --- crosswind_hover_turns ---
    turns_mission = build_mission_brief("crosswind_hover_turns", rwy="23")
    ev_turns_ok = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(
                    duration_s=70.0,
                    mean_skid_agl_ft=3.5,
                    mean_drift_radius_m=1.9,
                    heading_span_deg=240.0,
                )
            ]
        ),
        turns_mission,
    )
    assert ev_turns_ok.verdict == "PASS"
    assert ev_turns_ok.score == 100

    ev_turns_bad = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(
                    duration_s=40.0,
                    mean_skid_agl_ft=3.5,
                    mean_drift_radius_m=3.9,
                    heading_span_deg=80.0,
                )
            ]
        ),
        turns_mission,
    )
    assert ev_turns_bad.verdict == "NEEDS WORK"
    assert next(c for c in ev_turns_bad.checks if c.id == "pedal_sweep").status == "fail"

    # --- ppl_checkride_sortie ---
    chk_mission = build_mission_brief("ppl_checkride_sortie", rwy="23")
    chk_track, chk_tds = _build_circuit_track(chk_mission, laps=2)
    ev_chk_ok = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(
                    duration_s=35.0,
                    mean_skid_agl_ft=3.0,
                    mean_drift_radius_m=1.5,
                    heading_span_deg=15.0,
                )
            ],
            ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": 97.0, "max_agl_ft": 520.0},
            envelope={
                "nr_in_green_pct": 98.5,
                "nr_low_events": 0,
                "nr_high_events": 0,
                "vrs_risk_events": 0,
                "max_map_inhg": 25.0,
                "skid_bounce_count": 0,
            },
            track_enu_m=chk_track,
            touchdowns=chk_tds,
        ),
        chk_mission,
    )
    assert ev_chk_ok.verdict == "PASS"
    assert ev_chk_ok.score == 100
    assert ev_chk_ok.completed_laps == 2

    ev_chk_no_hover = evaluate_mission(
        _make_debrief(
            hover_segments=[],
            ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": 97.0, "max_agl_ft": 520.0},
            envelope={"nr_in_green_pct": 98.5, "vrs_risk_events": 0, "max_map_inhg": 25.0, "skid_bounce_count": 0},
            track_enu_m=chk_track,
            touchdowns=chk_tds,
        ),
        chk_mission,
    )
    assert ev_chk_no_hover.verdict == "NEEDS WORK"
    assert next(c for c in ev_chk_no_hover.checks if c.id == "chk_hover").critical is True

    ev_chk_nr_fail = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(duration_s=35.0, mean_skid_agl_ft=3.0, mean_drift_radius_m=1.5, heading_span_deg=15.0)
            ],
            ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": 97.0, "max_agl_ft": 520.0},
            envelope={
                "nr_in_green_pct": 96.0,
                "nr_low_events": 1,
                "nr_high_events": 0,
                "vrs_risk_events": 0,
                "max_map_inhg": 25.0,
                "skid_bounce_count": 0,
            },
            track_enu_m=chk_track,
            touchdowns=chk_tds,
        ),
        chk_mission,
    )
    assert ev_chk_nr_fail.verdict == "NEEDS WORK"
    assert next(c for c in ev_chk_nr_fail.checks if c.id == "env_nr").critical is True


def test_grader_edge_cases_unsorted_track_gradual_takeoff_single_wp_and_errors() -> None:
    from app.mission_grader import _count_takeoffs, evaluate_mission
    from app.models import MsfsHoverSegment, MsfsTrackPointENU

    # 1. Unsorted track_enu_m timestamps still pass ordered circuit gates & takeoff count
    ckt_mission = build_mission_brief("ehle_circuit_3tng", rwy="23")
    track, tds = _build_circuit_track(ckt_mission, laps=3)
    shuffled_track = list(reversed(track))
    ev_unsorted = evaluate_mission(_make_debrief(track_enu_m=shuffled_track, touchdowns=tds), ckt_mission)
    assert ev_unsorted.verdict == "PASS"
    assert ev_unsorted.completed_laps == 3
    assert ev_unsorted.gates_hit == ["DEP", "DW", "BASE", "FINAL"]

    vy_mission = build_mission_brief("takeoff_vy_climb", rwy="05")
    unsorted_vy_track = [
        MsfsTrackPointENU(t_rel_s=20.0, east_m=300.0, north_m=300.0, skid_agl_ft=250.0, ias_kt=50.0, phase="climb"),
        MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, ias_kt=0.0, phase="ground"),
        MsfsTrackPointENU(t_rel_s=10.0, east_m=100.0, north_m=100.0, skid_agl_ft=80.0, ias_kt=48.0, phase="climb"),
    ]
    ev_vy_unsorted = evaluate_mission(_make_debrief(track_enu_m=unsorted_vy_track), vy_mission)
    assert ev_vy_unsorted.verdict == "PASS"
    assert next(c for c in ev_vy_unsorted.checks if c.id == "to_count").status == "pass"

    # 2. Gradual lift-off (1.0 -> 3.0 -> 6.0 ft) with phase="hover" or phase="ground"
    gradual_hover = [
        MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=1.0, ias_kt=0.0, phase="hover"),
        MsfsTrackPointENU(t_rel_s=2.0, east_m=0.0, north_m=0.0, skid_agl_ft=3.0, ias_kt=5.0, phase="hover"),
        MsfsTrackPointENU(t_rel_s=4.0, east_m=10.0, north_m=10.0, skid_agl_ft=6.0, ias_kt=50.0, phase="hover"),
    ]
    assert _count_takeoffs(gradual_hover) == 1

    gradual_ground = [
        MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, ias_kt=0.0, phase="ground"),
        MsfsTrackPointENU(t_rel_s=2.0, east_m=0.0, north_m=0.0, skid_agl_ft=3.0, ias_kt=5.0, phase="ground"),
        MsfsTrackPointENU(t_rel_s=4.0, east_m=10.0, north_m=10.0, skid_agl_ft=6.0, ias_kt=50.0, phase="ground"),
    ]
    assert _count_takeoffs(gradual_ground) == 1

    # Normal low hover transition must not double-count
    low_hover_to = [
        MsfsTrackPointENU(t_rel_s=0.0, east_m=0.0, north_m=0.0, skid_agl_ft=0.0, phase="ground"),
        MsfsTrackPointENU(t_rel_s=1.0, east_m=0.0, north_m=0.0, skid_agl_ft=1.5, phase="hover"),
        MsfsTrackPointENU(t_rel_s=2.0, east_m=0.0, north_m=0.0, skid_agl_ft=1.8, phase="hover"),
        MsfsTrackPointENU(t_rel_s=3.0, east_m=0.0, north_m=0.0, skid_agl_ft=6.0, phase="climb"),
    ]
    assert _count_takeoffs(low_hover_to) == 1

    # 3. Single-waypoint missions do not inflate completed_laps
    hover_mission = build_mission_brief("hover_box", rwy="23")
    pad = hover_mission.waypoints[0]
    pad_track = [
        MsfsTrackPointENU(t_rel_s=float(i), east_m=pad.east_m, north_m=pad.north_m, skid_agl_ft=3.5, phase="hover")
        for i in range(60)
    ]
    ev_pad = evaluate_mission(
        _make_debrief(
            hover_segments=[
                MsfsHoverSegment(duration_s=60.0, mean_skid_agl_ft=3.5, mean_drift_radius_m=1.0, heading_span_deg=10.0)
            ],
            track_enu_m=pad_track,
        ),
        hover_mission,
    )
    assert ev_pad.verdict == "PASS"
    assert ev_pad.gates_hit == ["PAD"]
    assert ev_pad.completed_laps == 0

    # 4. Unknown mission_id raises ValueError
    bad_mission = hover_mission.model_copy(update={"id": "unknown_mission_xyz"})
    with pytest.raises(ValueError, match="Unsupported mission id"):
        evaluate_mission(_make_debrief(), bad_mission)

    # 5. ehle.south_side_pct=None triggers critical failure cleanly
    ev_none_south = evaluate_mission(
        _make_debrief(
            ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": None, "max_agl_ft": 500.0},
            track_enu_m=track,
            touchdowns=tds,
        ),
        ckt_mission,
    )
    assert ev_none_south.verdict == "NEEDS WORK"
    south_chk = next(c for c in ev_none_south.checks if c.id == "ehle_south")
    assert south_chk.status == "fail"
    assert south_chk.critical is True
    assert south_chk.measured == "No south-side data"


def test_mission_store_atomic_persistence_isolation_pruning_and_corrupt_recovery(tmp_path) -> None:
    from app.mission_grader import evaluate_mission
    from app.mission_store import MissionStore
    from app.models import MsfsHoverSegment

    alice_dir = tmp_path / "profiles" / "alice"
    sandbox_dir = tmp_path / "profiles" / "sandbox"
    alice_store = MissionStore(alice_dir)
    sandbox_store = MissionStore(sandbox_dir)

    # Missing file returns clean empty MissionState
    initial = alice_store.load()
    assert initial == MissionState()
    assert initial.armed_mission_id is None
    assert initial.rwy_override == "auto"
    assert initial.evaluations == {}
    assert alice_store.get_evaluation("missing") is None
    assert alice_store.latest_for_mission("hover_box") == (None, 0)

    # Arm mission + rwy_override, then update armed mission keeping rwy_override when None
    armed = alice_store.set_armed("hover_box", rwy_override="05")
    assert armed.armed_mission_id == "hover_box"
    assert armed.rwy_override == "05"
    reloaded = alice_store.load()
    assert reloaded.armed_mission_id == "hover_box"
    assert reloaded.rwy_override == "05"
    assert list(alice_dir.glob("*.tmp")) == []

    rearmed = alice_store.set_armed("ehle_circuit_3tng")
    assert rearmed.armed_mission_id == "ehle_circuit_3tng"
    assert rearmed.rwy_override == "05"

    # Per-profile isolation
    assert sandbox_store.load().armed_mission_id is None
    sandbox_store.set_armed("steep_approach", rwy_override="23")
    assert alice_store.load().armed_mission_id == "ehle_circuit_3tng"
    assert sandbox_store.load().armed_mission_id == "steep_approach"

    # Save multiple evaluations and check latest_for_mission + valid_session_ids pruning
    hover_mission = build_mission_brief("hover_box", rwy="23")
    ckt_mission = build_mission_brief("ehle_circuit_3tng", rwy="23")

    ev_h1 = evaluate_mission(
        _make_debrief(
            session_id="20261130-090000-h1",
            hover_segments=[MsfsHoverSegment(duration_s=50.0, mean_skid_agl_ft=3.0, mean_drift_radius_m=1.2, heading_span_deg=10.0)],
        ),
        hover_mission,
    ).model_copy(update={"evaluated_at_utc": "2026-11-30T09:05:00Z", "score": 82})

    ev_h2 = evaluate_mission(
        _make_debrief(
            session_id="20261130-110000-h2",
            hover_segments=[MsfsHoverSegment(duration_s=60.0, mean_skid_agl_ft=3.2, mean_drift_radius_m=1.0, heading_span_deg=8.0)],
        ),
        hover_mission,
    ).model_copy(update={"evaluated_at_utc": "2026-11-30T11:05:00+00:00", "score": 97})

    ev_ckt = evaluate_mission(_make_debrief(session_id="20261130-100000-c1"), ckt_mission).model_copy(
        update={"evaluated_at_utc": "2026-11-30T10:05:00+00:00"}
    )

    alice_store.save_evaluation(ev_h1.session_id, ev_h1)
    alice_store.save_evaluation(ev_ckt.session_id, ev_ckt)
    alice_store.save_evaluation(ev_h2.session_id, ev_h2)

    assert alice_store.get_evaluation(ev_h1.session_id) == ev_h1
    newest, count = alice_store.latest_for_mission("hover_box")
    assert count == 2
    assert newest is not None and newest.session_id == "20261130-110000-h2"
    assert newest.score == 97
    assert sandbox_store.latest_for_mission("hover_box") == (None, 0)

    # Pruning removes stale keys not in valid_session_ids | {session_id}
    ev_h3 = ev_h2.model_copy(update={"session_id": "20261130-120000-h3", "evaluated_at_utc": "2026-11-30T12:05:00+00:00"})
    pruned_state = alice_store.save_evaluation(
        ev_h3.session_id,
        ev_h3,
        valid_session_ids={"20261130-110000-h2"},
    )
    assert set(pruned_state.evaluations.keys()) == {"20261130-110000-h2", "20261130-120000-h3"}
    assert alice_store.get_evaluation(ev_h1.session_id) is None
    assert alice_store.get_evaluation(ev_ckt.session_id) is None
    assert list(alice_dir.glob("*.tmp")) == []

    # Disarm preserves evaluations
    disarmed = alice_store.set_armed(None)
    assert disarmed.armed_mission_id is None
    assert len(disarmed.evaluations) == 2

    # Corrupt JSON & schema recovery
    state_file = alice_dir / "mission_state.json"
    state_file.write_text("{corrupt json", encoding="utf-8")
    assert alice_store.load() == MissionState()
    state_file.write_text('{"evaluations": {"bad": {"score": "not-an-int"}}}', encoding="utf-8")
    assert alice_store.load() == MissionState()


async def test_gemini_cfi_debrief_injects_mission_evaluation_mock_and_http() -> None:
    import json
    from app.gemini_service import (
        GeminiCoachService,
        _format_mission_evaluation,
        _mock_flight_coach_reply,
    )
    from app.mission_grader import evaluate_mission

    mission = build_mission_brief("ehle_circuit_3tng", rwy="23")
    track, tds = _build_circuit_track(mission, laps=3)
    pass_flight = _make_debrief(track_enu_m=track, touchdowns=tds)
    pass_eval = evaluate_mission(pass_flight, mission)

    fail_flight = _make_debrief(
        ehle={"near_ehle": True, "inferred_rwy": "23", "south_side_pct": 55.0, "max_agl_ft": 520.0},
        track_enu_m=track,
        touchdowns=tds,
    )
    fail_eval = evaluate_mission(fail_flight, mission)
    warn_check = MissionCheckResult(
        id="td_smooth",
        category="touchdown",
        label="Touchdown smoothness",
        status="warn",
        measured="2.3 kt lat",
        target="<= 2.0 kt",
    )
    fail_eval_with_warn = fail_eval.model_copy(update={"checks": [*fail_eval.checks, warn_check]})

    formatted = _format_mission_evaluation(fail_eval_with_warn)
    assert mission.title in formatted
    assert "RWY 23 RH" in formatted
    assert "NEEDS WORK" in formatted
    assert f"{fail_eval_with_warn.score}/100" in formatted
    assert "[PASS]" in formatted
    assert "[WARN] Touchdown smoothness: 2.3 kt lat (target <= 2.0 kt)" in formatted
    assert "[FAIL]" in formatted

    # Mock reply without mission_eval remains unchanged
    plain_reply = _mock_flight_coach_reply(fail_flight)
    assert plain_reply.startswith("## MSFS Coach Debrief\n")

    # Mock reply with failing mission_eval
    cfi_fail = _mock_flight_coach_reply(fail_flight, mission_eval=fail_eval_with_warn)
    assert cfi_fail.startswith(f"## CFI Mission Debrief: {mission.title} (NEEDS WORK {fail_eval_with_warn.score}/100)")
    assert "South" in cfi_fail or "Touchdown" in cfi_fail
    assert fail_flight.session_id in cfi_fail

    # Mock reply with passing mission_eval mentions strengths
    cfi_pass = _mock_flight_coach_reply(pass_flight, mission_eval=pass_eval)
    assert cfi_pass.startswith(f"## CFI Mission Debrief: {mission.title} (PASS {pass_eval.score}/100)")
    assert pass_flight.session_id in cfi_pass

    # Mock mode GeminiCoachService
    mock_svc = GeminiCoachService(api_key="", model="gemini-test", tts_model="tts-test", allow_mock=True)
    mock_reply, mock_pages = await mock_svc.answer_voice_ptt(
        b"",
        "debrief",
        ProgressLog(next_day=16),
        "CFI instructions",
        latest_flight=fail_flight,
        mission_eval=fail_eval_with_warn,
    )
    assert mock_reply.startswith(f"## CFI Mission Debrief: {mission.title}")
    assert len(mock_pages) >= 1

    # Live HTTP mode with MockTransport
    captured_bodies: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        captured_bodies.append(body)
        if "quiz me" in body["contents"][0]["parts"][0]["text"]:
            payload = {
                "topic": "EHLE Circuit",
                "questions": [
                    {
                        "id": 1,
                        "stem": "Circuit direction for RWY 23?",
                        "options": {"A": "LH", "B": "RH", "C": "Both", "D": "None"},
                        "correct": "B",
                        "explanation": "RWY 23 uses a south-side right-hand circuit.",
                        "concept": "EHLE RWY 23 RH",
                    }
                ],
            }
            text = f"<quiz_json>{json.dumps(payload)}</quiz_json>"
        else:
            text = "## CFI Debrief\n- Good NR control.\n- Keep south of RWY 23."
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-test",
            tts_model="tts-test",
            allow_mock=False,
            client=client,
        )
        await svc.generate_lesson(
            ProgressLog(next_day=16),
            "CFI instructions",
            latest_flight=fail_flight,
            mission_eval=fail_eval_with_warn,
        )
        await svc.generate_quiz(
            ProgressLog(next_day=16),
            "CFI instructions",
            count=1,
            latest_flight=fail_flight,
            mission_eval=fail_eval_with_warn,
        )
        reply, pages = await svc.answer_voice_ptt(
            b"RIFF\x00\x00\x00\x00WAVE",
            "debrief",
            ProgressLog(next_day=16),
            "CFI instructions",
            latest_flight=fail_flight,
            mission_eval=fail_eval_with_warn,
        )

    assert "CFI Debrief" in reply and len(pages) == 1
    assert len(captured_bodies) == 3
    for body in captured_bodies:
        sys_text = body["systemInstruction"]["parts"][0]["text"]
        assert "## Instructor Mission Grade" in sys_text
        assert mission.title in sys_text
        assert "[FAIL]" in sys_text

    debrief_parts = captured_bodies[2]["contents"][0]["parts"]
    assert all("inlineData" not in part for part in debrief_parts)
    assert len(debrief_parts) == 1
    assert "mission" in debrief_parts[0]["text"].lower()



def test_api_missions_endpoints_auth_isolation_and_armed_auto_grading(tmp_path) -> None:
    import json
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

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
    sb_headers = {**headers, "X-Profile-Id": "sandbox"}

    # 1. 401 auth checks on all 5 new endpoints
    assert client.get("/api/v1/missions").status_code == 401
    assert client.get("/api/v1/missions/active").status_code == 401
    assert client.post("/api/v1/missions/select", json={"mission_id": "hover_box"}).status_code == 401
    assert client.post("/api/v1/flights/some-id/evaluate").status_code == 401
    assert client.get("/api/v1/flights/some-id/evaluation").status_code == 401

    # 2. Initial catalog, active mission, and health active_mission_id (auto mode)
    cat0 = client.get("/api/v1/missions", headers=headers)
    assert cat0.status_code == 200
    cat0_body = cat0.json()
    assert cat0_body["profile_id"] == "alice"
    assert cat0_body["active_rwy"] in ("05", "23")
    assert cat0_body["circuit_dir"] == ("LH" if cat0_body["active_rwy"] == "05" else "RH")
    assert cat0_body["armed_mission_id"] is None
    assert cat0_body["rwy_override"] == "auto"
    assert len(cat0_body["missions"]) == 9
    rec_id = cat0_body["recommended_mission_id"]
    assert rec_id in MISSION_IDS
    assert sum(1 for m in cat0_body["missions"] if m["is_recommended"]) == 1
    assert all(not m["is_armed"] for m in cat0_body["missions"])

    act0 = client.get("/api/v1/missions/active", headers=headers)
    assert act0.status_code == 200
    act0_body = act0.json()
    assert act0_body["profile_id"] == "alice"
    assert act0_body["selection_mode"] == "auto"
    assert act0_body["mission"]["id"] == rec_id
    assert act0_body["last_evaluation"] is None

    h0 = client.get("/api/v1/health", headers=headers)
    assert h0.status_code == 200
    assert h0.json()["active_mission_id"] == rec_id

    # 3. Select / arm ehle_circuit_3tng on alice, verify sandbox isolation & 404 on unknown ID
    bad_sel = client.post("/api/v1/missions/select", json={"mission_id": "unknown_mission"}, headers=headers)
    assert bad_sel.status_code == 404

    sel = client.post(
        "/api/v1/missions/select",
        json={"mission_id": "ehle_circuit_3tng", "rwy_override": "23"},
        headers=headers,
    )
    assert sel.status_code == 200
    sel_body = sel.json()
    assert sel_body["ok"] is True
    assert sel_body["profile_id"] == "alice"
    assert sel_body["selection_mode"] == "manual"
    assert sel_body["armed_mission_id"] == "ehle_circuit_3tng"
    assert sel_body["rwy_override"] == "23"
    assert sel_body["mission"]["id"] == "ehle_circuit_3tng"
    assert sel_body["mission"]["rwy"] == "23"
    assert sel_body["mission"]["circuit_dir"] == "RH"

    assert client.get("/api/v1/health", headers=headers).json()["active_mission_id"] == "ehle_circuit_3tng"

    # Sandbox remains isolated in auto mode
    sb_cat = client.get("/api/v1/missions", headers=sb_headers).json()
    assert sb_cat["profile_id"] == "sandbox"
    assert sb_cat["armed_mission_id"] is None
    sb_act = client.get("/api/v1/missions/active", headers=sb_headers).json()
    assert sb_act["selection_mode"] == "auto"

    # 4. Ingest flight debrief while ehle_circuit_3tng is armed -> auto-grades, persists & merges weak spots
    ckt_brief = build_mission_brief("ehle_circuit_3tng", rwy="23")
    track, tds = _build_circuit_track(ckt_brief, laps=2)
    debrief = _make_debrief(
        session_id="20261130-140000-armed1",
        started_at_utc="2026-11-30T14:00:00+00:00",
        overall_score=86,
        ehle={
            "near_ehle": True,
            "min_distance_nm": 0.1,
            "inferred_rwy": "23",
            "south_side_pct": 52.0,
            "max_agl_ft": 520.0,
        },
        track_enu_m=track,
        touchdowns=tds,
        detected_weak_spots=["Telemetry custom spot"],
    )
    ing = client.post("/api/v1/flights/debrief", json=debrief.model_dump(), headers=headers)
    assert ing.status_code == 200
    ing_body = ing.json()
    assert ing_body["ok"] is True
    assert ing_body["session_id"] == "20261130-140000-armed1"
    assert ing_body["profile_id"] == "alice"
    assert ing_body["overall_score"] == 86
    assert ing_body["total_flights"] == 1
    assert "mission_evaluation" in ing_body
    me = ing_body["mission_evaluation"]
    assert me["mission_id"] == "ehle_circuit_3tng"
    assert me["mission_title"] == ckt_brief.title
    assert me["verdict"] == "NEEDS WORK"
    assert isinstance(me["score"], int)
    assert me["total_checks"] >= 4
    assert me["passed_checks"] < me["total_checks"]
    assert ing_body["weak_spots_added"] >= 2

    # Persisted evaluation accessible via GET /api/v1/flights/{id}/evaluation
    ev_resp = client.get("/api/v1/flights/20261130-140000-armed1/evaluation", headers=headers)
    assert ev_resp.status_code == 200
    ev_body = ev_resp.json()
    assert ev_body["mission_id"] == "ehle_circuit_3tng"
    assert ev_body["verdict"] == "NEEDS WORK"
    assert ev_body["failed_weak_spots"]

    # Weak spots merged into alice/progress_log.json (and not sandbox)
    alice_prog = json.loads((tmp_path / "profiles" / "alice" / "progress_log.json").read_text(encoding="utf-8"))
    assert "Telemetry custom spot" in alice_prog["weak_spots_to_drill"]
    for ws in ev_body["failed_weak_spots"]:
        assert ws in alice_prog["weak_spots_to_drill"]
    sb_prog = json.loads((tmp_path / "profiles" / "sandbox" / "progress_log.json").read_text(encoding="utf-8"))
    assert sb_prog["weak_spots_to_drill"] == []

    # GET /api/v1/flights summary enriched with mission fields
    flts = client.get("/api/v1/flights", headers=headers).json()
    assert len(flts["flights"]) == 1
    assert flts["flights"][0]["mission_id"] == "ehle_circuit_3tng"
    assert flts["flights"][0]["mission_verdict"] == "NEEDS WORK"
    assert flts["flights"][0]["mission_score"] == ev_body["score"]

    # Catalog & active mission reflect attempt_count and last_evaluation
    cat1 = client.get("/api/v1/missions", headers=headers).json()
    ckt_item = next(m for m in cat1["missions"] if m["mission"]["id"] == "ehle_circuit_3tng")
    assert ckt_item["is_armed"] is True
    assert ckt_item["attempt_count"] == 1
    assert ckt_item["last_verdict"] == "NEEDS WORK"
    assert ckt_item["last_score"] == ev_body["score"]
    act1 = client.get("/api/v1/missions/active", headers=headers).json()
    assert act1["last_evaluation"]["session_id"] == "20261130-140000-armed1"

    # 5. Voice debrief mode includes mission title & verdict/score in transcript_summary
    ptt = client.post(
        "/api/v1/voice/ptt?mode=debrief&session_id=20261130-140000-armed1",
        content=b"",
        headers=headers,
    )
    assert ptt.status_code == 200
    summary_txt = ptt.json()["transcript_summary"]
    assert ckt_brief.title in summary_txt
    assert "NEEDS WORK" in summary_txt
    assert f"{ev_body['score']}/100" in summary_txt

    # 6. Manual re-grading POST /api/v1/flights/{id}/evaluate?mission_id=hover_box + error paths
    re_ev = client.post(
        "/api/v1/flights/20261130-140000-armed1/evaluate?mission_id=hover_box",
        headers=headers,
    )
    assert re_ev.status_code == 200
    re_ev_body = re_ev.json()
    assert re_ev_body["mission_id"] == "hover_box"
    assert re_ev_body["session_id"] == "20261130-140000-armed1"

    saved_re_ev = client.get("/api/v1/flights/20261130-140000-armed1/evaluation", headers=headers)
    assert saved_re_ev.status_code == 200
    assert saved_re_ev.json()["mission_id"] == "hover_box"

    # Error cases: invalid ID (400), missing flight/eval (404), unknown mission (404)
    assert client.post("/api/v1/flights/.hidden/evaluate", headers=headers).status_code == 400
    assert client.get("/api/v1/flights/.hidden/evaluation", headers=headers).status_code == 400
    assert client.post("/api/v1/flights/missing-flight/evaluate", headers=headers).status_code == 404
    assert client.get("/api/v1/flights/missing-flight/evaluation", headers=headers).status_code == 404
    assert (
        client.post(
            "/api/v1/flights/20261130-140000-armed1/evaluate?mission_id=unknown_mission",
            headers=headers,
        ).status_code
        == 404
    )

    # 7. Reset back to "auto" mode and verify disarmed debrief stays v1.0 backwards-compatible
    auto_sel = client.post(
        "/api/v1/missions/select",
        json={"mission_id": "auto", "rwy_override": "auto"},
        headers=headers,
    )
    assert auto_sel.status_code == 200
    auto_body = auto_sel.json()
    assert auto_body["selection_mode"] == "auto"
    assert auto_body["armed_mission_id"] is None
    assert auto_body["rwy_override"] == "auto"

    debrief2 = _make_debrief(
        session_id="20261130-150000-disarmed2",
        started_at_utc="2026-11-30T15:00:00+00:00",
        overall_score=92,
        detected_weak_spots=[],
    )
    ing2 = client.post("/api/v1/flights/debrief", json=debrief2.model_dump(), headers=headers)
    assert ing2.status_code == 200
    assert set(ing2.json().keys()) == {
        "ok",
        "session_id",
        "profile_id",
        "overall_score",
        "weak_spots_added",
        "synced_github",
        "total_flights",
    }


def test_mission_brief_and_graded_msfs_debrief_4gray_screens_and_emulator(tmp_path) -> None:
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.ehle_weather import parse_ehle_metar
    from app.epd_pack import FRAME_BYTES_4GRAY, unpack_4gray
    from app.main import create_app
    from app.mission_grader import evaluate_mission
    from app.renderer import EinkRenderer

    renderer = EinkRenderer()
    wx = parse_ehle_metar("EHLE 301225Z 24012KT 9999 FEW025 14/07 Q1018")

    # 1. render_mission_brief in landscape & portrait (armed+eval and un-armed+no-eval)
    ckt_mission = build_mission_brief("ehle_circuit_3tng", rwy="23")
    hover_mission = build_mission_brief("hover_box", rwy="23")
    track, tds = _build_circuit_track(ckt_mission, laps=2)
    debrief = _make_debrief(
        session_id="20261130-160000-vis01",
        ehle={"near_ehle": True, "min_distance_nm": 0.1, "inferred_rwy": "23", "south_side_pct": 62.0, "max_agl_ft": 510.0},
        track_enu_m=track,
        touchdowns=tds,
    )
    ev = evaluate_mission(debrief, ckt_mission)

    for mission, idx, armed, rec, last_ev in [
        (ckt_mission, 3, True, False, ev),
        (hover_mission, 0, False, True, None),
    ]:
        for orient in ("landscape", "portrait"):
            img = renderer.render_mission_brief(
                mission,
                index=idx,
                total=7,
                wx=wx,
                is_armed=armed,
                is_recommended=rec,
                last_eval=last_ev,
                orientation=orient,
                cursor=2 if armed else None,
            )
            packed = renderer.encode(img, orient, "4gray")
            assert len(packed) == FRAME_BYTES_4GRAY == 96000
            unpacked = unpack_4gray(packed)
            assert unpacked.size == (800, 480)
            assert set(unpacked.tobytes()) == {0, 85, 170, 255}

    # 2. render_msfs_debrief with evaluation + mission_waypoints vs without
    for orient in ("landscape", "portrait"):
        plain_img = renderer.render_msfs_debrief(debrief, index=0, total=1, orientation=orient)
        graded_img = renderer.render_msfs_debrief(
            debrief,
            index=0,
            total=1,
            orientation=orient,
            evaluation=ev,
            mission_waypoints=ckt_mission.waypoints,
        )
        plain_packed = renderer.encode(plain_img, orient, "4gray")
        graded_packed = renderer.encode(graded_img, orient, "4gray")
        assert len(plain_packed) == FRAME_BYTES_4GRAY == 96000
        assert len(graded_packed) == FRAME_BYTES_4GRAY == 96000
        assert set(unpack_4gray(plain_packed).tobytes()) == {0, 85, 170, 255}
        assert set(unpack_4gray(graded_packed).tobytes()) == {0, 85, 170, 255}
        assert plain_packed != graded_packed

    # 3. HTTP endpoints & emulator HTML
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

    r_land = client.get("/api/v1/screen/mission?orientation=landscape&page=3", headers=headers)
    assert r_land.status_code == 200
    assert r_land.headers["X-Pixel-Format"] == "4gray"
    assert r_land.headers["X-Orientation"] == "landscape"
    assert r_land.headers["X-Total-Pages"] == "9"
    assert len(r_land.content) == 96000

    r_port = client.get("/api/v1/screen/mission?orientation=portrait&page=0", headers=headers)
    assert r_port.status_code == 200
    assert r_port.headers["X-Pixel-Format"] == "4gray"
    assert r_port.headers["X-Orientation"] == "portrait"
    assert r_port.headers["X-Total-Pages"] == "9"
    assert len(r_port.content) == 96000

    r_png = client.get("/debug/preview/mission?orientation=landscape&page=3", headers=headers)
    assert r_png.status_code == 200
    assert r_png.content.startswith(b"\x89PNG")

    # Ungraded vs graded msfs_debrief via HTTP
    assert client.post("/api/v1/flights/debrief", json=debrief.model_dump(), headers=headers).status_code == 200
    r_ungraded = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0", headers=headers)
    assert r_ungraded.status_code == 200
    assert r_ungraded.headers["X-Pixel-Format"] == "4gray"
    assert len(r_ungraded.content) == 96000

    assert (
        client.post(
            "/api/v1/missions/select",
            json={"mission_id": "ehle_circuit_3tng", "rwy_override": "23"},
            headers=headers,
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/flights/{debrief.session_id}/evaluate", headers=headers).status_code == 200
    r_graded = client.get("/api/v1/screen/msfs_debrief?orientation=landscape&page=0", headers=headers)
    assert r_graded.status_code == 200
    assert r_graded.headers["X-Pixel-Format"] == "4gray"
    assert len(r_graded.content) == 96000
    assert r_graded.content != r_ungraded.content

    r_emu = client.get("/emulator")
    assert r_emu.status_code == 200
    assert 'id="missionBriefBtn"' in r_emu.text
    assert "/api/v1/missions/select" in r_emu.text
    assert '"mission"' in r_emu.text


def test_home_rotary_pills_highlight_missions_debrief_and_settings(tmp_path: Path):
    from fastapi.testclient import TestClient
    from app.config import Settings
    from app.main import create_app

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
    frames = []
    for cur in range(7):
        resp = client.get(f"/api/v1/screen/home?orientation=portrait&cursor={cur}", headers=headers)
        assert resp.status_code == 200
        assert len(resp.content) == 48000
        frames.append(resp.content)
    assert len(set(frames)) == 7

    for hub in ("comms", "sim_practice", "kneepad", "progress"):
        r_hub = client.get(f"/api/v1/screen/{hub}?orientation=portrait&cursor=0", headers=headers)
        assert r_hub.status_code == 200
        assert len(r_hub.content) == 48000

    r_vol0 = client.get("/api/v1/screen/settings?orientation=portrait&volume=20", headers=headers)
    r_vol1 = client.get("/api/v1/screen/settings?orientation=portrait&volume=90", headers=headers)
    assert r_vol0.status_code == 200 and r_vol1.status_code == 200
    assert r_vol0.content != r_vol1.content

    emu = client.get("/emulator")
    assert emu.status_code == 200
    assert 'if (screenId === "home") return 7;' in emu.text
    assert 'state.screen === "home" && state.cursor === 2' in emu.text
    assert 'state.screen === "home" && state.cursor === 3' in emu.text
    assert 'state.screen === "home" && state.cursor === 4' in emu.text
    assert 'state.screen === "home" && state.cursor === 5' in emu.text
    assert 'state.screen === "home" && state.cursor === 6' in emu.text
def test_sim_weather_prescriptions_live_vs_custom_and_advisories() -> None:
    from app.ehle_weather import parse_ehle_metar
    from app.missions import compute_sim_weather

    # Calm moist EHLE day (carb-ice risk): hover_box uses LIVE WX, crosswind_landings prescribes custom 90-deg XW
    wx_calm = parse_ehle_metar("EHLE 301225Z 23005KT 9999 FEW030 06/04 Q1022")
    hb_wx = compute_sim_weather("hover_box", rwy="23", wx=wx_calm)
    assert hb_wx.mode == "live"
    assert hb_wx.wind_speed_kt == 5 and hb_wx.qnh_hpa == 1022
    assert any("CARB ICE" in a for a in hb_wx.advisories)

    xw23 = compute_sim_weather("crosswind_landings", rwy="23", wx=wx_calm)
    assert xw23.mode == "custom"
    assert xw23.wind_dir_deg == 320  # 232 + 90 -> 320 deg R crosswind
    assert xw23.wind_speed_kt == 12 and xw23.wind_gust_kt == 17
    assert any("XW" in a for a in xw23.advisories)

    xw05 = compute_sim_weather("crosswind_landings", rwy="05", wx=wx_calm)
    assert xw05.mode == "custom"
    assert xw05.wind_dir_deg == 140  # 052 + 90 -> 140 deg R crosswind

    # Gusty EHLE day: gusty_wind_hover uses LIVE WX, hover_box switches to calm custom MSFS preset
    wx_gusty = parse_ehle_metar("EHLE 301225Z 24014G21KT 9999 SCT030 14/06 Q1010")
    gh_wx = compute_sim_weather("gusty_wind_hover", rwy="23", wx=wx_gusty)
    assert gh_wx.mode == "live"
    assert gh_wx.wind_gust_kt == 21
    hb_gusty = compute_sim_weather("hover_box", rwy="23", wx=wx_gusty)
    assert hb_gusty.mode == "custom"
    assert hb_gusty.wind_speed_kt == 5

    # Warm takeoff_vy_climb prescribes warm custom weather on cool day so MAP margin is actually trained
    vy_cool = compute_sim_weather("takeoff_vy_climb", rwy="23", wx=wx_calm)
    assert vy_cool.mode == "custom"
    assert vy_cool.temp_c == 26 and vy_cool.qnh_hpa == 1004


def test_weather_aware_mission_recommendation() -> None:
    from app.ehle_weather import parse_ehle_metar

    wx_gusty = parse_ehle_metar("EHLE 301225Z 23015G21KT 9999 FEW030 12/05 Q1011")
    wx_xwind = parse_ehle_metar("EHLE 301225Z 31012KT 9999 FEW030 12/05 Q1013")

    # Early student (< Day 10) stays on syllabus basics even in gusty weather
    assert recommend_mission_id(ProgressLog(next_day=3), wx=wx_gusty) == "hover_box"
    # Day >= 10 gets weather-matched drill
    assert recommend_mission_id(ProgressLog(next_day=16), wx=wx_gusty) == "gusty_wind_hover"
    assert recommend_mission_id(ProgressLog(next_day=16), wx=wx_xwind) == "crosswind_landings"
    # Weak spots still override weather
    assert (
        recommend_mission_id(ProgressLog(next_day=16, weak_spots_to_drill=["VRS risk"]), wx=wx_gusty)
        == "steep_approach"
    )
    assert (
        recommend_mission_id(ProgressLog(next_day=2, weak_spots_to_drill=["Gusty turbulence hover"]))
        == "gusty_wind_hover"
    )


def test_grade_gusty_hover_crosswind_landings_wind_limit_and_wind_adjustment() -> None:
    from app.mission_grader import evaluate_mission
    from app.models import MsfsHoverSegment, MsfsTouchdownEvent

    # 1. Gusty hover passes cleanly in 18 kt wind (with wind-adjusted drift allowance up to 3.5 m)
    gh_brief = build_mission_brief("gusty_wind_hover", rwy="23")
    gh_pass = _make_debrief(
        hover_segments=[
            MsfsHoverSegment(duration_s=65.0, mean_skid_agl_ft=3.5, mean_drift_radius_m=3.3, heading_span_deg=20.0)
        ],
        envelope={"nr_in_green_pct": 98.0, "vrs_risk_events": 0, "max_wind_kt": 18.0, "wind_limit_exceeded": False},
    )
    ev_gh = evaluate_mission(gh_pass, gh_brief)
    assert ev_gh.verdict == "PASS"
    assert any("wind-adj" in c.target for c in ev_gh.checks if c.id == "hover_drift_agl")

    # Wind limit exceeded -> critical fail -> NEEDS WORK
    gh_exceed = _make_debrief(
        hover_segments=[
            MsfsHoverSegment(duration_s=65.0, mean_skid_agl_ft=3.5, mean_drift_radius_m=1.5, heading_span_deg=10.0)
        ],
        envelope={"nr_in_green_pct": 99.0, "vrs_risk_events": 0, "max_wind_kt": 28.0, "wind_limit_exceeded": True},
    )
    ev_lim = evaluate_mission(gh_exceed, gh_brief)
    assert ev_lim.verdict == "NEEDS WORK"
    assert any(c.id == "env_wind" and c.critical and c.status == "fail" for c in ev_lim.checks)

    # 2. Crosswind landings pass with 3 controlled touchdowns, fail with excessive side-drift
    xw_brief = build_mission_brief("crosswind_landings", rwy="23")
    xw_pass = _make_debrief(
        touchdowns=[
            MsfsTouchdownEvent(t_rel_s=30.0, vertical_speed_fpm=-110.0, groundspeed_kt=3.5, lateral_speed_kt=1.6, grade="smooth"),
            MsfsTouchdownEvent(t_rel_s=90.0, vertical_speed_fpm=-130.0, groundspeed_kt=4.0, lateral_speed_kt=1.8, grade="smooth"),
            MsfsTouchdownEvent(t_rel_s=150.0, vertical_speed_fpm=-120.0, groundspeed_kt=3.8, lateral_speed_kt=1.5, grade="smooth"),
        ],
        envelope={"nr_in_green_pct": 97.0, "vrs_risk_events": 0, "max_wind_kt": 15.0, "skid_bounce_count": 0},
    )
    assert evaluate_mission(xw_pass, xw_brief).verdict == "PASS"

    xw_fail = _make_debrief(
        touchdowns=[
            MsfsTouchdownEvent(t_rel_s=30.0, vertical_speed_fpm=-290.0, groundspeed_kt=8.5, lateral_speed_kt=4.5, grade="hard"),
        ],
        envelope={"nr_in_green_pct": 97.0, "vrs_risk_events": 0, "max_wind_kt": 12.0, "skid_bounce_count": 3},
    )
    ev_xwf = evaluate_mission(xw_fail, xw_brief)
    assert ev_xwf.verdict == "NEEDS WORK"
    assert any("crosswind" in ws.lower() for ws in ev_xwf.failed_weak_spots)


async def test_gemini_injects_live_ehle_metar_and_real_qnh() -> None:
    import json
    import httpx
    from app.ehle_weather import parse_ehle_metar
    from app.gemini_service import GeminiCoachService

    wx = parse_ehle_metar("EHLE 301225Z 24014G21KT 9999 SCT030 06/04 Q1024")
    mock_svc = GeminiCoachService(api_key="", model="gemini-test", tts_model="tts-test", allow_mock=True)
    rt_reply, _ = await mock_svc.answer_voice_ptt(b"RIFF....", "rt_drill", ProgressLog(next_day=5), "inst", weather=wx)
    assert "QNH 1024" in rt_reply

    captured: list[dict] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(json.loads(request.content))
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "## CFI Reply\nCopy."}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        live_svc = GeminiCoachService(
            api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=http_client
        )
        await live_svc.answer_voice_ptt(b"", "debrief", ProgressLog(next_day=15), "Base", weather=wx)

    sys_text = captured[0]["systemInstruction"]["parts"][0]["text"]
    assert "## Live EHLE METAR" in sys_text
    assert "240/14G21 kt" in sys_text
    assert "QNH: 1024 hPa" in sys_text
    assert "CARB ICE RISK" in sys_text
