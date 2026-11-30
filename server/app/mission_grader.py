from __future__ import annotations

import math
from datetime import datetime, timezone

from app.models import (
    MissionBrief,
    MissionCheckResult,
    MissionEvaluation,
    MissionWaypoint,
    MsfsFlightDebrief,
    MsfsHoverSegment,
    MsfsTrackPointENU,
)

_STATUS_POINTS: dict[str, int] = {
    "pass": 100,
    "warn": 65,
    "fail": 0,
}


def _median(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    n = len(ordered)
    mid = n // 2
    if n % 2 == 1:
        return float(ordered[mid])
    return float((ordered[mid - 1] + ordered[mid]) / 2.0)


def _is_airborne(pt: MsfsTrackPointENU) -> bool:
    return pt.phase != "ground" or pt.skid_agl_ft >= 5.0


def _evaluate_ordered_gates(
    track: list[MsfsTrackPointENU],
    waypoints: list[MissionWaypoint],
) -> tuple[list[str], int]:
    """Evaluate airborne waypoint hits and ordered lap completions."""
    if not track or not waypoints:
        return ([], 0)

    ordered_track = sorted(track, key=lambda pt: pt.t_rel_s)
    ever_hit: set[str] = set()
    next_idx = 0
    completed_laps = 0

    for pt in ordered_track:
        if not _is_airborne(pt):
            continue
        for wp in waypoints:
            if math.hypot(pt.east_m - wp.east_m, pt.north_m - wp.north_m) <= wp.radius_m:
                ever_hit.add(wp.code)
        if len(waypoints) > 1:
            target = waypoints[next_idx]
            if math.hypot(pt.east_m - target.east_m, pt.north_m - target.north_m) <= target.radius_m:
                next_idx += 1
                if next_idx == len(waypoints):
                    completed_laps += 1
                    next_idx = 0

    gates_hit = [wp.code for wp in waypoints if wp.code in ever_hit]
    return (gates_hit, completed_laps)


def _count_takeoffs(track: list[MsfsTrackPointENU]) -> int:
    """Count ground-to-airborne takeoff transitions without double-counting."""
    if len(track) < 2:
        return 0

    ordered_track = sorted(track, key=lambda pt: pt.t_rel_s)
    takeoffs = 0
    first = ordered_track[0]
    grounded = (first.phase == "ground" and first.skid_agl_ft < 5.0) or first.skid_agl_ft < 2.0
    prev = first

    for curr in ordered_track[1:]:
        if grounded:
            if (prev.phase == "ground" and curr.phase != "ground") or curr.skid_agl_ft >= 5.0:
                takeoffs += 1
                grounded = False
        else:
            if (curr.phase == "ground" and curr.skid_agl_ft < 5.0) or (
                curr.skid_agl_ft < 2.0 and prev.skid_agl_ft >= 2.0
            ):
                grounded = True
        prev = curr

    return takeoffs


def _count_touch_and_gos(debrief: MsfsFlightDebrief) -> int:
    """Count genuine touch-and-gos separated by an airborne track sample."""
    tds = sorted(debrief.touchdowns, key=lambda td: td.t_rel_s)
    if len(tds) <= 1 or not debrief.track_enu_m:
        return len(tds)

    count = 1
    prev_t = tds[0].t_rel_s
    for td in tds[1:]:
        has_airborne = any(
            (pt.phase != "ground" or pt.skid_agl_ft >= 15.0)
            for pt in debrief.track_enu_m
            if prev_t < pt.t_rel_s < td.t_rel_s
        )
        if has_airborne:
            count += 1
        prev_t = td.t_rel_s
    return count


def _weighted_hover_mean(segments: list[MsfsHoverSegment], field: str) -> float:
    if not segments:
        return 0.0
    total_dur = sum(max(0.0, seg.duration_s) for seg in segments)
    if total_dur > 0.0:
        return sum(float(getattr(seg, field)) * max(0.0, seg.duration_s) for seg in segments) / total_dur
    return sum(float(getattr(seg, field)) for seg in segments) / len(segments)


def _envelope_checks(
    debrief: MsfsFlightDebrief,
    *,
    nr_min_pct: float = 95.0,
    require_zero_nr_events: bool = False,
    max_map_inhg: float | None = None,
) -> list[MissionCheckResult]:
    env = debrief.envelope
    checks: list[MissionCheckResult] = []

    nr_events_ok = (not require_zero_nr_events) or (env.nr_low_events == 0 and env.nr_high_events == 0)
    if env.nr_in_green_pct >= nr_min_pct and nr_events_ok:
        nr_status = "pass"
        nr_critical = False
        nr_ws = None
    elif env.nr_in_green_pct >= 90.0 and env.nr_low_events == 0:
        nr_status = "warn"
        nr_critical = False
        nr_ws = None
    else:
        nr_status = "fail"
        nr_critical = env.nr_low_events > 0 or env.nr_in_green_pct < 90.0
        nr_ws = "Cabri G2 Rotor NR discipline (515-540 RPM green arc)"

    nr_target = f">={nr_min_pct:.0f}% green" + (", 0 NR events" if require_zero_nr_events else "")
    checks.append(
        MissionCheckResult(
            id="env_nr",
            category="envelope",
            label="Rotor NR green arc",
            status=nr_status,
            critical=nr_critical,
            measured=f"{env.nr_in_green_pct:.1f}% (L:{env.nr_low_events} H:{env.nr_high_events})",
            target=nr_target,
            weak_spot=nr_ws,
        )
    )

    vrs_pass = env.vrs_risk_events == 0
    checks.append(
        MissionCheckResult(
            id="env_vrs",
            category="envelope",
            label="VRS avoidance",
            status="pass" if vrs_pass else "fail",
            critical=True,
            measured=f"{env.vrs_risk_events} VRS event(s)",
            target="0 VRS events",
            weak_spot=None if vrs_pass else "VRS avoidance (avoid <30 kt with >500 fpm descent)",
        )
    )

    if max_map_inhg is not None:
        if env.max_map_inhg <= max_map_inhg:
            map_status = "pass"
            map_ws = None
        elif env.max_map_inhg <= max_map_inhg + 1.0:
            map_status = "warn"
            map_ws = None
        else:
            map_status = "fail"
            map_ws = "Cabri G2 manifold pressure limit discipline (<=26 inHg)"

        checks.append(
            MissionCheckResult(
                id="env_map",
                category="envelope",
                label="Manifold pressure limit",
                status=map_status,
                critical=False,
                measured=f"{env.max_map_inhg:.1f} inHg max",
                target=f"<={max_map_inhg:.1f} inHg",
                weak_spot=map_ws,
            )
        )

    if env.wind_limit_exceeded:
        checks.append(
            MissionCheckResult(
                id="env_wind",
                category="envelope",
                label="Cabri wind/gust limit",
                status="fail",
                critical=True,
                measured=f"{env.max_wind_kt:.0f} kt (limit exceeded)",
                target="Within POH wind limit",
                weak_spot="Cabri G2 wind limit discipline (avoid >=25 kt hover wind)",
            )
        )

    return checks


def _touchdown_smooth_check(
    debrief: MsfsFlightDebrief,
    *,
    max_vsi_fpm: float,
    max_gs_kt: float,
    max_lat_kt: float,
    max_bounces: int,
) -> MissionCheckResult:
    tds = debrief.touchdowns
    high_wind = debrief.envelope.max_wind_kt >= 14.0
    eff_gs = max_gs_kt + (1.0 if high_wind else 0.0)
    eff_lat = max_lat_kt + (0.5 if high_wind else 0.0)
    adj_note = " (wind-adj)" if high_wind else ""
    target_str = f"|VS|<={max_vsi_fpm:.0f} fpm, GS<={eff_gs:.1f}, lat<={eff_lat:.1f} kt{adj_note}"
    weak_spot = f"Zero-drift smooth set-down (|VSI| <= {max_vsi_fpm:.0f} fpm, lat <= {eff_lat:.1f} kt)"

    if not tds:
        return MissionCheckResult(
            id="td_smooth",
            category="touchdown",
            label="Touchdown smoothness & drift",
            status="fail",
            critical=True,
            measured="No touchdowns",
            target=target_str,
            weak_spot=weak_spot,
        )

    worst_vsi = max(abs(td.vertical_speed_fpm) for td in tds)
    worst_gs = max(abs(td.groundspeed_kt) for td in tds)
    worst_lat = max(abs(td.lateral_speed_kt) for td in tds)
    bounces = debrief.envelope.skid_bounce_count

    if (
        worst_vsi <= max_vsi_fpm
        and worst_gs <= eff_gs
        and worst_lat <= eff_lat
        and bounces <= max_bounces
    ):
        status = "pass"
        ws = None
    elif (
        worst_vsi <= max_vsi_fpm + 50.0
        and worst_gs <= eff_gs + 1.5
        and worst_lat <= eff_lat + 0.5
        and bounces <= max_bounces + 1
    ):
        status = "warn"
        ws = None
    else:
        status = "fail"
        ws = weak_spot

    return MissionCheckResult(
        id="td_smooth",
        category="touchdown",
        label="Touchdown smoothness & drift",
        status=status,
        critical=False,
        measured=f"VS {worst_vsi:.0f} fpm, GS {worst_gs:.1f}, lat {worst_lat:.1f} kt, {bounces} bnc",
        target=target_str,
        weak_spot=ws,
    )


def _touchdown_checks(
    debrief: MsfsFlightDebrief,
    *,
    min_count: int,
    max_vsi_fpm: float,
    max_gs_kt: float,
    max_lat_kt: float,
    max_bounces: int,
    use_tng_count: bool = False,
    mission_label: str = "",
) -> list[MissionCheckResult]:
    count = _count_touch_and_gos(debrief) if use_tng_count else len(debrief.touchdowns)
    passed = count >= min_count

    if use_tng_count:
        label = "Touch-and-gos completed"
        measured = f"{count} T&G(s)"
        target = f">={min_count} T&Gs"
        ws = (
            f"{mission_label}: complete {min_count} touch-and-gos"
            if mission_label
            else f"Complete {min_count} touch-and-gos"
        )
    else:
        label = "Touchdowns completed"
        measured = f"{count} touchdown(s)"
        target = f">={min_count} touchdowns"
        ws = f"Complete {min_count} precision touchdowns"

    count_chk = MissionCheckResult(
        id="td_count",
        category="touchdown",
        label=label,
        status="pass" if passed else "fail",
        critical=(count == 0),
        measured=measured,
        target=target,
        weak_spot=None if passed else ws,
    )
    smooth_chk = _touchdown_smooth_check(
        debrief,
        max_vsi_fpm=max_vsi_fpm,
        max_gs_kt=max_gs_kt,
        max_lat_kt=max_lat_kt,
        max_bounces=max_bounces,
    )
    return [count_chk, smooth_chk]


def _ehle_south_check(
    debrief: MsfsFlightDebrief,
    mission: MissionBrief,
    *,
    pass_pct: float,
    warn_pct: float,
) -> MissionCheckResult:
    near = debrief.ehle.near_ehle
    pct = debrief.ehle.south_side_pct

    if near and pct is not None and pct >= pass_pct:
        status = "pass"
        critical = False
        ws = None
    elif near and pct is not None and pct >= warn_pct:
        status = "warn"
        critical = False
        ws = None
    else:
        status = "fail"
        critical = (not near) or (pct is None) or (pct < 75.0)
        ws = f"EHLE RWY {mission.rwy} {mission.circuit_dir} south-side circuit ops (>={pass_pct:.0f}% south)"

    if not near:
        measured = "Not near EHLE"
    elif pct is None:
        measured = "No south-side data"
    else:
        measured = f"{pct:.0f}% south"

    return MissionCheckResult(
        id="ehle_south",
        category="waypoints",
        label="EHLE south-side compliance",
        status=status,
        critical=critical,
        measured=measured,
        target=f">={pass_pct:.0f}% south",
        weak_spot=ws,
    )


def _circuit_gates_check(
    mission: MissionBrief,
    gates_hit: list[str],
    completed_laps: int,
    total_gates: int,
) -> MissionCheckResult:
    passed = completed_laps >= 1 and len(gates_hit) == total_gates
    return MissionCheckResult(
        id="circuit_gates",
        category="waypoints",
        label="Ordered circuit gates",
        status="pass" if passed else "fail",
        critical=(len(gates_hit) == 0),
        measured=f"{len(gates_hit)}/{total_gates} gates, {completed_laps} lap(s)",
        target=f"{total_gates}/{total_gates} ordered (>=1 lap)",
        weak_spot=(
            None
            if passed
            else f"Fly full EHLE RWY {mission.rwy} {mission.circuit_dir} circuit gates (DEP->DW->BASE->FINAL)"
        ),
    )


def _grade_hover_box(debrief: MsfsFlightDebrief, mission: MissionBrief) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    segs = debrief.hover_segments
    total_hover = sum(max(0.0, s.duration_s) for s in segs)

    checks: list[MissionCheckResult] = [
        MissionCheckResult(
            id="hover_dur",
            category="hover",
            label="Sustained hover duration",
            status="pass" if total_hover >= 45.0 else "fail",
            critical=(total_hover == 0.0),
            measured=f"{total_hover:.0f} s",
            target=">=45 s",
            weak_spot=None if total_hover >= 45.0 else "Sustained 3 ft spot hover (>=45 s)",
        )
    ]

    if not segs:
        checks.extend(
            [
                MissionCheckResult(
                    id="hover_agl",
                    category="hover",
                    label="Hover skid height",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="2.0-5.0 ft AGL",
                    weak_spot="Hover height control (hold 3 ft skid AGL)",
                ),
                MissionCheckResult(
                    id="hover_drift",
                    category="hover",
                    label="Hover box drift",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="<=2.0 m",
                    weak_spot="Hover box drift discipline (<=2.0 m radius)",
                ),
                MissionCheckResult(
                    id="hover_hdg",
                    category="hover",
                    label="Hover heading hold",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="<=20 deg",
                    weak_spot="Hover pedal heading stability (<=20 deg)",
                ),
            ]
        )
    else:
        agl = _weighted_hover_mean(segs, "mean_skid_agl_ft")
        if 2.0 <= agl <= 5.0:
            agl_status, agl_ws = "pass", None
        elif 1.5 <= agl <= 6.0:
            agl_status, agl_ws = "warn", None
        else:
            agl_status, agl_ws = "fail", "Hover height control (hold 3 ft skid AGL)"
        checks.append(
            MissionCheckResult(
                id="hover_agl",
                category="hover",
                label="Hover skid height",
                status=agl_status,
                critical=False,
                measured=f"{agl:.1f} ft AGL",
                target="2.0-5.0 ft AGL",
                weak_spot=agl_ws,
            )
        )

        drift = _weighted_hover_mean(segs, "mean_drift_radius_m")
        high_wind = debrief.envelope.max_wind_kt >= 14.0
        eff_drift = 2.5 if high_wind else 2.0
        if drift <= eff_drift:
            drift_status, drift_ws = "pass", None
        elif drift <= eff_drift + 0.8:
            drift_status, drift_ws = "warn", None
        else:
            drift_status, drift_ws = "fail", "Hover box drift discipline (<=2.0 m radius)"
        checks.append(
            MissionCheckResult(
                id="hover_drift",
                category="hover",
                label="Hover box drift",
                status=drift_status,
                critical=False,
                measured=f"{drift:.2f} m",
                target=f"<={eff_drift:.1f} m" + (" (wind-adj)" if high_wind else ""),
                weak_spot=drift_ws,
            )
        )

        max_hdg = max(s.heading_span_deg for s in segs)
        if max_hdg <= 20.0:
            hdg_status, hdg_ws = "pass", None
        elif max_hdg <= 30.0:
            hdg_status, hdg_ws = "warn", None
        else:
            hdg_status, hdg_ws = "fail", "Hover pedal heading stability (<=20 deg)"
        checks.append(
            MissionCheckResult(
                id="hover_hdg",
                category="hover",
                label="Hover heading hold",
                status=hdg_status,
                critical=False,
                measured=f"{max_hdg:.0f} deg",
                target="<=20 deg",
                weak_spot=hdg_ws,
            )
        )

    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_precision_setdowns(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    checks = _touchdown_checks(
        debrief,
        min_count=3,
        max_vsi_fpm=150.0,
        max_gs_kt=3.5,
        max_lat_kt=1.5,
        max_bounces=1,
        use_tng_count=False,
    )
    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_takeoff_vy_climb(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    takeoffs = _count_takeoffs(debrief.track_enu_m)

    checks: list[MissionCheckResult] = [
        MissionCheckResult(
            id="to_count",
            category="takeoff",
            label="Takeoff transition",
            status="pass" if takeoffs >= 1 else "fail",
            critical=(takeoffs == 0),
            measured=f"{takeoffs} takeoff(s)",
            target=">=1 takeoff",
            weak_spot=None if takeoffs >= 1 else "Normal vertical pickup and takeoff transition",
        )
    ]

    climb_ias = [pt.ias_kt for pt in debrief.track_enu_m if pt.phase == "climb"]
    if not climb_ias:
        climb_ias = [pt.ias_kt for pt in debrief.track_enu_m if _is_airborne(pt) and pt.ias_kt >= 25.0]
    med_ias = _median(climb_ias)

    if med_ias is None:
        ias_status = "fail"
        ias_measured = "No climb data"
        ias_ws: str | None = "Cabri G2 VY climb speed control (target 50 KIAS)"
    elif 40.0 <= med_ias <= 60.0:
        ias_status = "pass"
        ias_measured = f"{med_ias:.0f} KIAS"
        ias_ws = None
    elif 35.0 <= med_ias <= 68.0:
        ias_status = "warn"
        ias_measured = f"{med_ias:.0f} KIAS"
        ias_ws = None
    else:
        ias_status = "fail"
        ias_measured = f"{med_ias:.0f} KIAS"
        ias_ws = "Cabri G2 VY climb speed control (target 50 KIAS)"

    checks.append(
        MissionCheckResult(
            id="climb_ias",
            category="speed_alt",
            label="VY climb airspeed",
            status=ias_status,
            critical=False,
            measured=ias_measured,
            target="40-60 KIAS",
            weak_spot=ias_ws,
        )
    )
    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=True, max_map_inhg=26.0))
    return (checks, gates_hit, completed_laps)


def _grade_ehle_circuit_3tng(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    checks: list[MissionCheckResult] = [
        _ehle_south_check(debrief, mission, pass_pct=90.0, warn_pct=80.0),
        _circuit_gates_check(mission, gates_hit, completed_laps, len(mission.waypoints)),
    ]

    dw_pts = [
        pt
        for pt in debrief.track_enu_m
        if _is_airborne(pt) and (pt.phase in ("cruise", "descent_approach") or pt.skid_agl_ft >= 250.0)
    ]
    med_agl = _median([pt.skid_agl_ft for pt in dw_pts])
    med_ias = _median([pt.ias_kt for pt in dw_pts])

    if med_agl is None or med_ias is None:
        dw_status = "fail"
        dw_measured = "No cruise/DW data"
        dw_ws: str | None = "EHLE circuit downwind profile (500 ft AMSL / 70 KIAS)"
    else:
        agl_ok = 350.0 <= med_agl <= 700.0
        ias_ok = 55.0 <= med_ias <= 82.0
        agl_warn = 250.0 <= med_agl <= 800.0
        ias_warn = (55.0 * 0.85) <= med_ias <= (82.0 * 1.15)
        dw_measured = f"{med_agl:.0f} ft / {med_ias:.0f} kt"
        if agl_ok and ias_ok:
            dw_status, dw_ws = "pass", None
        elif (agl_ok and ias_warn) or (ias_ok and agl_warn):
            dw_status, dw_ws = "warn", None
        else:
            dw_status, dw_ws = "fail", "EHLE circuit downwind profile (500 ft AMSL / 70 KIAS)"

    checks.append(
        MissionCheckResult(
            id="dw_profile",
            category="speed_alt",
            label="Downwind altitude & speed",
            status=dw_status,
            critical=False,
            measured=dw_measured,
            target="350-700 ft / 55-82 kt",
            weak_spot=dw_ws,
        )
    )
    checks.extend(
        _touchdown_checks(
            debrief,
            min_count=3,
            max_vsi_fpm=180.0,
            max_gs_kt=5.0,
            max_lat_kt=2.0,
            max_bounces=1,
            use_tng_count=True,
            mission_label=f"EHLE RWY {mission.rwy} {mission.circuit_dir} circuit",
        )
    )
    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_steep_approach(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    max_track_agl = max((pt.skid_agl_ft for pt in debrief.track_enu_m), default=0.0)
    max_agl = max(debrief.ehle.max_agl_ft, max_track_agl)
    td_count = len(debrief.touchdowns)
    passed = max_agl >= 250.0 and td_count >= 2

    checks: list[MissionCheckResult] = [
        MissionCheckResult(
            id="steep_approaches",
            category="touchdown",
            label="Steep approaches (>=250 ft)",
            status="pass" if passed else "fail",
            critical=(td_count == 0),
            measured=f"{td_count} TD(s), max {max_agl:.0f} ft AGL",
            target=">=2 TDs from >=250 ft AGL",
            weak_spot=None if passed else "Complete >=2 steep approaches from >=250 ft AGL",
        ),
        _touchdown_smooth_check(
            debrief,
            max_vsi_fpm=160.0,
            max_gs_kt=4.0,
            max_lat_kt=1.8,
            max_bounces=1,
        ),
    ]
    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_crosswind_hover_turns(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    segs = debrief.hover_segments
    total_hover = sum(max(0.0, s.duration_s) for s in segs)

    checks: list[MissionCheckResult] = [
        MissionCheckResult(
            id="hover_dur",
            category="hover",
            label="Sustained hover duration",
            status="pass" if total_hover >= 60.0 else "fail",
            critical=(total_hover == 0.0),
            measured=f"{total_hover:.0f} s",
            target=">=60 s",
            weak_spot=None if total_hover >= 60.0 else "Sustained hover during crosswind pedal turns (>=60 s)",
        )
    ]

    if not segs:
        checks.extend(
            [
                MissionCheckResult(
                    id="pedal_sweep",
                    category="hover",
                    label="Pedal turn heading sweep",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target=">=180 deg",
                    weak_spot="360/180-deg pedal turns in hover with smooth anti-torque",
                ),
                MissionCheckResult(
                    id="hover_drift_agl",
                    category="hover",
                    label="Hover drift & skid AGL",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="<=2.5 m, 2-6 ft AGL",
                    weak_spot="Crosswind pedal-turn hover drift (<=2.5 m) & 2-6 ft AGL",
                ),
            ]
        )
    else:
        max_hdg = max(s.heading_span_deg for s in segs)
        if max_hdg >= 180.0:
            sweep_status, sweep_ws = "pass", None
        elif max_hdg >= 135.0:
            sweep_status, sweep_ws = "warn", None
        else:
            sweep_status, sweep_ws = "fail", "360/180-deg pedal turns in hover with smooth anti-torque"
        checks.append(
            MissionCheckResult(
                id="pedal_sweep",
                category="hover",
                label="Pedal turn heading sweep",
                status=sweep_status,
                critical=False,
                measured=f"{max_hdg:.0f} deg",
                target=">=180 deg",
                weak_spot=sweep_ws,
            )
        )

        drift = _weighted_hover_mean(segs, "mean_drift_radius_m")
        agl = _weighted_hover_mean(segs, "mean_skid_agl_ft")
        high_wind = debrief.envelope.max_wind_kt >= 14.0
        eff_drift = 3.0 if high_wind else 2.5
        if drift <= eff_drift and 2.0 <= agl <= 6.0:
            da_status, da_ws = "pass", None
        elif drift <= eff_drift + 0.8 and 1.5 <= agl <= 7.0:
            da_status, da_ws = "warn", None
        else:
            da_status, da_ws = "fail", "Crosswind pedal-turn hover drift (<=2.5 m) & 2-6 ft AGL"
        checks.append(
            MissionCheckResult(
                id="hover_drift_agl",
                category="hover",
                label="Hover drift & skid AGL",
                status=da_status,
                critical=False,
                measured=f"{drift:.2f} m, {agl:.1f} ft",
                target=f"<={eff_drift:.1f} m, 2-6 ft AGL" + (" (wind-adj)" if high_wind else ""),
                weak_spot=da_ws,
            )
        )

    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_ppl_checkride_sortie(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    circuit_wps = [wp for wp in mission.waypoints if wp.code != "PAD"] or mission.waypoints
    circuit_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, circuit_wps)
    all_gates_hit, _ = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)

    segs = debrief.hover_segments
    if not segs:
        hover_chk = MissionCheckResult(
            id="chk_hover",
            category="hover",
            label="Checkride hover box",
            status="fail",
            critical=True,
            measured="No hover",
            target=">=30 s, drift <=2.0 m",
            weak_spot="Checkride hover box (>=30 s, drift <=2.0 m)",
        )
    else:
        total_hover = sum(max(0.0, s.duration_s) for s in segs)
        drift = _weighted_hover_mean(segs, "mean_drift_radius_m")
        if total_hover >= 30.0 and drift <= 2.0:
            h_status, h_ws = "pass", None
        elif total_hover >= 25.0 and drift <= 2.6:
            h_status, h_ws = "warn", None
        else:
            h_status, h_ws = "fail", "Checkride hover box (>=30 s, drift <=2.0 m)"
        hover_chk = MissionCheckResult(
            id="chk_hover",
            category="hover",
            label="Checkride hover box",
            status=h_status,
            critical=False,
            measured=f"{total_hover:.0f} s, {drift:.2f} m drift",
            target=">=30 s, drift <=2.0 m",
            weak_spot=h_ws,
        )

    checks: list[MissionCheckResult] = [
        hover_chk,
        _ehle_south_check(debrief, mission, pass_pct=95.0, warn_pct=88.0),
        _circuit_gates_check(mission, circuit_hit, completed_laps, len(circuit_wps)),
    ]
    checks.extend(
        _touchdown_checks(
            debrief,
            min_count=2,
            max_vsi_fpm=150.0,
            max_gs_kt=3.5,
            max_lat_kt=1.5,
            max_bounces=1,
            use_tng_count=False,
        )
    )
    checks.extend(_envelope_checks(debrief, nr_min_pct=97.0, require_zero_nr_events=True, max_map_inhg=26.0))
    return (checks, all_gates_hit, completed_laps)


def _grade_gusty_wind_hover(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    segs = debrief.hover_segments
    total_hover = sum(max(0.0, s.duration_s) for s in segs)

    checks: list[MissionCheckResult] = [
        MissionCheckResult(
            id="hover_dur",
            category="hover",
            label="Gusty hover duration",
            status="pass" if total_hover >= 60.0 else "fail",
            critical=(total_hover == 0.0),
            measured=f"{total_hover:.0f} s",
            target=">=60 s",
            weak_spot=None if total_hover >= 60.0 else "Sustained gusty wind hover control (>=60 s)",
        )
    ]

    if not segs:
        checks.extend(
            [
                MissionCheckResult(
                    id="hover_drift_agl",
                    category="hover",
                    label="Gusty hover drift & AGL",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="<=3.0 m, 2-6 ft AGL",
                    weak_spot="Gusty hover drift control (<=3.0 m) & 2-6 ft AGL",
                ),
                MissionCheckResult(
                    id="hover_hdg",
                    category="hover",
                    label="Gusty heading stability",
                    status="fail",
                    critical=False,
                    measured="No hover",
                    target="<=25 deg",
                    weak_spot="Gusty hover pedal heading hold (<=25 deg)",
                ),
            ]
        )
    else:
        drift = _weighted_hover_mean(segs, "mean_drift_radius_m")
        agl = _weighted_hover_mean(segs, "mean_skid_agl_ft")
        high_wind = debrief.envelope.max_wind_kt >= 14.0
        eff_drift = 3.5 if high_wind else 3.0
        if drift <= eff_drift and 2.0 <= agl <= 6.0:
            da_status, da_ws = "pass", None
        elif drift <= eff_drift + 0.8 and 1.5 <= agl <= 7.0:
            da_status, da_ws = "warn", None
        else:
            da_status, da_ws = "fail", "Gusty hover drift control (<=3.0 m) & 2-6 ft AGL"
        checks.append(
            MissionCheckResult(
                id="hover_drift_agl",
                category="hover",
                label="Gusty hover drift & AGL",
                status=da_status,
                critical=False,
                measured=f"{drift:.2f} m, {agl:.1f} ft",
                target=f"<={eff_drift:.1f} m, 2-6 ft AGL" + (" (wind-adj)" if high_wind else ""),
                weak_spot=da_ws,
            )
        )

        max_hdg = max(s.heading_span_deg for s in segs)
        if max_hdg <= 25.0:
            hdg_status, hdg_ws = "pass", None
        elif max_hdg <= 35.0:
            hdg_status, hdg_ws = "warn", None
        else:
            hdg_status, hdg_ws = "fail", "Gusty hover pedal heading hold (<=25 deg)"
        checks.append(
            MissionCheckResult(
                id="hover_hdg",
                category="hover",
                label="Gusty heading stability",
                status=hdg_status,
                critical=False,
                measured=f"{max_hdg:.0f} deg",
                target="<=25 deg",
                weak_spot=hdg_ws,
            )
        )

    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


def _grade_crosswind_landings(
    debrief: MsfsFlightDebrief, mission: MissionBrief
) -> tuple[list[MissionCheckResult], list[str], int]:
    gates_hit, completed_laps = _evaluate_ordered_gates(debrief.track_enu_m, mission.waypoints)
    checks = _touchdown_checks(
        debrief,
        min_count=3,
        max_vsi_fpm=180.0,
        max_gs_kt=4.5,
        max_lat_kt=2.0,
        max_bounces=1,
        use_tng_count=False,
    )
    if checks and checks[0].status == "fail":
        checks[0] = checks[0].model_copy(update={"weak_spot": "Complete 3 controlled crosswind landings"})
    if len(checks) >= 2 and checks[1].status == "fail":
        checks[1] = checks[1].model_copy(
            update={"weak_spot": "Crosswind landing drift control (cyclic into wind, zero side-drift)"}
        )
    checks.extend(_envelope_checks(debrief, nr_min_pct=95.0, require_zero_nr_events=False, max_map_inhg=None))
    return (checks, gates_hit, completed_laps)


_MISSION_GRADERS = {
    "hover_box": _grade_hover_box,
    "precision_setdowns": _grade_precision_setdowns,
    "takeoff_vy_climb": _grade_takeoff_vy_climb,
    "ehle_circuit_3tng": _grade_ehle_circuit_3tng,
    "steep_approach": _grade_steep_approach,
    "gusty_wind_hover": _grade_gusty_wind_hover,
    "crosswind_landings": _grade_crosswind_landings,
    "crosswind_hover_turns": _grade_crosswind_hover_turns,
    "ppl_checkride_sortie": _grade_ppl_checkride_sortie,
}


def _collect_failed_weak_spots(checks: list[MissionCheckResult], limit: int = 3) -> list[str]:
    seen: set[str] = set()
    weak_spots: list[str] = []
    for chk in checks:
        if chk.status != "fail" or not chk.weak_spot:
            continue
        cleaned = " ".join(chk.weak_spot.split())
        if not cleaned:
            continue
        key = cleaned.lower()
        if key in seen:
            continue
        seen.add(key)
        weak_spots.append(cleaned)
        if len(weak_spots) >= limit:
            break
    return weak_spots


def evaluate_mission(debrief: MsfsFlightDebrief, mission: MissionBrief) -> MissionEvaluation:
    """Deterministically grade an MSFS 2024 Cabri G2 flight against a MissionBrief."""
    grader = _MISSION_GRADERS.get(mission.id)
    if grader is None:
        raise ValueError(f"Unsupported mission id: {mission.id}")

    checks, gates_hit, completed_laps = grader(debrief, mission)
    if not checks:
        score = 0
    else:
        raw_score = sum(_STATUS_POINTS[chk.status] for chk in checks) / len(checks)
        score = max(0, min(100, int(round(raw_score))))

    has_critical_fail = any(chk.critical and chk.status == "fail" for chk in checks)
    verdict = "PASS" if (score >= 75 and not has_critical_fail) else "NEEDS WORK"
    failed_weak_spots = _collect_failed_weak_spots(checks, limit=3)

    return MissionEvaluation(
        mission_id=mission.id,
        mission_title=mission.title,
        rwy=mission.rwy,
        circuit_dir=mission.circuit_dir,
        session_id=debrief.session_id,
        evaluated_at_utc=datetime.now(timezone.utc).isoformat(),
        score=score,
        verdict=verdict,
        checks=checks,
        gates_hit=gates_hit,
        completed_laps=completed_laps,
        failed_weak_spots=failed_weak_spots,
    )
