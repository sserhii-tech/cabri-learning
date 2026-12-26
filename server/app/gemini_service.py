import base64
import io
import logging
import math
import re
import struct
import wave
import httpx
from app.models import EhleWeather, LessonData, MissionEvaluation, MsfsFlightDebrief, ProgressLog, QuizData, QuizQuestion
from app.poh_focus import (
    STUDY_FOCUS_DEFAULT,
    build_lesson_focus_directive,
    build_priority_focus_system_block,
    build_quiz_focus_directive,
    is_focus_enabled,
    select_focus_track,
)
from app.rt_drills import EhleFrequency, RtDrillStage
from app.srs_store import QuizSrsPlan, concepts_match, stem_similarity

logger = logging.getLogger("cabri_bridge.gemini")

MAX_QUIZ_EXPLANATION_CHARS = 480
MAX_STEM_SIMILARITY = 0.65

_COT_LEAK_RE = re.compile(
    r"(?i)(?:"
    r"\bwait\s+a\s+second\b"
    r"|\bwait\s*[:—–\-]"
    r"|\bwait,\s*no\b"
    r"|\blet'?s\s+(?:re-?)?(?:check|verify|double[- ]?check|think|re-?read|recalculate)\b"
    r"|\bwhy\s+did\s+i\b"
    r"|\bactually,\s*(?:no|wait)\b"
    r"|\bhold\s+on\s*[:—–\-!]"
    r"|\bscratch\s+that\b"
    r"|\bi\s+almost\s+wrote\b"
    r"|\bmy\s+mistake\b"
    r")"
)


def validate_quiz_quality(
    quiz: QuizData,
    *,
    check_duplicates: bool = False,
    recent_stems: list[str] | tuple[str, ...] | None = None,
) -> QuizData:
    """Reject quizzes with CoT leakage, rambling explanations, intra-quiz repeats, or near-verbatim recent stems."""
    seen_concepts: list[str] = []
    seen_stems: list[str] = []
    for q in quiz.questions:
        if len(q.explanation) > MAX_QUIZ_EXPLANATION_CHARS:
            raise ValueError(
                f"Quiz question {q.id} explanation too long ({len(q.explanation)} > {MAX_QUIZ_EXPLANATION_CHARS} chars)"
            )
        fields = [q.stem, q.explanation, *q.options.values()]
        for text in fields:
            m = _COT_LEAK_RE.search(text)
            if m:
                raise ValueError(f"Quiz question {q.id} contains leaked reasoning/self-correction ({m.group(0)!r})")
        if check_duplicates:
            for prev_concept in seen_concepts:
                if concepts_match(q.concept, prev_concept):
                    raise ValueError(
                        f"Quiz question {q.id} duplicates concept {q.concept!r} within the same quiz"
                    )
            for prev_stem in seen_stems:
                if stem_similarity(q.stem, prev_stem) >= MAX_STEM_SIMILARITY:
                    raise ValueError(
                        f"Quiz question {q.id} repeats wording of another question in the same quiz"
                    )
            seen_concepts.append(q.concept)
            seen_stems.append(q.stem)
        if recent_stems:
            for old_stem in recent_stems:
                sim = stem_similarity(q.stem, old_stem)
                if sim >= MAX_STEM_SIMILARITY:
                    raise ValueError(
                        f"Quiz question {q.id} stem too similar ({sim:.2f}) to a recently asked question"
                    )
    return quiz


def extract_quiz_json(
    text: str,
    *,
    check_duplicates: bool = False,
    recent_stems: list[str] | tuple[str, ...] | None = None,
) -> QuizData:
    match = re.search(r"<quiz_json>(.*?)</quiz_json>", text, flags=re.DOTALL)
    raw = match.group(1) if match else text.strip()
    raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw.strip(), flags=re.DOTALL)
    return validate_quiz_quality(
        QuizData.model_validate_json(raw),
        check_duplicates=check_duplicates,
        recent_stems=recent_stems,
    )


def paginate_markdown(markdown: str, max_chars: int = 760) -> list[str]:
    blocks = [b.strip() for b in re.split(r"\n{2,}", markdown.strip()) if b.strip()]
    if not blocks:
        return ["No content."]
    pages: list[str] = []
    current = ""
    for block in blocks:
        candidate = f"{current}\n\n{block}".strip() if current else block
        if len(candidate) <= max_chars or not current:
            current = candidate
        else:
            pages.append(current)
            current = block
    if current:
        pages.append(current)
    return pages


def resample_pcm16_mono(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    if src_rate == dst_rate or len(pcm) < 4:
        return pcm
    count = len(pcm) // 2
    samples = struct.unpack(f"<{count}h", pcm[: count * 2])
    out_count = max(1, int(round(count * dst_rate / src_rate)))
    ratio = (count - 1) / max(1, out_count - 1)
    out = []
    for i in range(out_count):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, count - 1)]
        val = int(round(s0 + (s1 - s0) * frac))
        out.append(max(-32768, min(32767, val)))
    return struct.pack(f"<{len(out)}h", *out)


def decode_tts_audio_to_pcm16_16k(raw_bytes: bytes, mime_type: str = "") -> bytes:
    """Decode Gemini TTS output (either RIFF/WAVE container or raw L16 PCM) to 16 kHz mono PCM16."""
    if not raw_bytes:
        return b""
    is_wav = (len(raw_bytes) >= 12 and raw_bytes[:4] == b"RIFF" and raw_bytes[8:12] == b"WAVE") or (
        "wav" in (mime_type or "").lower()
    )
    if is_wav:
        with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
            n_channels = wf.getnchannels()
            sampwidth = wf.getsampwidth()
            src_rate = wf.getframerate()
            frames = wf.readframes(wf.getnframes())
        if sampwidth != 2 or not frames:
            return b""
        if n_channels == 2:
            total_pairs = len(frames) // 4
            stereo = struct.unpack(f"<{total_pairs * 2}h", frames[: total_pairs * 4])
            mono = [(stereo[2 * i] + stereo[2 * i + 1]) // 2 for i in range(total_pairs)]
            pcm_mono = struct.pack(f"<{len(mono)}h", *mono)
        else:
            pcm_mono = frames
        return resample_pcm16_mono(pcm_mono, src_rate=src_rate, dst_rate=16000)

    rate_m = re.search(r"rate=(\d+)", mime_type or "")
    src_rate = int(rate_m.group(1)) if rate_m else 24000
    return resample_pcm16_mono(raw_bytes, src_rate=src_rate, dst_rate=16000)


def generate_tone_pcm16(freq_hz: float = 660.0, duration_s: float = 0.25, sample_rate: int = 16000) -> bytes:
    n = int(sample_rate * duration_s)
    amp = 8000
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def _mock_quiz(day: int, count: int) -> QuizData:
    bank = [
        QuizQuestion(
            id=1,
            stem="Lowering collective on the Cabri G2 requires which anti-torque input?",
            options={"A": "Right pedal", "B": "Left pedal", "C": "No pedal change", "D": "Forward cyclic only"},
            correct="B",
            explanation="Cabri G2 has a clockwise main rotor: collective DOWN = LEFT pedal; collective UP = RIGHT pedal.",
            concept="Pedal direction on power reduction",
        ),
        QuizQuestion(
            id=2,
            stem="What is the Cabri G2 Power-Off VNE vs. Best Glide airspeed?",
            options={"A": "130 / 70 KIAS", "B": "110 / 80 KIAS", "C": "100 / 50 KIAS", "D": "120 / 60 KIAS"},
            correct="B",
            explanation="Power-Off VNE is 110 KIAS and Best Glide / Best Range is 80 KIAS.",
            concept="Power-Off VNE (110 KIAS) vs. Best Glide (80 KIAS)",
        ),
        QuizQuestion(
            id=3,
            stem="At Lelystad (EHLE), which circuit direction is flown when Runway 23 is active?",
            options={"A": "Left-Hand (north)", "B": "Right-Hand (south)", "C": "Left-Hand (south)", "D": "Straight-in only"},
            correct="B",
            explanation="EHLE keeps helicopter circuits on the south side: RWY 23 = Right-Hand, RWY 05 = Left-Hand.",
            concept="EHLE circuit directions (RWY 23 RH / RWY 05 LH)",
        ),
        QuizQuestion(
            id=4,
            stem="What is the Cabri G2 nominal power-on rotor RPM (NR) green arc?",
            options={"A": "470 - 510 RPM", "B": "515 - 540 RPM", "C": "550 - 590 RPM", "D": "380 - 420 RPM"},
            correct="B",
            explanation="Power-on NR green arc is 515 to 540 RPM (governed ~530 RPM).",
            concept="Cabri G2 NR green arc (515-540 RPM)",
        ),
    ]
    questions = []
    for i in range(count):
        base = bank[i % len(bank)]
        questions.append(base.model_copy(update={"id": i + 1}))
    return QuizData(topic=f"Day {day}: Cabri G2 & EHLE Drill ({count}Q)", questions=questions)


def _format_flight_telemetry(flight: MsfsFlightDebrief) -> str:
    """Format an MSFS 2024 Cabri G2 flight debrief for inclusion in Gemini prompts."""
    env = flight.envelope
    ehle = flight.ehle
    loc = f"EHLE RWY {ehle.inferred_rwy}" if ehle.near_ehle else (flight.airport_icao or "Sim Area")
    lines = [
        f"- Session: {flight.session_id} ({flight.started_at_utc}) | Aircraft: {flight.aircraft_title} | Loc: {loc}",
        f"- Score: {flight.overall_score}/100 | Duration: {flight.duration_s:.0f}s (Airborne: {flight.airborne_s:.0f}s)",
        f"- Rotor NR: {env.nr_min_rpm:.1f}-{env.nr_max_rpm:.1f} RPM ({env.nr_in_green_pct:.0f}% green 515-540 RPM, low={env.nr_low_events}, high={env.nr_high_events})",
        f"- Power/Env: Peak MAP {env.max_map_inhg:.1f} inHg, Torque {env.max_torque_ft_lb:.0f} ft-lb, VRS {env.vrs_risk_events} ({env.vrs_risk_seconds:.1f}s), Max Wind {env.max_wind_kt:.0f} kt, Bounces {env.skid_bounce_count}",
    ]
    if ehle.near_ehle and ehle.south_side_pct is not None:
        lines.append(f"- EHLE South-Side Ops: {ehle.south_side_pct:.0f}% south of RWY {ehle.inferred_rwy} | Max AGL {ehle.max_agl_ft:.0f} ft")
    if flight.hover_segments:
        avg_hover = sum(h.score for h in flight.hover_segments) / len(flight.hover_segments)
        avg_drift = sum(h.mean_drift_radius_m for h in flight.hover_segments) / len(flight.hover_segments)
        lines.append(f"- Hover Segments ({len(flight.hover_segments)}): avg score {avg_hover:.0f}/100, mean drift {avg_drift:.1f} m")
    if flight.touchdowns:
        td_txt = "; ".join(
            f"{td.grade} ({td.vertical_speed_fpm:.0f} fpm, GS {td.groundspeed_kt:.1f} kt, lat {td.lateral_speed_kt:.1f} kt)"
            for td in flight.touchdowns[:4]
        )
        lines.append(f"- Touchdowns: {td_txt}")
    if flight.detected_weak_spots:
        lines.append(f"- Detected Weak Spots: {'; '.join(flight.detected_weak_spots)}")
    if flight.coach_prompt_context:
        lines.append(f"- Summary Context: {flight.coach_prompt_context}")
    return "\n".join(lines)


def _format_ehle_weather(wx: EhleWeather) -> str:
    """Format live EHLE METAR summary for Gemini CFI & RT prompts."""
    wdir = f"{wx.wind_dir_deg:03d}" if wx.wind_dir_deg is not None else "VRB"
    gust = f"G{wx.wind_gust_kt}" if wx.wind_gust_kt is not None else ""
    flags: list[str] = []
    if wx.hover_wind_warning:
        flags.append("HOVER WIND >=25KT CAUTION")
    if 0 <= wx.temp_c <= 22 and (wx.temp_c - wx.dewpoint_c) <= 4:
        flags.append("CARB ICE RISK")
    if wx.density_altitude_ft >= 1500:
        flags.append("HIGH DENSITY ALTITUDE")
    flag_txt = f" | Flags: {', '.join(flags)}" if flags else ""
    return (
        f"- Active Runway: RWY {wx.active_rwy} ({wx.circuit_dir} south-side circuit) | Observed: {wx.observed_utc}\n"
        f"- Wind: {wdir}/{wx.wind_speed_kt}{gust} kt (HW {wx.headwind_kt:+.1f} kt, XW {wx.crosswind_kt:.1f} kt {wx.crosswind_from})\n"
        f"- Temp/Dew: {wx.temp_c}/{wx.dewpoint_c} C | QNH: {wx.qnh_hpa} hPa | DA: {wx.density_altitude_ft} ft\n"
        f"- Vis/Clouds: {wx.visibility_str} / {wx.clouds_str}{flag_txt}"
    )


def _format_mission_evaluation(evaluation: MissionEvaluation) -> str:
    """Format an instructor mission evaluation concisely for inclusion in Gemini prompts."""
    gates = ", ".join(evaluation.gates_hit) if evaluation.gates_hit else "none"
    lines = [
        f"- Mission: {evaluation.mission_title} ({evaluation.mission_id}) | RWY {evaluation.rwy} {evaluation.circuit_dir} | Session: {evaluation.session_id}",
        f"- Verdict: {evaluation.verdict} ({evaluation.score}/100) | Gates hit: {gates} | Completed laps: {evaluation.completed_laps}",
    ]
    for chk in evaluation.checks:
        crit = " [CRITICAL]" if chk.critical and chk.status != "pass" else ""
        lines.append(f"- [{chk.status.upper()}] {chk.label}: {chk.measured} (target {chk.target}){crit}")
    if evaluation.failed_weak_spots:
        lines.append(f"- Mission Weak Spots: {'; '.join(evaluation.failed_weak_spots)}")
    return "\n".join(lines)


def _mock_flight_coach_reply(
    flight: MsfsFlightDebrief,
    mission_eval: MissionEvaluation | None = None,
) -> str:
    """Build a realistic e-ink coach debrief grounded in synced MSFS telemetry."""
    env = flight.envelope
    loc = f"EHLE RWY {flight.ehle.inferred_rwy}" if flight.ehle.near_ehle else (flight.airport_icao or "Sim")
    if mission_eval is not None:
        header = f"## CFI Mission Debrief: {mission_eval.mission_title} ({mission_eval.verdict} {mission_eval.score}/100)"
        cfi_bullets = [
            f"- RWY {mission_eval.rwy} {mission_eval.circuit_dir} | Gates: {', '.join(mission_eval.gates_hit) or 'none'} | Laps: {mission_eval.completed_laps}.",
        ]
        issues = [c for c in mission_eval.checks if c.status in ("fail", "warn")]
        if issues:
            for chk in issues[:3]:
                cfi_bullets.append(f"- [{chk.status.upper()}] {chk.label}: {chk.measured} (target {chk.target}).")
        else:
            passed = [c for c in mission_eval.checks if c.status == "pass"]
            highlights = "; ".join(f"{c.label} ({c.measured})" for c in passed[:2])
            cfi_bullets.append(
                f"- Strengths: all {len(mission_eval.checks)} checks passed"
                + (f" — {highlights}." if highlights else ".")
            )
        cfi_bullets.append(
            f"- Telemetry ({flight.session_id} @ {loc}): score {flight.overall_score}/100, "
            f"NR {env.nr_min_rpm:.0f}-{env.nr_max_rpm:.0f} RPM ({env.nr_in_green_pct:.0f}% green), "
            f"peak MAP {env.max_map_inhg:.1f} inHg, VRS {env.vrs_risk_events}, bounces {env.skid_bounce_count}."
        )
        return f"{header}\n" + "\n".join(cfi_bullets)
    bullets = [
        f"- Flight {flight.session_id} ({flight.aircraft_title} @ {loc}) scored {flight.overall_score}/100 over {flight.airborne_s:.0f}s airborne.",
        f"- NR {env.nr_min_rpm:.0f}-{env.nr_max_rpm:.0f} RPM ({env.nr_in_green_pct:.0f}% green), peak MAP {env.max_map_inhg:.1f} inHg, bounces {env.skid_bounce_count}, VRS events {env.vrs_risk_events}.",
    ]
    if flight.touchdowns:
        td = flight.touchdowns[-1]
        bullets.append(
            f"- Last touchdown: {td.grade} ({td.vertical_speed_fpm:.0f} fpm, GS {td.groundspeed_kt:.1f} kt, lat {td.lateral_speed_kt:.1f} kt)."
        )
    elif flight.hover_segments:
        hv = flight.hover_segments[0]
        bullets.append(
            f"- Hover ({hv.kind}): score {hv.score}/100, mean AGL {hv.mean_skid_agl_ft:.1f} ft, mean drift {hv.mean_drift_radius_m:.1f} m."
        )
    if flight.detected_weak_spots:
        bullets.append(
            f"- Priority drill: {flight.detected_weak_spots[0]}. Pre-set right-skid-low cyclic and match up-collective with smooth right pedal."
        )
    else:
        bullets.append("- Clean envelope! Next sortie: hold 3 ft hover box <=1.5 m drift and smooth zero-drift set-downs.")
    return "## MSFS Coach Debrief\n" + "\n".join(bullets)


class GeminiCoachService:
    def __init__(
        self,
        api_key: str,
        model: str,
        tts_model: str,
        allow_mock: bool = True,
        client: httpx.AsyncClient | None = None,
        fast_model: str | None = None,
        study_focus_mode: str = STUDY_FOCUS_DEFAULT,
    ):
        self.api_key = api_key
        self.model = model
        self.fast_model = (fast_model or "").strip() or model
        self.tts_model = tts_model
        self.allow_mock = allow_mock
        self._client = client
        self.study_focus_mode = study_focus_mode

    @staticmethod
    def _build_rt_system_prompt(weather: EhleWeather | None = None) -> str:
        """Lean, low-latency system prompt for interactive EHLE RT drills."""
        base = (
            "You are an EASA/Dutch ATC controller and encouraging helicopter flight instructor at "
            "Lelystad Airport (EHLE) training a PPL(H) student flying Guimbal Cabri G2 PH-HCC "
            "(Papa Hotel Hotel Charlie Charlie). EHLE keeps helicopter circuits on the south side "
            "(RWY 05 Left-Hand, RWY 23 Right-Hand, 500 ft AMSL). "
            "STRICT CALLSIGN & PHONETIC RULES: The aircraft callsign is ALWAYS PH-HCC "
            "(spoken 'Papa Hotel Hotel Charlie Charlie', exact letters P-H-H-C-C). "
            "NEVER omit, shorten, or alter the callsign, ATIS letter, runway, or QNH. "
            "ALWAYS use the ICAO phonetic alphabet for callsigns, ATIS letters, taxiways, and reporting points "
            "(e.g., 'Papa Hotel Hotel Charlie Charlie', 'Information Alpha', 'Echo', 'Sierra') whenever necessary, "
            "and check that the student never omits or alters them. "
            "Keep your entire reply crisp and under 90 words total so it reads fast on an e-ink "
            "kneeboard and synthesizes quickly to speech."
        )
        if weather is not None:
            base += (
                f"\n\nLive EHLE METAR (Current ATIS: Information {weather.atis_phonetic} [{weather.atis_letter}]):\n"
                f"{_format_ehle_weather(weather)}\n"
                f"Verify that the student reports Information {weather.atis_phonetic} whenever ATIS is expected; "
                "if they report the wrong letter or omit it, correct them in-character and in Coaching Tips."
            )
        return base

    def _build_system_prompt(
        self,
        instructions: str,
        progress: ProgressLog,
        latest_flight: MsfsFlightDebrief | None = None,
        mission_eval: MissionEvaluation | None = None,
        weather: EhleWeather | None = None,
    ) -> str:
        prompt = (
            f"{instructions}\n\n"
            f"## Current Progress JSON\n```json\n{progress.model_dump_json(indent=2)}\n```\n"
            f"Keep formatting concise and clean for an 800x480 e-ink aviation kneeboard."
        )
        focus_block = build_priority_focus_system_block(self.study_focus_mode)
        if focus_block:
            prompt += f"\n\n{focus_block}"
        if weather is not None:
            prompt += f"\n\n## Live EHLE METAR\n{_format_ehle_weather(weather)}"
        if latest_flight is not None:
            prompt += f"\n\n## Latest MSFS 2024 Flight Telemetry\n{_format_flight_telemetry(latest_flight)}"
        if mission_eval is not None:
            prompt += f"\n\n## Instructor Mission Grade\n{_format_mission_evaluation(mission_eval)}"
        return prompt

    async def _call_gemini(
        self,
        parts: list[dict],
        system_text: str,
        model_override: str | None = None,
        extra_gen_config: dict | None = None,
        timeout: float = 45.0,
    ) -> dict:
        model = model_override or self.model
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"
        headers = {"x-goog-api-key": self.api_key} if self.api_key else {}
        payload: dict = {
            "contents": [{"role": "user", "parts": parts}],
        }
        if system_text:
            payload["systemInstruction"] = {"parts": [{"text": system_text}]}
        if extra_gen_config:
            payload["generationConfig"] = extra_gen_config

        if self._client is not None:
            resp = await self._client.post(url, json=payload, headers=headers, timeout=timeout)
        else:
            async with httpx.AsyncClient(timeout=timeout) as client:
                resp = await client.post(url, json=payload, headers=headers)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _extract_parts(data: dict) -> list[dict]:
        candidates = data.get("candidates") or [{}]
        first = candidates[0] or {}
        return (first.get("content") or {}).get("parts") or []

    @classmethod
    def _extract_text(cls, data: dict) -> str:
        parts = cls._extract_parts(data)
        return "\n".join(p.get("text", "") for p in parts if p.get("text") and not p.get("thought")).strip()

    async def generate_lesson(
        self,
        progress: ProgressLog,
        instructions: str,
        latest_flight: MsfsFlightDebrief | None = None,
        mission_eval: MissionEvaluation | None = None,
        weather: EhleWeather | None = None,
    ) -> LessonData:
        if not self.api_key and self.allow_mock:
            focus_banner = ""
            if is_focus_enabled(self.study_focus_mode):
                track = select_focus_track(progress.next_day)
                focus_banner = (
                    f"## Priority Focus: {track.title}\n"
                    f"- {track.poh_topics}\n"
                    f"- {track.aero_topics}\n\n"
                )
            md = (
                f"# Day {progress.next_day}: Approaches & Crosswind Precision\n\n"
                f"{focus_banner}"
                "## 1. Ground Study (30-45 min)\n"
                "- Review Cabri POH Sec. 1 & 7 alongside FAA Ch. 9 steep (~15 deg) vs shallow (~6 deg) approaches.\n"
                "- Weak-spot refresher: collective controls glide angle; cyclic controls closure rate.\n"
                "- Power reduction = LEFT pedal; losing ETL on final (<16 kt) = aft cyclic + up-collective + RIGHT pedal.\n\n"
                "## 2. Key Numbers & Verbal Flow\n"
                "- NR Green Arc: 515-540 RPM | VY: 50 KIAS | Best Glide: 80 KIAS | Power-Off VNE: 110 KIAS.\n"
                "- Out-loud flow: Spot fixed -> Decel through 20 kt -> Anticipate ETL sink -> Right pedal + collective -> Hover 3 ft.\n\n"
                "## 3. MSFS Exercise at EHLE\n"
                "- Setup: EHLE RWY 23 (RH south-side circuit), 70 KIAS @ 500 ft AMSL, wind 320/10 kt.\n"
                "- Radio (Tower 135.180): 'Lelystad Tower, PH-HCC, right downwind Runway 23, full stop.'\n"
                "- Drill: 3x steep approaches to helipad + 90-deg right-crosswind hover (left pedal + right cyclic)."
            )
            return LessonData(day=progress.next_day, title=f"Day {progress.next_day} Prep", markdown=md, pages=paginate_markdown(md))

        lesson_directive = build_lesson_focus_directive(progress.next_day, self.study_focus_mode)
        lesson_prompt = f"new day\n\n{lesson_directive}" if lesson_directive else "new day"
        data = await self._call_gemini(
            [{"text": lesson_prompt}],
            self._build_system_prompt(
                instructions, progress, latest_flight=latest_flight, mission_eval=mission_eval, weather=weather
            ),
        )
        md = self._extract_text(data)
        first_line = md.splitlines()[0].lstrip("# ").strip() if md else f"Day {progress.next_day}"
        return LessonData(day=progress.next_day, title=first_line[:48], markdown=md, pages=paginate_markdown(md))

    async def generate_quiz(
        self,
        progress: ProgressLog,
        instructions: str,
        count: int = 10,
        latest_flight: MsfsFlightDebrief | None = None,
        mission_eval: MissionEvaluation | None = None,
        weather: EhleWeather | None = None,
        avoid_concepts: list[str] | None = None,
        srs_plan: QuizSrsPlan | None = None,
    ) -> QuizData:
        if not self.api_key and self.allow_mock:
            return _mock_quiz(progress.next_day, count)

        # When SRS plan is active, filter weak_spots_to_drill in system JSON to ONLY the <=2 due targets
        # for this quiz so Gemini never fixates on cooling-down or graduated weak spots.
        prompt_progress = progress
        if srs_plan is not None:
            prompt_progress = progress.model_copy(
                update={"weak_spots_to_drill": [t.label for t in srs_plan.due_targets]}
            )

        sys_prompt = self._build_system_prompt(
            instructions, prompt_progress, latest_flight=latest_flight, mission_eval=mission_eval, weather=weather
        )

        # Build merged DO-NOT-REPEAT list (queued slots + cooling/graduated/recent SRS concepts)
        merged_avoid: list[str] = []
        for item in [*(avoid_concepts or []), *(srs_plan.suppressed_concepts if srs_plan else ())]:
            norm = item.strip()
            if norm and not any(concepts_match(norm, existing) for existing in merged_avoid):
                merged_avoid.append(norm)

        diversity_note = ""
        if merged_avoid:
            sample = "; ".join(merged_avoid[:32])
            diversity_note = (
                f" DO NOT ask about these already-queued, recently-tested, or cooling-down concepts: {sample}."
            )

        srs_note = ""
        if srs_plan is not None:
            if srs_plan.due_targets:
                target_lines: list[str] = []
                for idx, tgt in enumerate(srs_plan.due_targets, start=1):
                    stage_lbl = (
                        "active weak spot"
                        if tgt.status == "active_weak"
                        else ("1st-pass recheck" if tgt.status == "cooling_down" else "1-2 week SRS check-in")
                    )
                    if tgt.previous_stems:
                        prior = tgt.previous_stems[-1][:180]
                        target_lines.append(
                            f"({idx}) {tgt.label} [{stage_lbl}] — PRIOR STEM (DO NOT reuse this wording or option "
                            f"layout; test from a DIFFERENT angle/scenario): '{prior}'"
                        )
                    else:
                        target_lines.append(f"({idx}) {tgt.label} [{stage_lbl}]")
                srs_note = (
                    f" SPACED-REPETITION BUDGET: Include ONLY these {len(srs_plan.due_targets)} review topic(s) "
                    f"in this quiz (do NOT add extra weak-spot repeats): " + " | ".join(target_lines) + "."
                )
            else:
                srs_note = f" SPACED-REPETITION BUDGET: No weak spots are due right now — make all {count} questions fresh topics."

        focus_note = build_quiz_focus_directive(progress.next_day, count, self.study_focus_mode)
        quality_rules = (
            " QUESTION VARIETY & ANTI-SHORTCUT RULES: Mix 4 question styles across the quiz: "
            "(1) cockpit scenario/decision, (2) cause->effect ('what happens if...'), "
            "(3) spot-the-error/inverse ('which statement is FALSE/NOT...'), and "
            "(4) single-target spec recall with plausible adjacent real Cabri G2 numbers. "
            "Prefer testing ONE clear concept per question. Whenever a question asks TWO facts (X and Y), "
            "the 4 options MUST form a 2x2 paired-distractor matrix (Right X + Right Y, Right X + Wrong Y, "
            "Wrong X + Right Y, Wrong X + Wrong Y/swapped) so spotting X alone NEVER gives away the answer! "
            "Never test the same concept twice in one quiz. "
            "Verify all Cabri G2 clockwise-rotor physics silently BEFORE writing <quiz_json>. "
            "Every explanation MUST be 1-3 concise, confident sentences (<=260 chars) that directly justify "
            "the correct option; NEVER include self-corrections, 'Wait...', or 'Let's check...' inside JSON."
        )
        prompt = f"quiz me: {count} questions.{focus_note}{srs_note}{quality_rules}{diversity_note}"
        gen_cfg: dict | None = None
        if self.model.lower().startswith(("gemini-3", "gemini-4")):
            gen_cfg = {"thinkingConfig": {"thinkingLevel": "HIGH"}}
        recent_stems = srs_plan.recent_stems if srs_plan is not None else None
        last_err: Exception | None = None
        for attempt in range(2):
            if attempt == 1:
                retry_reason = f" Previous attempt failed validation ({last_err}); fix that completely." if last_err else ""
                prompt = (
                    f"quiz me: {count} questions.{focus_note}{srs_note}{quality_rules}{diversity_note}{retry_reason} "
                    "Return ONLY valid JSON wrapped in <quiz_json>...</quiz_json> with keys topic and "
                    "questions[{id,stem,options:{A,B,C,D},correct,explanation,concept}]."
                )
            data = await self._call_gemini(
                [{"text": prompt}],
                sys_prompt,
                extra_gen_config=gen_cfg,
                timeout=90.0,
            )
            try:
                return extract_quiz_json(
                    self._extract_text(data),
                    check_duplicates=True,
                    recent_stems=recent_stems,
                )
            except Exception as err:
                last_err = err
        raise ValueError(f"Gemini returned invalid quiz JSON after retry: {last_err}")

    async def answer_voice_ptt(
        self,
        wav_bytes: bytes,
        mode: str,
        progress: ProgressLog,
        instructions: str,
        latest_flight: MsfsFlightDebrief | None = None,
        mission_eval: MissionEvaluation | None = None,
        weather: EhleWeather | None = None,
        rt_drill: RtDrillStage | None = None,
        tuned_freq: EhleFrequency | None = None,
    ) -> tuple[str, list[str]]:
        if not self.api_key and self.allow_mock:
            if mode == "rt_drill":
                rwy = (
                    latest_flight.ehle.inferred_rwy
                    if latest_flight and latest_flight.ehle.inferred_rwy in ("05", "23")
                    else (weather.active_rwy if weather and weather.active_rwy in ("05", "23") else "23")
                )
                circ = "left-hand" if rwy == "05" else "right-hand"
                qnh = weather.qnh_hpa if weather else 1018
                station_lbl = f"{tuned_freq.station} {tuned_freq.mhz}" if tuned_freq else None
                if rt_drill is not None:
                    reply = (
                        f"## {rt_drill.title}\n"
                        f"ATC ({station_lbl or rt_drill.frequency_label}): 'PH-HCC, roger, QNH {qnh}, Runway {rwy} ({circ}).'\n\n"
                        "## Phraseology Tip\n"
                        f"- Good structure (Who, Where, What). Target example: {rt_drill.example_call}"
                    )
                else:
                    reply = (
                        f"## {station_lbl or 'EHLE Tower Readback (135.180)'}\n"
                        f"'PH-HCC, {station_lbl or 'Lelystad Tower'}, roger, join {circ} downwind Runway {rwy}, report final, QNH {qnh}.'\n\n"
                        "## Phraseology Tip\n"
                        "- Good callsign & position. Always include QNH readback and south-side circuit direction."
                    )
            elif mode == "debrief":
                if latest_flight is not None:
                    reply = _mock_flight_coach_reply(latest_flight, mission_eval=mission_eval)
                else:
                    reply = (
                        "## MSFS Coach Debrief\n"
                        "- No MSFS 2024 flights synced yet. Run msfs-companion and sync a Cabri G2 sortie.\n"
                        "- Next drill: hold a 3 ft hover box <=1.5 m drift and vertical zero-drift set-down."
                    )
            elif latest_flight is not None:
                reply = _mock_flight_coach_reply(latest_flight, mission_eval=mission_eval)
            else:
                reply = (
                    "## Coach Debrief\n"
                    "- Drift on pickup is classic Cabri leftward translating tendency (Fenestron thrust).\n"
                    "- Pre-apply slight right cyclic (right-skid-low) and smooth right pedal as you raise collective."
                )
            return reply, paginate_markdown(reply)

        if mode == "debrief":
            if mission_eval is not None:
                debrief_prompt = (
                    "Deliver a concise CFI post-flight mission debrief referencing the exact passed, warn, and failed "
                    "checks in the Instructor Mission Grade and the MSFS 2024 telemetry above (NR, MAP, VRS, hover "
                    "drift, or touchdown), plus 1 actionable drill for the next EHLE sortie. Format as short bullets "
                    "for an 800x480 e-ink screen."
                )
            else:
                debrief_prompt = (
                    "Give a concise, encouraging post-flight debrief of the student's synced MSFS 2024 Cabri G2 "
                    "telemetry above: 1 clear strength, 1-2 specific metric callouts (NR, MAP, VRS, hover drift, "
                    "or touchdown), and 1 actionable drill for the next EHLE sortie. Format as short bullets for "
                    "an 800x480 e-ink screen."
                    if latest_flight is not None
                    else "No MSFS 2024 flight telemetry is synced yet. Give 3 concise bullet tips for a Cabri G2 "
                    "hover and south-side circuit sortie at EHLE."
                )
            parts: list[dict] = [{"text": debrief_prompt}]
        else:
            if mode == "rt_drill" and rt_drill is not None:
                checklist_txt = "; ".join(rt_drill.checklist)
                freq_ctx = (
                    f"COM1 tuned to {tuned_freq.station} ({tuned_freq.mhz} MHz). "
                    f"Act as {tuned_freq.station} ({tuned_freq.mhz} MHz). "
                    if tuned_freq is not None
                    else f"Act as {rt_drill.atc_role}. "
                )
                mode_hint = (
                    f"The student pilot (flying Cabri G2 PH-HCC) is practicing RT Drill Stage {rt_drill.stage_num}: "
                    f"'{rt_drill.title}' ({rt_drill.level_badge}) on {rt_drill.frequency_label}. {freq_ctx}"
                    f"Situation: {rt_drill.situation} Task: {rt_drill.task} "
                    f"Expected elements: {checklist_txt}. "
                    f"First, respond in-character with a realistic, concise EASA/Dutch ATC "
                    f"response directly to what the student said. "
                    f"Second, add a short '## Coaching Tips' section with 2-3 encouraging bullets: what they nailed, "
                    f"any missing WHO/WHERE/WHAT or readback item, and a crisp 1-line model phraseology if helpful. "
                    f"Keep the whole response concise for an 800x480 e-ink screen."
                )
            elif mode == "rt_drill":
                station_ctx = f"{tuned_freq.station} ({tuned_freq.mhz} MHz)" if tuned_freq else "Lelystad Tower (135.180 MHz)"
                mode_hint = (
                    f"The student is practicing an EASA/Dutch Lelystad (EHLE) radio call in Cabri G2 PH-HCC tuned to {station_ctx}. "
                    "Respond first with a realistic ATC readback, then 2 concise bullet coaching tips."
                )
            else:
                mode_hint = "Listen to the student pilot's question or MSFS debrief and reply concisely for an e-ink screen."
            parts = [
                {"text": mode_hint},
                {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav_bytes).decode("ascii")}},
            ]
        if mode == "rt_drill":
            system_text = self._build_rt_system_prompt(weather)
        else:
            system_text = self._build_system_prompt(
                instructions, progress, latest_flight=latest_flight, mission_eval=mission_eval, weather=weather
            )
        # Note: On Gemini 3+/4 thinking models, maxOutputTokens counts BOTH internal thought
        # tokens and visible output tokens combined; never set a tiny maxOutputTokens cap or
        # the reply will truncate mid-sentence. Use thinkingLevel=LOW for fast voice replies.
        gen_cfg: dict | None = None
        if self.fast_model.lower().startswith(("gemini-3", "gemini-4")):
            gen_cfg = {"thinkingConfig": {"thinkingLevel": "LOW"}}
        data = await self._call_gemini(
            parts,
            system_text,
            model_override=self.fast_model,
            extra_gen_config=gen_cfg,
        )
        text = self._extract_text(data)
        return text, paginate_markdown(text)

    async def grade_rt_drill(
        self,
        rt_drill: RtDrillStage,
        weather: EhleWeather,
        turns: list[tuple[str, str]],
        tuned_freq: EhleFrequency | None = None,
    ) -> tuple[str, list[str]]:
        """Generate a concise Flight Instructor RT drill grade card from the session exchanges."""
        station_lbl = (
            f"{tuned_freq.station} ({tuned_freq.mhz} MHz)"
            if tuned_freq is not None
            else rt_drill.frequency_label
        )
        checklist_txt = "; ".join(rt_drill.checklist)
        if not self.api_key and self.allow_mock:
            if turns:
                reply = (
                    f"## RT GRADE: PASS (9/10) — Stage {rt_drill.stage_num}\n"
                    f"- **Station:** {station_lbl} | RWY {weather.active_rwy} | ATIS {weather.atis_phonetic} | QNH {weather.qnh_hpa}\n"
                    f"- **Nailed:** Clear PH-HCC callsign, concise EASA structure across {len(turns)} turn(s).\n"
                    f"- **Tip:** Always double-check Information {weather.atis_phonetic} and read back QNH {weather.qnh_hpa} + runway.\n"
                    f"- **Model Call:** {rt_drill.example_call}"
                )
            else:
                reply = (
                    f"## RT GRADE: PRACTICE — Stage {rt_drill.stage_num}\n"
                    f"- No transmission captured yet on {station_lbl}.\n"
                    f"- **Checklist:** {checklist_txt}\n"
                    f"- **Model Call:** {rt_drill.example_call}"
                )
            return reply, paginate_markdown(reply)

        if not turns:
            reply = (
                f"## RT GRADE: NO CALL RECORDED\n"
                f"- **Stage {rt_drill.stage_num}:** {rt_drill.title} ({station_lbl})\n"
                f"- **Current EHLE:** RWY {weather.active_rwy} ({weather.circuit_dir}), ATIS {weather.atis_phonetic}, QNH {weather.qnh_hpa}\n"
                f"- **Required elements:** {checklist_txt}\n"
                f"- **Model Call:** {rt_drill.example_call}"
            )
            return reply, paginate_markdown(reply)

        transcript_lines = []
        for idx, (student_txt, atc_txt) in enumerate(turns[-6:], start=1):
            transcript_lines.append(f"Turn {idx} Student (PH-HCC): {student_txt or '(audio)'}")
            transcript_lines.append(f"Turn {idx} ATC: {atc_txt or '(audio)'}")
        convo = "\n".join(transcript_lines)
        prompt = (
            f"Grade the student pilot's completed EHLE RT Drill.\n"
            f"Stage {rt_drill.stage_num}: {rt_drill.title} ({rt_drill.level_badge}) on {station_lbl}.\n"
            f"Live EHLE: RWY {weather.active_rwy} ({weather.circuit_dir}), ATIS Information {weather.atis_phonetic} ({weather.atis_letter}), QNH {weather.qnh_hpa} hPa.\n"
            f"Required elements: {checklist_txt}\n"
            f"Model call: {rt_drill.example_call}\n\n"
            f"Recorded Radio Exchanges:\n{convo}\n\n"
            "Write a concise Flight Instructor Grade Card for an 800x480 e-ink screen:\n"
            "- Heading: `## RT GRADE: PASS (X/10)` or `## RT GRADE: PRACTICE (X/10)`\n"
            "- 1 bullet: What the student nailed\n"
            "- 1-2 bullets: Any missed WHO/WHERE/WHAT, ATIS letter, QNH/runway readback, or wrong frequency\n"
            "- 1 bullet: Crisp 1-line model phraseology\n"
            "Keep under 110 words."
        )
        system_text = self._build_rt_system_prompt(weather)
        gen_cfg: dict | None = None
        if self.fast_model.lower().startswith(("gemini-3", "gemini-4")):
            gen_cfg = {"thinkingConfig": {"thinkingLevel": "LOW"}}
        data = await self._call_gemini(
            [{"text": prompt}],
            system_text,
            model_override=self.fast_model,
            extra_gen_config=gen_cfg,
        )
        text = self._extract_text(data) or (
            f"## RT GRADE: COMPLETE — Stage {rt_drill.stage_num}\n"
            f"- Nice work practicing {rt_drill.title}.\n"
            f"- **Model Call:** {rt_drill.example_call}"
        )
        return text, paginate_markdown(text)

    @staticmethod
    def _clean_tts_text(text: str) -> str:
        """Strip markdown tokens and expand PH-HCC to ICAO phonetics so TTS speaks cleanly."""
        cleaned = re.sub(r"```.*?```", " ", text, flags=re.DOTALL)
        cleaned = re.sub(r"(?m)^\s*#{1,6}\s*", "", cleaned)
        cleaned = re.sub(r"(?m)^\s*[-*•]\s+", "", cleaned)
        cleaned = cleaned.replace("**", "").replace("__", "").replace("`", "")
        cleaned = re.sub(r"\bPH-HCC\b", "Papa Hotel Hotel Charlie Charlie", cleaned)
        cleaned = re.sub(r"\s+", " ", cleaned).strip()
        return cleaned[:900]

    async def synthesize_pcm16(self, text: str) -> bytes:
        if not self.api_key:
            return generate_tone_pcm16(660.0, 0.35, 16000)
        spoken = self._clean_tts_text(text)
        if not spoken:
            return generate_tone_pcm16(520.0, 0.25, 16000)
        candidates: list[str] = []
        for m in (self.tts_model, "gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"):
            if m and m not in candidates:
                candidates.append(m)
        # Pure TTS models (gemini-3.8-flash-tts) speak contents verbatim — do NOT prepend
        # meta-instructions like "Read aloud clearly as an ATC controller:".
        prompt_parts = [{"text": spoken}]
        for model_name in candidates:
            try:
                data = await self._call_gemini(
                    prompt_parts,
                    system_text="",
                    model_override=model_name,
                    extra_gen_config={"responseModalities": ["AUDIO"]},
                    timeout=15.0,
                )
                for part in self._extract_parts(data):
                    inline = part.get("inlineData")
                    if inline and inline.get("data"):
                        raw_audio = base64.b64decode(inline["data"])
                        pcm16 = decode_tts_audio_to_pcm16_16k(raw_audio, inline.get("mimeType", ""))
                        if pcm16:
                            return pcm16
            except Exception as exc:
                logger.warning("TTS model %s failed (%s); trying fallback", model_name, exc)
        return generate_tone_pcm16(520.0, 0.25, 16000)
