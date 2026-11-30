from __future__ import annotations

import math
import re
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
        summary_tpl="Hold a steady 2-5 ft IGE hover >=45 s over EHLE South Pad with <=2.0 m drift.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=45 s hover, drift <=2.0 m",
            "SPD/ALT: 2-5 ft AGL, hdg span <=20 deg",
            "SAFETY: NR >=95% green, 0 VRS",
        ),
        waypoint_codes=("PAD",),
    ),
    "precision_setdowns": _MissionSpec(
        id="precision_setdowns",
        title="Precision Set-Downs",
        short_title="Set-Downs",
        syllabus_days="6-10",
        summary_tpl="Execute >=3 controlled vertical set-downs at EHLE South Pad (<=1 bounce).",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=3 touchdowns on pad",
            "SPD: |VS|<=150 fpm, GS<=3.5, lat<=1.5kt",
            "SAFETY: <=1 bounce, NR >=95%, 0 VRS",
        ),
        waypoint_codes=("PAD",),
    ),
    "takeoff_vy_climb": _MissionSpec(
        id="takeoff_vy_climb",
        title="Normal Takeoff & Vy Climb",
        short_title="Vy Climb",
        syllabus_days="11-15",
        summary_tpl="Take off, transition through ETL, and climb at VY (50 kt) on RWY {rwy} ({circuit_dir}).",
        criteria_lines=(
            "GATES: PAD -> DEP (+900m, +200m S)",
            "TASK: >=1 takeoff transition",
            "SPD/ALT: Climb 40-60 kt (VY 50)",
            "SAFETY: MAP<=26.0, NR>=95%(0 evt), 0 VRS",
        ),
        waypoint_codes=("PAD", "DEP"),
    ),
    "ehle_circuit_3tng": _MissionSpec(
        id="ehle_circuit_3tng",
        title="EHLE South Circuit (3x T&G)",
        short_title="3x T&G Ckt",
        syllabus_days="16-22",
        summary_tpl="Fly EHLE RWY {rwy} ({circuit_dir}) south-side circuits with >=3 touch-and-goes.",
        criteria_lines=(
            "GATES: DEP -> DW -> BASE -> FINAL",
            "TASK: >=3 T&Gs (|VS|<=180, lat<=2.0 kt)",
            "SPD/ALT: DW 350-700 ft / 55-82 kt",
            "SAFETY: >=90% South, NR >=95%, 0 VRS",
        ),
        waypoint_codes=("DEP", "DW", "BASE", "FINAL"),
    ),
    "steep_approach": _MissionSpec(
        id="steep_approach",
        title="Steep Approach & VRS Avoidance",
        short_title="Steep Appr",
        syllabus_days="23-27",
        summary_tpl="Fly >=2 steep approaches from >=250 ft AGL to EHLE South Pad (0 VRS).",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=2 approaches from >=250 ft AGL",
            "SPD: |VS|<=160 fpm, GS<=4.0, lat<=1.8kt",
            "SAFETY: <=1 bnc, NR >=95%, 0 VRS (crit)",
        ),
        waypoint_codes=("PAD",),
    ),
    "crosswind_hover_turns": _MissionSpec(
        id="crosswind_hover_turns",
        title="Crosswind Hover Pedal Turns",
        short_title="Hover Turns",
        syllabus_days="28-32",
        summary_tpl="Hold EHLE South Pad hover >=60 s with >=180 deg pedal turns and <=2.5 m drift.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=60 s hover, >=180 deg pedal turn",
            "SPD/ALT: Drift <=2.5 m, 2-6 ft AGL",
            "SAFETY: NR >=95% green, 0 VRS",
        ),
        waypoint_codes=("PAD",),
    ),
    "ppl_checkride_sortie": _MissionSpec(
        id="ppl_checkride_sortie",
        title="PPL(H) Mock Checkride Sortie",
        short_title="Checkride",
        syllabus_days="33-37",
        summary_tpl="Complete EHLE RWY {rwy} ({circuit_dir}) checkride: >=30s hover, 4/4 circuit, >=2 TDs.",
        criteria_lines=(
            "GATES: PAD -> DEP -> DW -> BASE -> FINAL",
            "TASK: >=30s hover(<=2.0m) + 4/4 circuit",
            "TD: >=2 (|VS|<=150, lat<=1.5kt, <=1 bnc)",
            "SAFE: >=95%S, NR>=97%(0), MAP<=26, 0 VRS",
        ),
        waypoint_codes=("PAD", "DEP", "DW", "BASE", "FINAL"),
    ),
}

_WEAK_SPOT_KEYWORD_TABLE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("steep_approach", ("vrs", "steep", "etl", "approach")),
    ("precision_setdowns", ("set-down", "setdown", "touchdown", "landing", "bounce")),
    ("ehle_circuit_3tng", ("circuit", "downwind", "south", "pattern", "touch-and-go", "touch & go")),
    ("crosswind_hover_turns", ("pedal", "crosswind", "heading", "yaw", "turn")),
    ("takeoff_vy_climb", ("nr", "rotor", "map", "manifold", "power", "takeoff", "climb")),
    ("hover_box", ("hover", "box", "drift")),
    ("ppl_checkride_sortie", ("checkride", "exam", "solo")),
)

_WEAK_SPOT_PATTERNS: tuple[tuple[str, tuple[re.Pattern[str], ...]], ...] = tuple(
    (
        mission_id,
        tuple(re.compile(rf"\b{re.escape(kw)}(?:s|es|ing)?\b") for kw in keywords),
    )
    for mission_id, keywords in _WEAK_SPOT_KEYWORD_TABLE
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
        for mission_id, patterns in _WEAK_SPOT_PATTERNS:
            if any(pat.search(lowered) for pat in patterns):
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
