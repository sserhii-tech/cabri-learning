from __future__ import annotations

from dataclasses import dataclass

from app.models import EhleWeather


@dataclass(frozen=True)
class EhleFrequency:
    id: str         # "atis" | "del" | "twr" | "info" | "guard"
    short: str      # "ATIS" | "DEL" | "TWR" | "INFO" | "GRD"
    mhz: str        # "120.730" | "123.680" | "135.180" | "124.300" | "121.500"
    station: str    # Full ATC station name
    rx_only: bool = False


EHLE_FREQUENCIES: tuple[EhleFrequency, ...] = (
    EhleFrequency("atis", "ATIS", "120.730", "Lelystad ATIS", rx_only=True),
    EhleFrequency("del", "DEL", "123.680", "Lelystad Delivery", rx_only=False),
    EhleFrequency("twr", "TWR", "135.180", "Lelystad Tower", rx_only=False),
    EhleFrequency("info", "INFO", "124.300", "Amsterdam Information", rx_only=False),
    EhleFrequency("guard", "GRD", "121.500", "Emergency Guard", rx_only=False),
)

EHLE_FREQ_IDS: tuple[str, ...] = tuple(f.id for f in EHLE_FREQUENCIES)


def get_ehle_frequency(freq_id: str | None) -> EhleFrequency | None:
    if not freq_id:
        return None
    key = freq_id.strip().lower()
    for f in EHLE_FREQUENCIES:
        if f.id == key or f.short.lower() == key or f.mhz == key:
            return f
    return None


def freq_index_for_id(freq_id: str | None, fallback: int = 2) -> int:
    if not freq_id:
        return fallback
    key = freq_id.strip().lower()
    for idx, f in enumerate(EHLE_FREQUENCIES):
        if f.id == key or f.short.lower() == key:
            return idx
    return fallback


@dataclass(frozen=True)
class RtDrillStage:
    id: str
    stage_num: int          # 0 = Basics reference, 1..10 = progressive drills
    level_badge: str        # BASICS | BEGINNER | CIRCUIT | INTERM | NON-STD | URGENCY | MAYDAY
    title: str
    frequency_label: str    # e.g. "DEL 123.680 MHz"
    situation: str
    task: str
    checklist: tuple[str, ...]
    example_call: str
    atc_role: str           # Role Gemini plays when grading PTT
    default_freq_id: str = "twr"
    expected_turns: int = 2


RT_DRILL_IDS: tuple[str, ...] = (
    "rt_basics",
    "radio_check_startup",
    "hover_taxi_departure",
    "downwind_report",
    "final_landing_readback",
    "leaving_circuit_info",
    "inbound_join_atis",
    "go_around_final",
    "say_again_traffic",
    "pan_pan_urgency",
    "mayday_engine_failure",
)


def _wind_phrase(wx: EhleWeather) -> str:
    if wx.wind_dir_deg is None or wx.wind_speed_kt == 0:
        return "wind calm"
    gust = f" gusting {wx.wind_gust_kt}" if wx.wind_gust_kt else ""
    return f"wind {wx.wind_dir_deg:03d} degrees {wx.wind_speed_kt} knots{gust}"


def list_rt_drills(wx: EhleWeather) -> list[RtDrillStage]:
    """Build the 11-stage progressive EHLE Cabri G2 (PH-HCC) RT training syllabus using live weather."""
    rwy = wx.active_rwy if wx.active_rwy in ("05", "23") else "23"
    rwy_spoken = "zero five" if rwy == "05" else "two three"
    circ_dir = "left-hand" if rwy == "05" else "right-hand"
    circ_short = "LH" if rwy == "05" else "RH"
    qnh = wx.qnh_hpa
    atis_l = wx.atis_letter
    atis_p = wx.atis_phonetic
    wind_txt = _wind_phrase(wx)

    return [
        RtDrillStage(
            id="rt_basics",
            stage_num=0,
            level_badge="BASICS",
            title="0. RT BASICS: WHO • WHERE • WHAT",
            frequency_label=f"ATIS {atis_l} ({atis_p}) | RWY {rwy} {circ_short} | QNH {qnh}",
            situation=(
                "Every aviation radio call follows one simple order so ATC can copy you cleanly on the first try. "
                "Your aircraft is Guimbal Cabri G2 PH-HCC (Papa Hotel Hotel Charlie Charlie) at Lelystad (EHLE)."
            ),
            task=(
                "Learn the 4-part structure below, listen to the Example (S3), then hold PTT to try a simple "
                "radio check with Lelystad Delivery."
            ),
            checklist=(
                "1. WHO you call: 'Lelystad Delivery' or 'Lelystad Tower'",
                "2. WHO you are: 'Papa Hotel Hotel Charlie Charlie' (full callsign first!)",
                "3. WHERE you are: 'South Apron' / 'Downwind RWY " + rwy + "' / '5 NM south, 1000 ft'",
                "4. WHAT you want: 'Request startup' / 'Request hover taxi' / 'For full stop'",
                "READ BACK: Always repeat clearances, QNH, RWY, squawk & hold-short!",
            ),
            example_call=(
                "Lelystad Delivery, Papa Hotel Hotel Charlie Charlie, South Apron, "
                "request radio check on one two three decimal six eight zero."
            ),
            atc_role="Lelystad Delivery (123.680 MHz) responding to a beginner student's first radio check",
            default_freq_id="del",
            expected_turns=1,
        ),
        RtDrillStage(
            id="radio_check_startup",
            stage_num=1,
            level_badge="BEGINNER",
            title="1. STARTUP & ATIS CHECK",
            frequency_label=f"DEL 123.680 | ATIS {atis_l} ({atis_p}) | RWY {rwy} {circ_short} | QNH {qnh}",
            situation=(
                f"You are strapped into Cabri G2 PH-HCC on the South Apron. You just listened to EHLE ATIS "
                f"(Information {atis_p} [{atis_l}], active RWY {rwy}, {wind_txt}, QNH {qnh})."
            ),
            task=f"Call Lelystad Delivery with Information {atis_p} & QNH {qnh} to request startup for local VFR training.",
            checklist=(
                "WHO you call: Lelystad Delivery",
                "WHO you are: PH-HCC, Cabri G2 (helicopter)",
                "WHERE: South Apron / heli apron",
                f"ATIS + QNH: Information {atis_p} ({atis_l}), QNH {qnh}",
                "WHAT: Request startup for local VFR training",
            ),
            example_call=(
                f"Lelystad Delivery, Papa Hotel Hotel Charlie Charlie, Cabri G2 at the South Apron, "
                f"with Information {atis_p}, QNH {qnh}, request startup for local VFR training."
            ),
            atc_role=(
                f"Lelystad Delivery (123.680 MHz) verifying Information {atis_p} and approving startup "
                f"with QNH {qnh} and active RWY {rwy}"
            ),
            default_freq_id="del",
        ),
        RtDrillStage(
            id="hover_taxi_departure",
            stage_num=2,
            level_badge="BEGINNER",
            title="2. HOVER TAXI & DEPARTURE",
            frequency_label=f"TWR 135.180 MHz | RWY {rwy} {circ_short} | QNH {qnh}",
            situation=(
                f"Run-up complete, rotor governed at 530 RPM on the South Apron. You want to hover-taxi "
                f"to the south helicopter pad and depart into the {circ_dir} south-side circuit for RWY {rwy}."
            ),
            task="Call Lelystad Tower, state your position, and request hover-taxi / departure into the circuit.",
            checklist=(
                "WHO: Lelystad Tower + PH-HCC (full callsign on first contact)",
                "WHERE: South Apron, ready for hover taxi",
                f"WHAT: Request departure into {circ_dir} south circuit RWY {rwy}",
                "TIP: Keep calls crisp; be ready to read back hold-short or takeoff clearance!",
            ),
            example_call=(
                f"Lelystad Tower, Papa Hotel Hotel Charlie Charlie, South Apron, "
                f"ready for hover taxi and departure for {circ_dir} circuit runway {rwy_spoken}."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) issuing hover-taxi and takeoff clearance for RWY {rwy} {circ_dir}",
        ),
        RtDrillStage(
            id="downwind_report",
            stage_num=3,
            level_badge="CIRCUIT",
            title="3. SOUTH CIRCUIT DOWNWIND",
            frequency_label=f"TWR 135.180 MHz | RWY {rwy} {circ_short} | 500 ft",
            situation=(
                f"You are flying the EHLE south-side helicopter circuit at 500 ft AMSL and 70 KIAS, "
                f"abeam the runway midpoint on {circ_dir} downwind for RWY {rwy}."
            ),
            task="Transmit a concise downwind position report and state your landing intention (touch-and-go or full stop).",
            checklist=(
                "WHO: Lelystad Tower, PH-HCC (or abbreviated HCC once Tower abbreviates)",
                f"WHERE: {circ_dir.title()} downwind RWY {rwy}, 500 feet",
                "WHAT: State intention ('for touch-and-go' or 'for full stop')",
                "TIP: Remember EHLE helicopters stay SOUTH of RWY 05/23!",
            ),
            example_call=(
                f"Lelystad Tower, Papa Hotel Hotel Charlie Charlie, {circ_dir} downwind runway {rwy_spoken}, "
                f"for touch and go."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) acknowledging downwind RWY {rwy} and giving sequence/report final",
        ),
        RtDrillStage(
            id="final_landing_readback",
            stage_num=4,
            level_badge="CIRCUIT",
            title="4. FINAL & CLEARANCE READBACK",
            frequency_label=f"TWR 135.180 MHz | RWY {rwy} {circ_short} | {wind_txt}",
            situation=(
                f"You turned base and are now lined up on final for RWY {rwy} / South Helipad at 250 ft, 45 KIAS. "
                f"Expect Tower to give wind ({wind_txt}) and landing clearance."
            ),
            task="Report final with your intention, and include a clean readback example if practicing clearance readback.",
            checklist=(
                f"Position: 'Final RWY {rwy}' (or 'Final South Helipad')",
                "Intention: 'Full stop' or 'Touch and go'",
                "Mandatory readback items: 'Cleared to land' / 'Cleared touch-and-go' + RWY + callsign",
                "TIP: Never shorten or omit the runway number in a landing readback!",
            ),
            example_call=(
                f"Lelystad Tower, Hotel Charlie Charlie, final runway {rwy_spoken}, full stop."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) clearing PH-HCC to land RWY {rwy} with {wind_txt}",
        ),
        RtDrillStage(
            id="leaving_circuit_info",
            stage_num=5,
            level_badge="INTERM",
            title="5. AMSTERDAM INFO INITIAL CALL",
            frequency_label=f"INFO 124.300 MHz | SQK 7000 | QNH {qnh}",
            situation=(
                f"You left the EHLE ATZ to the south-east at 1,200 ft AMSL to practice hover maneuvers "
                f"and steep approaches over the polder. You just switched to Amsterdam Information (124.300)."
            ),
            task="Make a complete VFR Flight Information Service (FIS) initial call on 124.300.",
            checklist=(
                "WHO: Amsterdam Information, PH-HCC",
                "TYPE & ROUTE: Cabri G2, VFR local from Lelystad to Lelystad",
                "POSITION & ALT: 5 miles south-east of Lelystad, 1,200 feet, QNH " + str(qnh),
                "WHAT: Request Flight Information Service / traffic information",
            ),
            example_call=(
                f"Amsterdam Information, Papa Hotel Hotel Charlie Charlie, Cabri G2, VFR local from Lelystad, "
                f"five miles south-east of Lelystad, one thousand two hundred feet, QNH {qnh}, "
                f"request flight information service."
            ),
            atc_role=f"Amsterdam Information (124.300 MHz) providing VFR FIS, QNH {qnh}, and a discreet squawk",
            default_freq_id="info",
        ),
        RtDrillStage(
            id="inbound_join_atis",
            stage_num=6,
            level_badge="INTERM",
            title="6. INBOUND JOIN & ATIS",
            frequency_label=f"TWR 135.180 | ATIS {atis_l} ({atis_p}) | RWY {rwy} {circ_short} | QNH {qnh}",
            situation=(
                f"Returning to EHLE from the south training area, 5 NM south at 1,000 ft AMSL. "
                f"You copied live ATIS (Information {atis_p} [{atis_l}], RWY {rwy}, QNH {qnh})."
            ),
            task=f"Call Lelystad Tower inbound with Information {atis_p} and request join for the south circuit.",
            checklist=(
                "WHO: Lelystad Tower + full callsign PH-HCC + type (Cabri G2)",
                "WHERE: 5 miles south, 1,000 feet",
                f"ATIS + QNH: Information {atis_p} ({atis_l}), QNH {qnh}",
                "WHAT: Inbound for full stop, request join south helicopter circuit",
            ),
            example_call=(
                f"Lelystad Tower, Papa Hotel Hotel Charlie Charlie, Cabri G2, five miles south, "
                f"one thousand feet, Information {atis_p}, QNH {qnh}, inbound for full stop."
            ),
            atc_role=(
                f"Lelystad Tower (135.180 MHz) verifying Information {atis_p} and clearing PH-HCC "
                f"to join {circ_dir} downwind RWY {rwy} at 500 ft"
            ),
        ),
        RtDrillStage(
            id="go_around_final",
            stage_num=7,
            level_badge="NON-STD",
            title="7. GO-AROUND ON SHORT FINAL",
            frequency_label=f"TWR 135.180 MHz | RWY {rwy} {circ_short} | 150 ft",
            situation=(
                f"You are on short final for RWY {rwy} at 150 ft AGL when a strong gust pushes you off "
                f"profile and a service vehicle is near the pad. You apply power and climb at 50 KIAS."
            ),
            task="Aviate first! Then immediately notify Tower you are going around and request to rejoin the circuit.",
            checklist=(
                "PRIORITY: Fly the helicopter first (smooth up-collective + right pedal + 50 KIAS)!",
                "SHORT CALL: 'Lelystad Tower, PH-HCC, going around!'",
                "REASON (brief, optional): 'Unstable approach' or 'Vehicle near pad'",
                f"INTENTION: Rejoining {circ_dir} south circuit RWY {rwy}",
            ),
            example_call=(
                f"Lelystad Tower, Papa Hotel Hotel Charlie Charlie, going around, "
                f"request rejoin {circ_dir} circuit runway {rwy_spoken}."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) acknowledging the go-around calmly and instructing to climb 500 ft south side",
        ),
        RtDrillStage(
            id="say_again_traffic",
            stage_num=8,
            level_badge="NON-STD",
            title="8. UNCLEAR ATC & TRAFFIC CALL",
            frequency_label=f"TWR 135.180 MHz | RWY {rwy} {circ_short}",
            situation=(
                f"Tower spoke rapidly through static: you missed the QNH and hold instruction, AND Tower "
                f"called fixed-wing traffic 1 mile north of RWY {rwy} at 1,000 ft. You do NOT see it yet."
            ),
            task="Ask Tower cleanly to repeat the missed QNH/instruction and report negative contact on traffic.",
            checklist=(
                "Never guess a clearance! Use: 'Say again QNH and instructions'",
                "Traffic not seen: 'Negative contact, looking out' (never say 'not in sight' ambiguously)",
                "If busy flying: 'Standby' is always valid!",
                "Include your callsign at the end or start.",
            ),
            example_call=(
                "Lelystad Tower, Hotel Charlie Charlie, say again QNH and joining instructions, "
                "negative contact on the traffic, looking out."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) repeating QNH {qnh} slowly and updating traffic position",
        ),
        RtDrillStage(
            id="pan_pan_urgency",
            stage_num=9,
            level_badge="URGENCY",
            title="9. PAN-PAN: ENGINE ROUGH / OIL TEMP",
            frequency_label=f"TWR 135.180 MHz | 5 NM SOUTH | 800 ft",
            situation=(
                f"5 NM south of EHLE at 800 ft heading north. Engine oil temp is rising toward redline "
                f"and the engine runs slightly rough despite carb heat HOT. You can still maintain flight "
                f"but need priority return to Lelystad."
            ),
            task="Transmit a calm, structured PAN-PAN urgency call requesting priority landing at EHLE.",
            checklist=(
                "URGENCY PREFIX: 'PAN-PAN, PAN-PAN, PAN-PAN'",
                "WHO: Lelystad Tower + PH-HCC (Cabri G2)",
                "NATURE: High oil temp / rough running engine",
                "INTENTIONS: Request priority direct return & full-stop landing",
                "POSITION & POB: 5 NM south, 800 ft, heading north, 1 person on board",
            ),
            example_call=(
                f"Pan-Pan, Pan-Pan, Pan-Pan. Lelystad Tower, Papa Hotel Hotel Charlie Charlie, Cabri G2, "
                f"high oil temperature and rough engine, five miles south at eight hundred feet heading north, "
                f"request priority straight-in runway {rwy_spoken}, one person on board."
            ),
            atc_role=f"Lelystad Tower (135.180 MHz) acknowledging PAN-PAN, clearing direct RWY {rwy} priority landing, and asking fuel/endurance",
        ),
        RtDrillStage(
            id="mayday_engine_failure",
            stage_num=10,
            level_badge="MAYDAY",
            title="10. MAYDAY: ENGINE FAILURE",
            frequency_label="TWR 135.180 MHz (or 121.500) | 1,200 ft",
            situation=(
                "At 1,200 ft, 4 NM south of EHLE, your engine suddenly fails! You immediately lower collective, "
                "apply LEFT pedal, set 60 KIAS autorotation, confirm NR 530 RPM, and pick an open green field."
            ),
            task="Fly the autorotation FIRST, then transmit a crisp MAYDAY distress call with location and POB.",
            checklist=(
                "DISTRESS PREFIX: 'MAYDAY, MAYDAY, MAYDAY'",
                "WHO: Lelystad Tower + PH-HCC (Cabri G2)",
                "NATURE: Engine failure, in autorotation",
                "INTENTIONS: Forced landing in field 4 NM south of Lelystad",
                "POSITION & POB: Passing 1,000 ft, 1 person on board",
            ),
            example_call=(
                "Mayday, Mayday, Mayday. Lelystad Tower, Papa Hotel Hotel Charlie Charlie, Cabri G2, "
                "engine failure, autorotating to a field four miles south of Lelystad, passing one thousand feet, "
                "one person on board."
            ),
            atc_role="Lelystad Tower (135.180 MHz) acknowledging MAYDAY concisely ('Roger Mayday') without distracting the pilot during autorotation",
            expected_turns=1,
        ),
    ]


def get_rt_drill(drill_id: str | None, wx: EhleWeather) -> RtDrillStage:
    """Resolve an RT drill by ID (or fall back to stage 0 basics)."""
    drills = list_rt_drills(wx)
    if not drill_id:
        return drills[0]
    key = drill_id.strip().lower()
    for d in drills:
        if d.id == key:
            return d
    return drills[0]
