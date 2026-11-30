from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Literal

from app.models import EhleWeather, MissionBrief, MissionWaypoint, ProgressLog, SimWeatherPrescription

EHLE_RWY_TRUE_DEG = 49.0
_RWY_MAG_HDG: dict[str, int] = {"05": 52, "23": 232}

_SIN_RWY = math.sin(math.radians(EHLE_RWY_TRUE_DEG))
_COS_RWY = math.cos(math.radians(EHLE_RWY_TRUE_DEG))

MISSION_IDS: tuple[str, ...] = (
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
class _WeatherProfile:
    # Live EHLE acceptance window
    min_live_wind_kt: int = 0
    max_live_peak_kt: int = 22
    min_live_xwind_kt: float = 0.0
    require_live_gusts: bool = False
    min_live_da_ft: int | None = None
    # Prescribed MSFS custom weather relative to active runway magnetic heading
    custom_wind_offset_deg: int = 0
    custom_wind_speed_kt: int = 6
    custom_wind_gust_kt: int | None = None
    custom_temp_c: int = 15
    custom_qnh_hpa: int = 1013
    custom_hint: str = ""


@dataclass(frozen=True)
class _MissionSpec:
    id: str
    title: str
    short_title: str
    syllabus_days: str
    summary_tpl: str
    criteria_lines: tuple[str, str, str, str]
    waypoint_codes: tuple[str, ...]
    wx_profile: _WeatherProfile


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
        wx_profile=_WeatherProfile(
            max_live_peak_kt=8,
            custom_wind_offset_deg=0,
            custom_wind_speed_kt=5,
            custom_temp_c=15,
            custom_qnh_hpa=1013,
            custom_hint="Light headwind for clean hover muscle memory",
        ),
    ),
    "precision_setdowns": _MissionSpec(
        id="precision_setdowns",
        title="Precision Set-Downs",
        short_title="Set-Downs",
        syllabus_days="6-9",
        summary_tpl="Execute >=3 controlled vertical set-downs at EHLE South Pad (<=1 bounce).",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=3 touchdowns on pad",
            "SPD: |VS|<=150 fpm, GS<=3.5, lat<=1.5kt",
            "SAFETY: <=1 bounce, NR >=95%, 0 VRS",
        ),
        waypoint_codes=("PAD",),
        wx_profile=_WeatherProfile(
            max_live_peak_kt=10,
            custom_wind_offset_deg=0,
            custom_wind_speed_kt=8,
            custom_temp_c=15,
            custom_qnh_hpa=1013,
            custom_hint="Steady light headwind for vertical set-downs",
        ),
    ),
    "takeoff_vy_climb": _MissionSpec(
        id="takeoff_vy_climb",
        title="Normal Takeoff & Vy Climb",
        short_title="Vy Climb",
        syllabus_days="10-14",
        summary_tpl="Take off, transition through ETL, and climb at VY (50 kt) on RWY {rwy} ({circuit_dir}).",
        criteria_lines=(
            "GATES: PAD -> DEP (+900m, +200m S)",
            "TASK: >=1 takeoff transition",
            "SPD/ALT: Climb 40-60 kt (VY 50)",
            "SAFETY: MAP<=26.0, NR>=95%(0 evt), 0 VRS",
        ),
        waypoint_codes=("PAD", "DEP"),
        wx_profile=_WeatherProfile(
            max_live_peak_kt=15,
            min_live_da_ft=1000,
            custom_wind_offset_deg=0,
            custom_wind_speed_kt=8,
            custom_temp_c=26,
            custom_qnh_hpa=1004,
            custom_hint="Warm/low-QNH day to train MAP <=26 inHg margin",
        ),
    ),
    "ehle_circuit_3tng": _MissionSpec(
        id="ehle_circuit_3tng",
        title="EHLE South Circuit (3x T&G)",
        short_title="3x T&G Ckt",
        syllabus_days="15-20",
        summary_tpl="Fly EHLE RWY {rwy} ({circuit_dir}) south-side circuits with >=3 touch-and-goes.",
        criteria_lines=(
            "GATES: DEP -> DW -> BASE -> FINAL",
            "TASK: >=3 T&Gs (|VS|<=180, lat<=2.0 kt)",
            "SPD/ALT: DW 350-700 ft / 55-82 kt",
            "SAFETY: >=90% South, NR >=95%, 0 VRS",
        ),
        waypoint_codes=("DEP", "DW", "BASE", "FINAL"),
        wx_profile=_WeatherProfile(
            max_live_peak_kt=20,
            custom_wind_offset_deg=20,
            custom_wind_speed_kt=10,
            custom_temp_c=15,
            custom_qnh_hpa=1013,
            custom_hint="Moderate wind within Cabri circuit limits",
        ),
    ),
    "steep_approach": _MissionSpec(
        id="steep_approach",
        title="Steep Approach & VRS Avoidance",
        short_title="Steep Appr",
        syllabus_days="21-24",
        summary_tpl="Fly >=2 steep approaches from >=250 ft AGL to EHLE South Pad (0 VRS).",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=2 approaches from >=250 ft AGL",
            "SPD: |VS|<=160 fpm, GS<=4.0, lat<=1.8kt",
            "SAFETY: <=1 bnc, NR >=95%, 0 VRS (crit)",
        ),
        waypoint_codes=("PAD",),
        wx_profile=_WeatherProfile(
            max_live_peak_kt=8,
            custom_wind_offset_deg=0,
            custom_wind_speed_kt=4,
            custom_temp_c=18,
            custom_qnh_hpa=1013,
            custom_hint="Calm air reduces ETL margin -> drill VRS discipline",
        ),
    ),
    "gusty_wind_hover": _MissionSpec(
        id="gusty_wind_hover",
        title="Gusty Wind Hover Control",
        short_title="Gusty Hover",
        syllabus_days="25-27",
        summary_tpl="Hold EHLE South Pad hover >=60 s in gusty wind (drift <=3.0 m, 2-6 ft AGL).",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=60 s hover, drift <=3.0 m",
            "SPD/ALT: 2-6 ft AGL, hdg span <=25 deg",
            "SAFETY: NR >=95%, 0 VRS, wnd in limit",
        ),
        waypoint_codes=("PAD",),
        wx_profile=_WeatherProfile(
            min_live_wind_kt=12,
            max_live_peak_kt=23,
            require_live_gusts=True,
            custom_wind_offset_deg=30,
            custom_wind_speed_kt=14,
            custom_wind_gust_kt=22,
            custom_temp_c=12,
            custom_qnh_hpa=1008,
            custom_hint="Gusty 14G22 kt trains collective & pedal anticipation",
        ),
    ),
    "crosswind_landings": _MissionSpec(
        id="crosswind_landings",
        title="Crosswind Landings (3x)",
        short_title="XW Landings",
        syllabus_days="28-30",
        summary_tpl="Fly >=3 controlled crosswind set-downs on RWY {rwy} / South Pad without side-drift.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=3 crosswind touchdowns",
            "SPD: |VS|<=180 fpm, GS<=4.5, lat<=2.0kt",
            "SAFETY: <=1 bnc, NR >=95%, 0 VRS",
        ),
        waypoint_codes=("PAD",),
        wx_profile=_WeatherProfile(
            min_live_wind_kt=8,
            max_live_peak_kt=22,
            min_live_xwind_kt=8.0,
            custom_wind_offset_deg=90,
            custom_wind_speed_kt=12,
            custom_wind_gust_kt=17,
            custom_temp_c=15,
            custom_qnh_hpa=1013,
            custom_hint="90-deg R crosswind: right cyclic + left pedal",
        ),
    ),
    "crosswind_hover_turns": _MissionSpec(
        id="crosswind_hover_turns",
        title="Crosswind Hover Pedal Turns",
        short_title="Hover Turns",
        syllabus_days="31-33",
        summary_tpl="Hold EHLE South Pad hover >=60 s with >=180 deg pedal turns and <=2.5 m drift.",
        criteria_lines=(
            "GATES: South Apron PAD (<=250m)",
            "TASK: >=60 s hover, >=180 deg pedal turn",
            "SPD/ALT: Drift <=2.5 m, 2-6 ft AGL",
            "SAFETY: NR >=95% green, 0 VRS",
        ),
        waypoint_codes=("PAD",),
        wx_profile=_WeatherProfile(
            min_live_wind_kt=8,
            max_live_peak_kt=20,
            min_live_xwind_kt=7.0,
            custom_wind_offset_deg=90,
            custom_wind_speed_kt=12,
            custom_wind_gust_kt=16,
            custom_temp_c=15,
            custom_qnh_hpa=1013,
            custom_hint="90-deg crosswind for tail-in-wind pedal authority",
        ),
    ),
    "ppl_checkride_sortie": _MissionSpec(
        id="ppl_checkride_sortie",
        title="PPL(H) Mock Checkride Sortie",
        short_title="Checkride",
        syllabus_days="34-37",
        summary_tpl="Complete EHLE RWY {rwy} ({circuit_dir}) checkride: >=30s hover, 4/4 circuit, >=2 TDs.",
        criteria_lines=(
            "GATES: PAD -> DEP -> DW -> BASE -> FINAL",
            "TASK: >=30s hover(<=2.0m) + 4/4 circuit",
            "TD: >=2 (|VS|<=150, lat<=1.5kt, <=1 bnc)",
            "SAFE: >=95%S, NR>=97%(0), MAP<=26, 0 VRS",
        ),
        waypoint_codes=("PAD", "DEP", "DW", "BASE", "FINAL"),
        wx_profile=_WeatherProfile(
            max_live_peak_kt=22,
            custom_wind_offset_deg=30,
            custom_wind_speed_kt=12,
            custom_wind_gust_kt=16,
            custom_temp_c=18,
            custom_qnh_hpa=1013,
            custom_hint="Realistic checkride breeze within Cabri POH limits",
        ),
    ),
}

_WEAK_SPOT_KEYWORD_TABLE: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("steep_approach", ("vrs", "steep", "etl", "approach")),
    ("gusty_wind_hover", ("gust", "gusty", "turbulence", "wind limit")),
    ("crosswind_landings", ("crosswind landing", "crosswind touchdown", "crosswind set-down")),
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


def _round_heading_10(deg: int) -> int:
    rounded = int(round(deg / 10.0) * 10) % 360
    return 360 if rounded == 0 else rounded


def _build_weather_advisories(
    *,
    temp_c: int,
    dewpoint_c: int | None,
    density_altitude_ft: int | None,
    wind_speed_kt: int,
    wind_gust_kt: int | None,
    crosswind_kt: float,
    crosswind_from: str,
) -> list[str]:
    advisories: list[str] = []
    peak = max(wind_speed_kt, wind_gust_kt or 0)
    if peak >= 25:
        advisories.append(f"POH CAUTION: {peak}kt >= 25kt hover wind")
    elif wind_gust_kt is not None and (wind_gust_kt - wind_speed_kt) >= 5:
        advisories.append(f"GUSTS {wind_speed_kt}G{wind_gust_kt}kt: smooth collective")
    if crosswind_kt >= 8.0 and crosswind_from in ("L", "R"):
        hint = "right cyclic + left pedal" if crosswind_from == "R" else "left cyclic + right pedal"
        advisories.append(f"XW {crosswind_kt:.0f}kt {crosswind_from}: {hint}")
    if dewpoint_c is not None and 0 <= temp_c <= 22 and (temp_c - dewpoint_c) <= 4:
        advisories.append(f"CARB ICE RISK ({temp_c}/{dewpoint_c}C)")
    if density_altitude_ft is not None and density_altitude_ft >= 1500:
        advisories.append(f"HIGH DA +{density_altitude_ft}ft: watch MAP")
    return advisories[:3]


def compute_sim_weather(
    mission_id: str,
    rwy: Literal["05", "23"] = "23",
    wx: EhleWeather | None = None,
) -> SimWeatherPrescription:
    """Decide whether to fly Live EHLE weather or set a tailored MSFS 2024 custom weather preset."""
    spec = _MISSION_SPECS[mission_id]
    prof = spec.wx_profile
    rwy_hdg = _RWY_MAG_HDG[rwy]
    custom_dir = _round_heading_10((rwy_hdg + prof.custom_wind_offset_deg) % 360)

    if wx is not None:
        peak_live = max(wx.wind_speed_kt, wx.wind_gust_kt or 0)
        has_gusts = wx.wind_gust_kt is not None and (wx.wind_gust_kt - wx.wind_speed_kt) >= 4
        fits_live = (
            wx.wind_speed_kt >= prof.min_live_wind_kt
            and peak_live <= prof.max_live_peak_kt
            and wx.crosswind_kt >= prof.min_live_xwind_kt
            and (not prof.require_live_gusts or has_gusts or peak_live >= 15)
            and (prof.min_live_da_ft is None or wx.density_altitude_ft >= prof.min_live_da_ft)
        )
        if fits_live:
            advisories = _build_weather_advisories(
                temp_c=wx.temp_c,
                dewpoint_c=wx.dewpoint_c,
                density_altitude_ft=wx.density_altitude_ft,
                wind_speed_kt=wx.wind_speed_kt,
                wind_gust_kt=wx.wind_gust_kt,
                crosswind_kt=wx.crosswind_kt,
                crosswind_from=wx.crosswind_from,
            )
            return SimWeatherPrescription(
                mode="live",
                label="USE LIVE EHLE WX",
                wind_dir_deg=wx.wind_dir_deg,
                wind_speed_kt=wx.wind_speed_kt,
                wind_gust_kt=wx.wind_gust_kt,
                temp_c=wx.temp_c,
                qnh_hpa=wx.qnh_hpa,
                reason="Live EHLE METAR matches this drill's wind & performance envelope.",
                advisories=advisories,
            )

        if peak_live > prof.max_live_peak_kt:
            reason = f"Live EHLE ({peak_live}kt) exceeds drill limit ({prof.max_live_peak_kt}kt) - {prof.custom_hint}."
        elif prof.min_live_da_ft is not None and wx.density_altitude_ft < prof.min_live_da_ft:
            reason = f"Live DA ({wx.density_altitude_ft}ft) too cool - {prof.custom_hint}."
        elif prof.min_live_xwind_kt > 0 and wx.crosswind_kt < prof.min_live_xwind_kt:
            reason = f"Live XW ({wx.crosswind_kt:.0f}kt) too light - {prof.custom_hint}."
        elif prof.require_live_gusts and not has_gusts:
            reason = f"Live EHLE steady ({wx.wind_speed_kt}kt) - {prof.custom_hint}."
        else:
            reason = f"Live EHLE ({wx.wind_speed_kt}kt) outside target window - {prof.custom_hint}."
    else:
        reason = prof.custom_hint or "Recommended MSFS custom weather preset for this drill."

    custom_xwind = abs(prof.custom_wind_speed_kt * math.sin(math.radians(prof.custom_wind_offset_deg)))
    custom_side = "CALM" if custom_xwind < 0.5 else ("R" if prof.custom_wind_offset_deg > 0 else "L")
    est_pa = -13 + (1013 - prof.custom_qnh_hpa) * 30
    est_da = int(round(est_pa + 120.0 * (prof.custom_temp_c - (15.0 - 0.00198 * est_pa))))
    advisories = _build_weather_advisories(
        temp_c=prof.custom_temp_c,
        dewpoint_c=None,
        density_altitude_ft=est_da,
        wind_speed_kt=prof.custom_wind_speed_kt,
        wind_gust_kt=prof.custom_wind_gust_kt,
        crosswind_kt=custom_xwind,
        crosswind_from=custom_side,
    )
    return SimWeatherPrescription(
        mode="custom",
        label="SET MSFS CUSTOM WX",
        wind_dir_deg=custom_dir,
        wind_speed_kt=prof.custom_wind_speed_kt,
        wind_gust_kt=prof.custom_wind_gust_kt,
        temp_c=prof.custom_temp_c,
        qnh_hpa=prof.custom_qnh_hpa,
        reason=reason,
        advisories=advisories,
    )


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


def build_mission_brief(
    mission_id: str,
    rwy: Literal["05", "23"] = "23",
    wx: EhleWeather | None = None,
) -> MissionBrief:
    """Build a runway- and weather-aware MissionBrief for one of the 9 syllabus missions."""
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
        sim_weather=compute_sim_weather(mission_id, rwy=rwy, wx=wx),
    )


def list_mission_briefs(
    rwy: Literal["05", "23"] = "23",
    wx: EhleWeather | None = None,
) -> list[MissionBrief]:
    """Return all 9 Cabri G2 EHLE mission briefs ordered by syllabus progression."""
    return [build_mission_brief(mission_id, rwy=rwy, wx=wx) for mission_id in MISSION_IDS]


def recommend_mission_id(progress: ProgressLog, wx: EhleWeather | None = None) -> str:
    """Recommend the highest-priority mission based on weak spots, live EHLE weather, or syllabus day."""
    for spot in reversed(progress.weak_spots_to_drill):
        lowered = spot.lower()
        for mission_id, patterns in _WEAK_SPOT_PATTERNS:
            if any(pat.search(lowered) for pat in patterns):
                return mission_id

    if wx is not None and progress.next_day >= 10:
        peak_wind = max(wx.wind_speed_kt, wx.wind_gust_kt or 0)
        if wx.wind_gust_kt is not None and 14 <= peak_wind <= 22:
            return "gusty_wind_hover"
        if wx.crosswind_kt >= 9.0 and peak_wind <= 22:
            return "crosswind_landings"

    day = progress.next_day
    if day <= 5:
        return "hover_box"
    if day <= 9:
        return "precision_setdowns"
    if day <= 14:
        return "takeoff_vy_climb"
    if day <= 20:
        return "ehle_circuit_3tng"
    if day <= 24:
        return "steep_approach"
    if day <= 27:
        return "gusty_wind_hover"
    if day <= 30:
        return "crosswind_landings"
    if day <= 33:
        return "crosswind_hover_turns"
    return "ppl_checkride_sortie"
