from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import uuid
from typing import Any, Awaitable, Callable

import websockets
from fastapi import WebSocket, WebSocketDisconnect

from app.gemini_service import generate_tone_pcm16, paginate_markdown, resample_pcm16_mono
from app.models import EhleWeather, ProgressLog
from app.rt_drills import EhleFrequency, RtDrillStage, get_ehle_frequency

logger = logging.getLogger("cabri_bridge.live_voice")

GEMINI_LIVE_WS_BASE = (
    "wss://generativelanguage.googleapis.com/ws/"
    "google.ai.generativelanguage.v1beta.GenerativeService.BidiGenerateContent"
)


def build_live_system_instruction(
    *,
    mode: str,
    weather: EhleWeather,
    progress: ProgressLog,
    rt_drill: RtDrillStage | None = None,
    tuned_freq: EhleFrequency | None = None,
) -> str:
    """Build a crisp English-only system prompt optimized for low-latency native-audio Gemini Live."""
    wind_txt = (
        "calm"
        if weather.wind_speed_kt == 0
        else f"{weather.wind_dir_deg or 0:03d} deg at {weather.wind_speed_kt} kt"
        + (f" gusting {weather.wind_gust_kt} kt" if weather.wind_gust_kt else "")
    )
    wx_line = (
        f"Live EHLE weather: Current ATIS is Information {weather.atis_phonetic} ({weather.atis_letter}), "
        f"active Runway {weather.active_rwy} ({weather.circuit_dir} south-side "
        f"helicopter circuit, 500 ft AMSL), wind {wind_txt}, QNH {weather.qnh_hpa} hPa, "
        f"visibility {weather.visibility_str}, clouds {weather.clouds_str}."
    )

    rwy_spoken = "Zero Five" if weather.active_rwy == "05" else "Two Three"
    phonetic_rule = (
        "STRICT CALLSIGN & ICAO PHONETIC RULES (NON-NEGOTIABLE): "
        "1) The student's callsign is ALWAYS PH-HCC — spoken strictly in ICAO phonetics as "
        "'Papa Hotel Hotel Charlie Charlie' (exact letters P-H-H-C-C). NEVER change, swap, shorten, "
        "or omit the callsign in ANY transmission. "
        f"2) NEVER change or omit the live ATIS letter (Information {weather.atis_phonetic}), "
        f"active runway (Runway {rwy_spoken}), or QNH ({weather.qnh_hpa}). "
        "3) ALWAYS use the standard ICAO phonetic alphabet for callsigns, ATIS letters, taxiways, and "
        "reporting points (e.g., 'Papa Hotel Hotel Charlie Charlie', 'Information "
        f"{weather.atis_phonetic}', 'Echo', 'Sierra') — NEVER read PH-HCC as raw letters 'P-H-H-C-C'. "
        "Read runways, frequencies, headings, squawks, and QNH digit-by-digit in ICAO phraseology "
        "(e.g., 'Runway " + rwy_spoken + "', 'QNH " + " ".join(str(weather.qnh_hpa)) + "'). "
        "4) If the student omits, changes, or fails to use ICAO phonetics for their callsign, "
        f"ATIS Information {weather.atis_phonetic}, runway, or QNH, correct them in-character and note it in feedback."
    )

    if mode == "rt_drill" and rt_drill is not None:
        checklist_txt = "; ".join(rt_drill.checklist)
        active_freq = tuned_freq or get_ehle_frequency(rt_drill.default_freq_id)
        freq_rule = (
            f"The student's COM1 radio is currently tuned to {active_freq.station} ({active_freq.mhz} MHz). "
            "Always act as the ATC controller on whichever COM1 frequency the student is currently tuned to! "
            "If the student changes frequency mid-session, you will receive a [COM1 TUNED] update and MUST "
            "immediately switch persona to the new station (e.g., from Lelystad Delivery 123.680 to Lelystad "
            "Tower 135.180 or Amsterdam Information 124.300). "
            "If the student calls the wrong station for their tuned frequency, gently remind them which "
            "frequency they are on and tell them to turn the COM1 knob to switch. "
            "If tuned to ATIS (120.730), remind them ATIS is receive-only!"
            if active_freq is not None
            else ""
        )
        return (
            "ALWAYS speak in clear English aviation phraseology (never switch languages even if audio is faint). "
            "You are running a live two-way radio telephony training drill for a PPL(H) student flying "
            f"Guimbal Cabri G2 PH-HCC (Papa Hotel Hotel Charlie Charlie) at Lelystad Airport (EHLE). {wx_line}\n"
            f"{phonetic_rule}\n"
            f"{freq_rule}\n"
            f"Active Drill Stage {rt_drill.stage_num}: {rt_drill.title} ({rt_drill.level_badge}) "
            f"on {rt_drill.frequency_label}.\n"
            f"Starting ATC role: {rt_drill.atc_role}.\n"
            f"Situation: {rt_drill.situation}\n"
            f"Student task: {rt_drill.task}\n"
            f"Key phraseology elements: {checklist_txt}.\n"
            "Instructions:\n"
            "1. NEVER repeat a clearance you already issued (do not loop 'cleared to take off' or 'cleared to land').\n"
            f"2. ATIS CHECK: Current valid EHLE ATIS is Information {weather.atis_phonetic} ({weather.atis_letter}). "
            "Whenever the student reports ATIS (or on startup / inbound initial contact), VERIFY they said "
            f"Information {weather.atis_phonetic}. If they give the wrong letter or omit it, politely correct them "
            f"in-character ('Papa Hotel Hotel Charlie Charlie, confirm Information {weather.atis_phonetic}, QNH {weather.qnh_hpa}') and note it in feedback!\n"
            "3. Turn 1: Respond naturally in-character as the tuned ATC station with ONE concise EASA/Dutch transmission, "
            "always addressing the aircraft as 'Papa Hotel Hotel Charlie Charlie'.\n"
            "4. Once the student completes the required readback or task (typically 1-2 exchanges, or whenever you receive a [DRILL WRAP-UP] note), "
            "briefly acknowledge in-character ('Papa Hotel Hotel Charlie Charlie, readback correct'), then IMMEDIATELY stop ATC roleplay, switch to Flight Instructor mode, "
            "give concise spoken feedback (1 thing they nailed + 1 specific phraseology tip), and finish by saying 'Drill complete!'.\n"
            "Keep every turn crisp and under 12 seconds spoken."
        )

    if mode == "rt_drill":
        active_freq = tuned_freq or get_ehle_frequency("twr")
        station_txt = f"{active_freq.station} ({active_freq.mhz} MHz)" if active_freq else "Lelystad Tower (135.180 MHz)"
        return (
            f"ALWAYS speak in clear English aviation phraseology. You are {station_txt} "
            f"and an encouraging helicopter flight instructor training Cabri G2 PH-HCC (Papa Hotel Hotel Charlie Charlie). {wx_line}\n"
            f"{phonetic_rule}\n"
            "Respond first as ATC on the tuned frequency with a crisp EASA/Dutch readback, then add one short encouraging phraseology tip."
        )

    weak_txt = ", ".join(progress.weak_spots_to_drill[:6]) or "none listed"
    return (
        "ALWAYS speak in clear, encouraging English. You are a Cabri G2 helicopter flight instructor (CFI) "
        f"training a PPL(H) student at Lelystad Airport (EHLE) on Day {progress.next_day}. {wx_line} "
        f"Student weak spots: {weak_txt}. "
        "Cabri G2 rules: clockwise main rotor (collective UP = RIGHT pedal, DOWN = LEFT pedal), "
        "NR green arc 515-540 RPM, VY 50 KIAS, Best Glide 80 KIAS, Power-Off VNE 110 KIAS. "
        "Answer the student's question concisely in 2-4 spoken sentences."
    )


def build_live_setup_payload(
    *,
    model: str,
    voice: str,
    system_instruction: str,
) -> dict[str, Any]:
    model_ref = model if model.startswith("models/") else f"models/{model}"
    return {
        "setup": {
            "model": model_ref,
            "generationConfig": {
                "responseModalities": ["AUDIO"],
                "speechConfig": {
                    "voiceConfig": {
                        "prebuiltVoiceConfig": {
                            "voiceName": voice or "Puck",
                        }
                    }
                },
            },
            "systemInstruction": {"parts": [{"text": system_instruction}]},
            "outputAudioTranscription": {},
            "inputAudioTranscription": {},
            "realtimeInputConfig": {
                "automaticActivityDetection": {
                    "disabled": True,
                }
            },
        }
    }


def _parse_pcm_rate(mime_type: str, default_rate: int = 24000) -> int:
    match = re.search(r"rate=(\d+)", mime_type or "")
    return int(match.group(1)) if match else default_rate


async def _run_mock_live_session(
    ws: WebSocket,
    *,
    mode: str,
    weather: EhleWeather,
    rt_drill: RtDrillStage | None,
    tuned_freq: EhleFrequency | None,
    store_reply: Callable[[str, str, list[str], bytes, bool], None],
) -> None:
    """Deterministic local/test Live Radio session when GEMINI_API_KEY is empty and ALLOW_MOCK_AI=true."""
    cur_freq = tuned_freq or (get_ehle_frequency(rt_drill.default_freq_id) if rt_drill else get_ehle_frequency("twr"))
    await ws.send_json(
        {
            "type": "ready",
            "model": "mock-live",
            "mode": mode,
            "drill_id": rt_drill.id if rt_drill else "",
            "freq": cur_freq.id if cur_freq else "twr",
        }
    )
    pcm_bytes_received = 0
    turn_count = 0
    target_turns = rt_drill.expected_turns if rt_drill is not None else 2
    while True:
        msg = await ws.receive()
        if msg.get("type") == "websocket.disconnect":
            break
        if msg.get("bytes") is not None:
            pcm_bytes_received += len(msg["bytes"])
            continue
        raw_text = msg.get("text")
        if not raw_text:
            continue
        try:
            payload = json.loads(raw_text)
        except json.JSONDecodeError:
            continue
        mtype = payload.get("type")
        if mtype == "ping":
            await ws.send_json({"type": "pong"})
        elif mtype == "tune":
            new_freq = get_ehle_frequency(str(payload.get("freq", "")))
            if new_freq is not None:
                cur_freq = new_freq
                target_turns = min(4, max(target_turns, turn_count + 1))
                await ws.send_json(
                    {
                        "type": "tuned",
                        "freq": cur_freq.id,
                        "short": cur_freq.short,
                        "mhz": cur_freq.mhz,
                        "station": cur_freq.station,
                    }
                )
        elif mtype == "ptt_start":
            pcm_bytes_received = 0
            await ws.send_json({"type": "listening"})
        elif mtype in ("ptt_end", "finish_drill"):
            turn_count += 1
            is_complete = (mtype == "finish_drill") or (mode == "rt_drill" and turn_count >= target_turns)
            tone = generate_tone_pcm16(680.0, 0.30, 16000)
            for off in range(0, len(tone), 2048):
                await ws.send_bytes(tone[off : off + 2048])
            station_lbl = f"{cur_freq.station} ({cur_freq.mhz})" if cur_freq else "Lelystad Tower"
            if is_complete:
                transcript = (
                    f"Readback correct, PH-HCC. Drill complete! "
                    f"Great job communicating with {station_lbl} (RWY {weather.active_rwy}, QNH {weather.qnh_hpa}). "
                    f"Tip: keep WHO-WHERE-WHAT crisp and always read back QNH and runway."
                )
                title = f"RT COMPLETE • {cur_freq.short}" if cur_freq else "RT DRILL COMPLETE"
            elif rt_drill is not None:
                transcript = (
                    f"PH-HCC, {station_lbl}, roger, "
                    f"Runway {weather.active_rwy} ({weather.circuit_dir}), QNH {weather.qnh_hpa}. "
                    f"Good clear transmission ({pcm_bytes_received} bytes received)."
                )
                title = f"LIVE RT • {cur_freq.short} {cur_freq.mhz}" if cur_freq else f"LIVE RT • {rt_drill.level_badge}"
            else:
                transcript = (
                    f"PH-HCC, {station_lbl}, roger, QNH {weather.qnh_hpa}, Runway {weather.active_rwy}. "
                    f"Live radio mock reply ({pcm_bytes_received} bytes received)."
                )
                title = "LIVE RADIO"
            reply_id = uuid.uuid4().hex[:10]
            pages = paginate_markdown(transcript)
            store_reply(reply_id, title, pages, tone, is_complete)
            await ws.send_json(
                {
                    "type": "turn_complete",
                    "reply_id": reply_id,
                    "pages": len(pages),
                    "transcript": transcript,
                    "input_transcript": "",
                    "freq": cur_freq.id if cur_freq else "twr",
                    "drill_complete": is_complete,
                    "turn_num": turn_count,
                }
            )


async def run_live_voice_session(
    ws: WebSocket,
    *,
    api_key: str,
    model: str,
    voice: str,
    allow_mock: bool,
    mode: str,
    weather: EhleWeather,
    progress: ProgressLog,
    rt_drill: RtDrillStage | None,
    store_reply: Callable[[str, str, list[str], bytes, bool], None],
    tuned_freq: EhleFrequency | None = None,
    ws_connect: Any | None = None,
    on_turn: Callable[[str, str], None] | None = None,
    grade_fn: Callable[[list[tuple[str, str]], EhleFrequency | None], Awaitable[tuple[str, list[str], bytes]]] | None = None,
) -> None:
    """Bridge a client WebSocket (raw 16 kHz PCM binary + tiny JSON control) to Gemini Live API."""
    cur_freq = tuned_freq or (get_ehle_frequency(rt_drill.default_freq_id) if rt_drill else get_ehle_frequency("twr"))
    if not api_key and allow_mock:
        await _run_mock_live_session(
            ws,
            mode=mode,
            weather=weather,
            rt_drill=rt_drill,
            tuned_freq=cur_freq,
            store_reply=store_reply,
        )
        return

    if not api_key:
        await ws.send_json({"type": "error", "message": "GEMINI_API_KEY is not configured"})
        await ws.close(code=1011)
        return

    sys_inst = build_live_system_instruction(
        mode=mode,
        weather=weather,
        progress=progress,
        rt_drill=rt_drill,
        tuned_freq=cur_freq,
    )
    setup_payload = build_live_setup_payload(model=model, voice=voice, system_instruction=sys_inst)
    upstream_url = f"{GEMINI_LIVE_WS_BASE}?key={api_key}"
    connector = ws_connect or websockets.connect

    try:
        async with connector(upstream_url, open_timeout=15, max_size=8 * 1024 * 1024) as gemini_ws:
            await gemini_ws.send(json.dumps(setup_payload))
            setup_raw = await asyncio.wait_for(gemini_ws.recv(), timeout=15)
            setup_msg = json.loads(setup_raw)
            if "setupComplete" not in setup_msg:
                raise RuntimeError(f"Unexpected Gemini Live setup response: {str(setup_msg)[:180]}")

            await ws.send_json(
                {
                    "type": "ready",
                    "model": model,
                    "mode": mode,
                    "drill_id": rt_drill.id if rt_drill else "",
                    "freq": cur_freq.id if cur_freq else "twr",
                }
            )

            stop_event = asyncio.Event()
            active_freq_box: list[EhleFrequency | None] = [cur_freq]
            session_turns: list[tuple[str, str]] = []
            turn_state = {
                "count": 0,
                "target": rt_drill.expected_turns if rt_drill is not None else 2,
                "force_complete": False,
            }

            async def _client_to_gemini() -> None:
                ptt_active = False
                try:
                    while not stop_event.is_set():
                        msg = await ws.receive()
                        if msg.get("type") == "websocket.disconnect":
                            break
                        raw_bytes = msg.get("bytes")
                        if raw_bytes is not None:
                            if not raw_bytes:
                                continue
                            if not ptt_active:
                                ptt_active = True
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
                            b64 = base64.b64encode(raw_bytes).decode("ascii")
                            await gemini_ws.send(
                                json.dumps(
                                    {
                                        "realtimeInput": {
                                            "audio": {
                                                "mimeType": "audio/pcm;rate=16000",
                                                "data": b64,
                                            }
                                        }
                                    }
                                )
                            )
                            continue
                        raw_text = msg.get("text")
                        if not raw_text:
                            continue
                        try:
                            payload = json.loads(raw_text)
                        except json.JSONDecodeError:
                            continue
                        mtype = payload.get("type")
                        if mtype == "ping":
                            await ws.send_json({"type": "pong"})
                        elif mtype == "tune":
                            new_freq = get_ehle_frequency(str(payload.get("freq", "")))
                            if new_freq is not None:
                                active_freq_box[0] = new_freq
                                # Allow one more exchange on the newly tuned station (e.g. Delivery -> Tower)
                                turn_state["target"] = min(4, max(turn_state["target"], turn_state["count"] + 1))
                                rx_note = (
                                    " (RECEIVE-ONLY ATIS — if pilot transmits here, remind them ATIS is receive-only!)"
                                    if new_freq.rx_only
                                    else f" — you are now acting as {new_freq.station} on {new_freq.mhz} MHz."
                                )
                                await gemini_ws.send(
                                    json.dumps(
                                        {
                                            "clientContent": {
                                                "turns": [
                                                    {
                                                        "role": "user",
                                                        "parts": [
                                                            {
                                                                "text": f"[COM1 TUNED TO: {new_freq.station} {new_freq.mhz} MHz{rx_note} Wait for pilot's next transmission.]"
                                                            }
                                                        ],
                                                    }
                                                ],
                                                "turnComplete": False,
                                            }
                                        }
                                    )
                                )
                                await ws.send_json(
                                    {
                                        "type": "tuned",
                                        "freq": new_freq.id,
                                        "short": new_freq.short,
                                        "mhz": new_freq.mhz,
                                        "station": new_freq.station,
                                    }
                                )
                        elif mtype == "ptt_start":
                            if not ptt_active:
                                ptt_active = True
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
                            await ws.send_json({"type": "listening"})
                        elif mtype == "ptt_end":
                            if ptt_active:
                                ptt_active = False
                                turn_state["count"] += 1
                                if mode == "rt_drill" and turn_state["count"] >= turn_state["target"]:
                                    turn_state["force_complete"] = True
                                    await gemini_ws.send(
                                        json.dumps(
                                            {
                                                "clientContent": {
                                                    "turns": [
                                                        {
                                                            "role": "user",
                                                            "parts": [
                                                                {
                                                                    "text": (
                                                                        "[DRILL WRAP-UP: Final turn of this RT drill. "
                                                                        "Do NOT repeat previous clearances. Briefly acknowledge in-character, "
                                                                        "then immediately switch to Flight Instructor debrief: give 1 specific strength, "
                                                                        "1 short phraseology tip, and end by saying 'Drill complete!']"
                                                                    )
                                                                }
                                                            ],
                                                        }
                                                    ],
                                                    "turnComplete": False,
                                                }
                                            }
                                        )
                                    )
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
                        elif mtype == "finish_drill":
                            if ptt_active:
                                ptt_active = False
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
                            turn_state["force_complete"] = True
                            if grade_fn is not None:
                                try:
                                    grade_text, pages, pcm16 = await grade_fn(list(session_turns), active_freq_box[0])
                                except Exception as exc:
                                    logger.warning("RT grade_fn failed (%s); falling back to quick summary", exc)
                                    grade_text = (
                                        f"## RT GRADE: COMPLETE\n"
                                        f"- Good practice on {rt_drill.title if rt_drill else 'EHLE RT'}.\n"
                                        f"- Keep WHO-WHERE-WHAT, ATIS {weather.atis_phonetic}, and QNH {weather.qnh_hpa} sharp."
                                    )
                                    pages = paginate_markdown(grade_text)
                                    pcm16 = b""
                                cur_f = active_freq_box[0]
                                title = (
                                    f"RT GRADE • STAGE {rt_drill.stage_num}"
                                    if rt_drill is not None
                                    else "RT DRILL GRADE"
                                )
                                reply_id = uuid.uuid4().hex[:10]
                                store_reply(reply_id, title, pages, pcm16, True)
                                if pcm16:
                                    for off in range(0, len(pcm16), 4096):
                                        await ws.send_bytes(pcm16[off : off + 4096])
                                await ws.send_json(
                                    {
                                        "type": "turn_complete",
                                        "reply_id": reply_id,
                                        "pages": len(pages),
                                        "transcript": grade_text,
                                        "input_transcript": "",
                                        "freq": cur_f.id if cur_f else "twr",
                                        "drill_complete": True,
                                        "turn_num": turn_state["count"],
                                    }
                                )
                            else:
                                await gemini_ws.send(
                                    json.dumps(
                                        {
                                            "clientContent": {
                                                "turns": [
                                                    {
                                                        "role": "user",
                                                        "parts": [
                                                            {
                                                                "text": (
                                                                    "[DRILL WRAP-UP: The student has finished this RT drill and is requesting feedback now. "
                                                                    "Stop ATC roleplay completely. Give a concise, encouraging Flight Instructor debrief: "
                                                                    "what they did well, any missed WHO/WHERE/WHAT or readback element, and end with 'Drill complete!']"
                                                                )
                                                            }
                                                        ],
                                                    }
                                                ],
                                                "turnComplete": True,
                                            }
                                        }
                                    )
                                )
                        elif mtype == "text_turn":
                            text_prompt = str(payload.get("text", "")).strip()
                            if text_prompt:
                                await gemini_ws.send(
                                    json.dumps(
                                        {
                                            "clientContent": {
                                                "turns": [{"role": "user", "parts": [{"text": text_prompt}]}],
                                                "turnComplete": True,
                                            }
                                        }
                                    )
                                )
                except WebSocketDisconnect:
                    pass
                finally:
                    stop_event.set()

            async def _gemini_to_client() -> None:
                out_transcript: list[str] = []
                in_transcript: list[str] = []
                turn_audio = bytearray()
                try:
                    async for raw in gemini_ws:
                        if stop_event.is_set():
                            break
                        data = json.loads(raw)
                        sc = data.get("serverContent")
                        if not sc:
                            continue

                        in_tr = sc.get("inputTranscription")
                        if isinstance(in_tr, dict) and in_tr.get("text"):
                            in_transcript.append(in_tr["text"])

                        out_tr = sc.get("outputTranscription")
                        if isinstance(out_tr, dict) and out_tr.get("text"):
                            out_transcript.append(out_tr["text"])

                        model_turn = sc.get("modelTurn") or {}
                        for part in model_turn.get("parts") or []:
                            inline = part.get("inlineData")
                            if inline and inline.get("data"):
                                raw_pcm = base64.b64decode(inline["data"])
                                src_rate = _parse_pcm_rate(inline.get("mimeType", ""), default_rate=24000)
                                pcm16 = resample_pcm16_mono(raw_pcm, src_rate=src_rate, dst_rate=16000)
                                if pcm16:
                                    turn_audio.extend(pcm16)
                                    # Send in <= 4,096 B chunks so ESP32 WebSocket RX buffer never overflows
                                    for off in range(0, len(pcm16), 4096):
                                        await ws.send_bytes(pcm16[off : off + 4096])
                            elif part.get("text") and not part.get("thought"):
                                out_transcript.append(part["text"])

                        if sc.get("turnComplete"):
                            transcript_txt = "".join(out_transcript).strip()
                            input_txt = "".join(in_transcript).strip()
                            if not transcript_txt:
                                transcript_txt = "(Spoken ATC response completed.)"
                            session_turns.append((input_txt, transcript_txt))
                            if on_turn is not None:
                                on_turn(input_txt, transcript_txt)
                            reply_id = uuid.uuid4().hex[:10]
                            display_md = (
                                f"**You:** {input_txt}\n\n**ATC / Coach:** {transcript_txt}"
                                if input_txt
                                else transcript_txt
                            )
                            pages = paginate_markdown(display_md)
                            cur_f = active_freq_box[0]
                            is_complete = bool(
                                turn_state["force_complete"]
                                or ("drill complete" in transcript_txt.lower())
                            )
                            title = (
                                (f"RT COMPLETE • {cur_f.short}" if cur_f is not None else "RT DRILL COMPLETE")
                                if (mode == "rt_drill" and is_complete)
                                else (
                                    f"LIVE RT • {cur_f.short} {cur_f.mhz}"
                                    if (mode == "rt_drill" and cur_f is not None)
                                    else (
                                        f"LIVE RT • {rt_drill.level_badge}"
                                        if rt_drill is not None
                                        else ("LIVE RT DRILL" if mode == "rt_drill" else "LIVE COACH")
                                    )
                                )
                            )
                            store_reply(reply_id, title, pages, bytes(turn_audio), is_complete)
                            await ws.send_json(
                                {
                                    "type": "turn_complete",
                                    "reply_id": reply_id,
                                    "pages": len(pages),
                                    "transcript": transcript_txt,
                                    "input_transcript": input_txt,
                                    "freq": cur_f.id if cur_f else "twr",
                                    "drill_complete": is_complete,
                                    "turn_num": turn_state["count"],
                                }
                            )
                            out_transcript.clear()
                            in_transcript.clear()
                            turn_audio.clear()
                except (WebSocketDisconnect, websockets.ConnectionClosed):
                    pass
                finally:
                    stop_event.set()

            c2g = asyncio.create_task(_client_to_gemini())
            g2c = asyncio.create_task(_gemini_to_client())
            try:
                done, pending = await asyncio.wait({c2g, g2c}, return_when=asyncio.FIRST_COMPLETED)
                stop_event.set()
                for task in pending:
                    task.cancel()
                await asyncio.gather(*pending, return_exceptions=True)
                for task in done:
                    if not task.cancelled():
                        exc = task.exception()
                        if exc is not None and not isinstance(exc, asyncio.CancelledError):
                            raise exc
            finally:
                stop_event.set()
                for task in (c2g, g2c):
                    if not task.done():
                        task.cancel()
                await asyncio.gather(c2g, g2c, return_exceptions=True)
    except (WebSocketDisconnect, asyncio.CancelledError):
        return
    except Exception as exc:
        logger.warning("Gemini Live WebSocket session error: %s", exc)
        try:
            await ws.send_json({"type": "error", "message": f"Live voice error: {exc}"})
            await ws.close(code=1011)
        except Exception:
            pass
