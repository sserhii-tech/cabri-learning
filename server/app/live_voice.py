from __future__ import annotations

import asyncio
import base64
import json
import logging
import re
import uuid
from typing import Any, Callable

import websockets
from fastapi import WebSocket, WebSocketDisconnect

from app.gemini_service import generate_tone_pcm16, paginate_markdown, resample_pcm16_mono
from app.models import EhleWeather, ProgressLog
from app.rt_drills import RtDrillStage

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
) -> str:
    """Build a crisp English-only system prompt optimized for low-latency native-audio Gemini Live."""
    wind_txt = (
        "calm"
        if weather.wind_speed_kt == 0
        else f"{weather.wind_dir_deg or 0:03d} deg at {weather.wind_speed_kt} kt"
        + (f" gusting {weather.wind_gust_kt} kt" if weather.wind_gust_kt else "")
    )
    wx_line = (
        f"Live EHLE weather: active Runway {weather.active_rwy} ({weather.circuit_dir} south-side "
        f"helicopter circuit, 500 ft AMSL), wind {wind_txt}, QNH {weather.qnh_hpa} hPa, "
        f"visibility {weather.visibility_str}, clouds {weather.clouds_str}."
    )

    if mode == "rt_drill" and rt_drill is not None:
        checklist_txt = "; ".join(rt_drill.checklist)
        return (
            "ALWAYS speak in clear English aviation phraseology (never switch languages even if audio is faint). "
            "You are running a live two-way radio telephony training drill for a PPL(H) student flying "
            f"Guimbal Cabri G2 PH-HCC (Papa Hotel Hotel Charlie Charlie) at Lelystad Airport (EHLE). {wx_line}\n"
            f"Active Drill Stage {rt_drill.stage_num}: {rt_drill.title} ({rt_drill.level_badge}) "
            f"on {rt_drill.frequency_label}.\n"
            f"Your ATC role: {rt_drill.atc_role}.\n"
            f"Situation: {rt_drill.situation}\n"
            f"Student task: {rt_drill.task}\n"
            f"Key phraseology elements: {checklist_txt}.\n"
            "Instructions:\n"
            "1. First respond naturally in-character as ATC with a realistic, concise EASA/Dutch radio transmission.\n"
            "2. If a readback is expected (clearance, QNH, runway, hold-short), pause after your ATC call or invite "
            "the student's readback so they can key PTT again for a real multi-turn exchange.\n"
            "3. After they complete the call or readback, give 1-2 short, encouraging spoken instructor tips "
            "(what they nailed and any missing WHO/WHERE/WHAT item). Keep every turn brief (under 12 seconds spoken)."
        )

    if mode == "rt_drill":
        return (
            "ALWAYS speak in clear English aviation phraseology. You are Lelystad Tower (135.180 MHz) "
            f"and an encouraging helicopter flight instructor training Cabri G2 PH-HCC. {wx_line} "
            "Respond first as ATC with a crisp EASA/Dutch readback, then add one short encouraging phraseology tip."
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
    store_reply: Callable[[str, str, list[str], bytes], None],
) -> None:
    """Deterministic local/test Live Radio session when GEMINI_API_KEY is empty and ALLOW_MOCK_AI=true."""
    await ws.send_json(
        {
            "type": "ready",
            "model": "mock-live",
            "mode": mode,
            "drill_id": rt_drill.id if rt_drill else "",
        }
    )
    pcm_bytes_received = 0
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
        elif mtype == "ptt_start":
            pcm_bytes_received = 0
            await ws.send_json({"type": "listening"})
        elif mtype == "ptt_end":
            tone = generate_tone_pcm16(680.0, 0.30, 16000)
            # Stream in realistic 2,048-byte chunks (64 ms @ 16 kHz)
            for off in range(0, len(tone), 2048):
                await ws.send_bytes(tone[off : off + 2048])
            if rt_drill is not None:
                transcript = (
                    f"PH-HCC, {rt_drill.atc_role.split('(')[0].strip()}, roger, "
                    f"Runway {weather.active_rwy} ({weather.circuit_dir}), QNH {weather.qnh_hpa}. "
                    f"Good clear transmission ({pcm_bytes_received} bytes received)."
                )
                title = f"LIVE RT • {rt_drill.level_badge}"
            else:
                transcript = (
                    f"PH-HCC, Lelystad Tower, roger, QNH {weather.qnh_hpa}, Runway {weather.active_rwy}. "
                    f"Live radio mock reply ({pcm_bytes_received} bytes received)."
                )
                title = "LIVE RADIO"
            reply_id = uuid.uuid4().hex[:10]
            pages = paginate_markdown(transcript)
            store_reply(reply_id, title, pages, tone)
            await ws.send_json(
                {
                    "type": "turn_complete",
                    "reply_id": reply_id,
                    "pages": len(pages),
                    "transcript": transcript,
                    "input_transcript": "",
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
    store_reply: Callable[[str, str, list[str], bytes], None],
    ws_connect: Any | None = None,
) -> None:
    """Bridge a client WebSocket (raw 16 kHz PCM binary + tiny JSON control) to Gemini Live API."""
    if not api_key and allow_mock:
        await _run_mock_live_session(
            ws,
            mode=mode,
            weather=weather,
            rt_drill=rt_drill,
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
                }
            )

            stop_event = asyncio.Event()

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
                        elif mtype == "ptt_start":
                            if not ptt_active:
                                ptt_active = True
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityStart": {}}}))
                            await ws.send_json({"type": "listening"})
                        elif mtype == "ptt_end":
                            if ptt_active:
                                ptt_active = False
                                await gemini_ws.send(json.dumps({"realtimeInput": {"activityEnd": {}}}))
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
                            reply_id = uuid.uuid4().hex[:10]
                            display_md = (
                                f"**You:** {input_txt}\n\n**ATC / Coach:** {transcript_txt}"
                                if input_txt
                                else transcript_txt
                            )
                            pages = paginate_markdown(display_md)
                            title = (
                                f"LIVE RT • {rt_drill.level_badge}"
                                if rt_drill is not None
                                else ("LIVE RT DRILL" if mode == "rt_drill" else "LIVE COACH")
                            )
                            store_reply(reply_id, title, pages, bytes(turn_audio))
                            await ws.send_json(
                                {
                                    "type": "turn_complete",
                                    "reply_id": reply_id,
                                    "pages": len(pages),
                                    "transcript": transcript_txt,
                                    "input_transcript": input_txt,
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
