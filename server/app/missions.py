from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Literal

from app.models import MissionBrief, MissionWaypoint, ProgressLog

EHLE_RWY_TRUE_DEG = 49.0

_SIN_RWY = math.sin(math.radians(EHLE_RWY_TRUE_DEG))
_COS_RWY = math.cos(math.radians(EHLE_RWY_TRUE_DEG))

MISSION_IDS: tuple[str, ...] = (
    "hover_box",
    "precision_setdowns",
    "takeoff_vy_climb",
    "ehle_circuit_3tng",
    "steep_approach",
    "crosswind_hover_turns",
    "ppl_checkride_sortie",
)

# (code, label, dep_along_m, south_m, radius_m, target_agl_ft, target_ias_kt)
_CIRCUIT_GATE_SPECS: dict[str, tuple[str, float, float, float, float, float]] = {
    "DEP": ("Departure", 900.0, 200.0, 350.0, 300.0, 50.0),
    "DW": ("Downwind", 0.0, 680.0, 350.0, 500.0, 70.0),
    "BASE": ("Base Turn", -750.0, 520.0, 350.0, 400.0, 60.0),
    "FINAL": ("Final Gate", -700.0, 90.0, 320.0, 250.0, 45.0),
}

_PAD_WAYPOINT = MissionWaypoint(
    code="PAD",
    label="South Helipad",
    east_m=-325.0,
    north_m=-550.0,
    radius_m=250.0,
    target_agl_ft=4.0,
    target_ias_kt=0.0,
)


@dataclass(frozen=True)
class _MissionSpec:
    id: str
    title: str
    short_title: str
    syllabus_days: str
    summary_tpl: str
    criteria_lines: tuple[str, str, str, str]
    waypoint_codes: tuple[str, ...]


_MISSION_SPECS: dict[str, _MissionSpec] = {
    "hover_box": _MissionSpec(
        id="hover_box",
        title="Hover Box & Drift Control",
        short_title="Hover Box",
        syllabus_days="1-5",
        summary_tpl="Hold a steady 3-5 ft IGE hover over EHLE South Pad with minimal box drift.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: IGE hover >=30s, drift <=3.0m",
            "SPD/ALT: 3-6 ft AGL, hdg span <=15 deg",
            "SAFETY: NR 510-550 RPM, 0 bounces",
        ),
        waypoint_codes=("PAD",),
    ),
    "precision_setdowns": _MissionSpec(
        id="precision_setdowns",
        title="Precision Set-Downs",
        short_title="Set-Downs",
        syllabus_days="6-10",
        summary_tpl="Execute 3 controlled vertical set-downs at EHLE South Pad with zero bounce.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=3 smooth set-downs on pad",
            "SPD/ALT: VS <=120 fpm, lat <=2 kt",
            "SAFETY: 0 bounces, NR in green",
        ),
        waypoint_codes=("PAD",),
    ),
    "takeoff_vy_climb": _MissionSpec(
        id="takeoff_vy_climb",
        title="Normal Takeoff & Vy Climb",
        short_title="Vy Climb",
        syllabus_days="11-15",
        summary_tpl="Hover-taxi, transition through ETL, and climb at Vy on RWY {rwy} ({circuit_dir}).",
        criteria_lines=(
            "GATES: PAD -> DEP (+900m, +200m S)",
            "TASK: Clean ETL accel, south side",
            "SPD/ALT: Climb 45-60 kt @ 300 ft",
            "SAFETY: MAP <=27.5 inHg, NR green",
        ),
        waypoint_codes=("PAD", "DEP"),
    ),
    "ehle_circuit_3tng": _MissionSpec(
        id="ehle_circuit_3tng",
        title="EHLE South Circuit (3x T&G)",
        short_title="3x T&G Ckt",
        syllabus_days="16-22",
        summary_tpl="Fly 3 complete EHLE RWY {rwy} ({circuit_dir}) south-side circuits with touch-and-goes.",
        criteria_lines=(
            "GATES: DEP -> DW -> BASE -> FINAL (3x)",
            "TASK: 3 circuit laps & 3 set-downs",
            "SPD/ALT: DW 70 kt/500 ft, FIN 45 kt",
            "SAFETY: South of RWY, NR in green",
        ),
        waypoint_codes=("DEP", "DW", "BASE", "FINAL"),
    ),
    "steep_approach": _MissionSpec(
        id="steep_approach",
        title="Steep Approach & VRS Avoidance",
        short_title="Steep Appr",
        syllabus_days="23-27",
        summary_tpl="Fly a steep approach to EHLE South Pad while staying clear of vortex ring state.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: Steep approach & controlled hover",
            "SPD/ALT: Low ROD below 25 kt IAS",
            "SAFETY: 0 VRS events, smooth TD",
        ),
        waypoint_codes=("PAD",),
    ),
    "crosswind_hover_turns": _MissionSpec(
        id="crosswind_hover_turns",
        title="Crosswind Hover Pedal Turns",
        short_title="Hover Turns",
        syllabus_days="28-32",
        summary_tpl="Maintain pad position during 360 deg yaw pedal turns in wind at EHLE South Pad.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=30s hover with pedal turns",
            "SPD/ALT: Drift <=4.0m, alt +/-2 ft",
            "SAFETY: Wind <=30 kt, NR in green",
        ),
        waypoint_codes=("PAD",),
    ),
    "ppl_checkride_sortie": _MissionSpec(
        id="ppl_checkride_sortie",
        title="PPL(H) Mock Checkride Sortie",
        short_title="Checkride",
        syllabus_days="33-37",
        summary_tpl="Complete EHLE RWY {rwy} ({circuit_dir}) checkride: hover, south circuit, and set-down.",
        criteria_lines=(
            "GATES: PAD -> DEP -> DW -> BASE -> FINAL",
            "TASK: Hover + circuit + set-down",
            "SPD/ALT: DW 70kt/500ft, VS <=150 fpm",
            "SAFETY: 0 VRS, 0 bounces, NR green",
        ),
        waypoint_codes=("PAD", "DEP", "DW", "BASE", "FINAL"),
    ),
}

_WEAK_SPOT_KEYWORD_TABLE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("steep_approach", ("vrs", "steep", "etl", "approach")),
    ("precision_setdowns", ("set-down", "setdown", "touchdown", "landing", "bounce")),
    ("ehle_circuit_3tng", ("circuit", "downwind", "south", "pattern", "touch-and-go", "touch & go")),
    ("crosswind_hover_turns", ("pedal", "crosswind", "heading", "yaw", "turn")),
    ("takeoff_vy_climb", ("nr", "rotor", "map", "power", "takeoff", "climb")),
    ("hover_box", ("hover", "box", "drift")),
    ("ppl_checkride_sortie", ("checkride", "exam", "solo")),
)


def enu_to_rwy_frame(east_m: float, north_m: float) -> tuple[float, float]:
    """Project local ENU meters onto EHLE RWY 05/23 (along_m, south_m)."""
    along_m = east_m * _SIN_RWY + north_m * _COS_RWY
    south_m = east_m * _COS_RWY - north_m * _SIN_RWY
    return (along_m, south_m)


def rwy_frame_to_enu(along_m: float, south_m: float) -> tuple[float, float]:
    """Convert EHLE RWY 05/23 frame (along_m, south_m) back into local ENU (east_m, north_m)."""
    east_m = along_m * _SIN_RWY + south_m * _COS_RWY
    north_m = along_m * _COS_RWY - south_m * _SIN_RWY
    return (east_m, north_m)


def _build_waypoint(code: str, dep_sign: float) -> MissionWaypoint:
    if code == "PAD":
        return _PAD_WAYPOINT.model_copy()
    label, dep_along_m, south_m, radius_m, target_agl_ft, target_ias_kt = _CIRCUIT_GATE_SPECS[code]
    east_m, north_m = rwy_frame_to_enu(dep_sign * dep_along_m, south_m)
    return MissionWaypoint(
        code=code,
        label=label,
        east_m=east_m,
        north_m=north_m,
        radius_m=radius_m,
        target_agl_ft=target_agl_ft,
        target_ias_kt=target_ias_kt,
    )


def build_mission_brief(mission_id: str, rwy: Literal["05", "23"] = "23") -> MissionBrief:
    """Build a runway-oriented MissionBrief for one of the 7 syllabus missions."""
    if rwy not in ("05", "23"):
        raise ValueError(f"Unsupported EHLE runway: {rwy}")
    spec = _MISSION_SPECS[mission_id]
    circuit_dir: Literal["LH", "RH"] = "LH" if rwy == "05" else "RH"
    dep_sign = 1.0 if rwy == "05" else -1.0
    waypoints = [_build_waypoint(code, dep_sign) for code in spec.waypoint_codes]
    return MissionBrief(
        id=spec.id,
        title=spec.title,
        short_title=spec.short_title,
        rwy=rwy,
        circuit_dir=circuit_dir,
        syllabus_days=spec.syllabus_days,
        summary=spec.summary_tpl.format(rwy=rwy, circuit_dir=circuit_dir),
        criteria_lines=list(spec.criteria_lines),
        waypoints=waypoints,
    )


def list_mission_briefs(rwy: Literal["05", "23"] = "23") -> list[MissionBrief]:
    """Return all 7 Cabri G2 EHLE mission briefs ordered by syllabus progression."""
    return [build_mission_brief(mission_id, rwy=rwy) for mission_id in MISSION_IDS]


def recommend_mission_id(progress: ProgressLog) -> str:
    """Recommend the highest-priority mission based on recent weak spots or syllabus day."""
    for spot in reversed(progress.weak_spots_to_drill):
        lowered = spot.lower()
        for mission_id, keywords in _WEAK_SPOT_KEYWORD_TABLE:
            if any(kw in lowered for kw in keywords):
                return mission_id

    day = progress.next_day
    if day <= 5:
        return "hover_box"
    if day <= 10:
        return "precision_setdowns"
    if day <= 15:
        return "takeoff_vy_climb"
    if day <= 22:
        return "ehle_circuit_3tng"
    if day <= 27:
        return "steep_approach"
    if day <= 32:
        return "crosswind_hover_turns"
    return "ppl_checkride_sortie"
