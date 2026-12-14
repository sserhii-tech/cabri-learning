from __future__ import annotations

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from app.config import Settings
from app.gemini_service import generate_tone_pcm16
from app.main import create_app


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    original_send = httpx.AsyncClient.send

    async def _guarded_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await original_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)


def _make_app(tmp_path: Path, **overrides):
    opts = {
        "_env_file": None,
        "device_token": "secret-tok",
        "gemini_api_key": "",
        "gemini_live_model": "gemini-3.8-live",
        "gemini_live_voice": "Puck",
        "github_token": "",
        "data_dir": tmp_path,
        "allow_mock_ai": True,
        **overrides,
    }
    return create_app(Settings(**opts))


def test_live_voice_ws_rejects_invalid_token(tmp_path: Path):
    app = _make_app(tmp_path)
    client = TestClient(app)
    with pytest.raises(WebSocketDisconnect) as exc_info:
        with client.websocket_connect("/api/v1/voice/live?mode=rt_drill&token=wrong"):
            pass
    assert exc_info.value.code == 1008


def test_live_voice_ws_mock_session_streams_pcm_and_stores_eink_reply(tmp_path: Path):
    app = _make_app(tmp_path)
    client = TestClient(app)
    headers = {"Authorization": "Bearer secret-tok"}

    with client.websocket_connect(
        "/api/v1/voice/live?mode=rt_drill&drill_id=downwind_report",
        headers=headers,
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["model"] == "mock-live"
        assert ready["drill_id"] == "downwind_report"

        ws.send_json({"type": "ping"})
        assert ws.receive_json() == {"type": "pong"}

        # Switch frequency mid-session (e.g. Delivery -> Tower)
        ws.send_json({"type": "tune", "freq": "twr"})
        tuned = ws.receive_json()
        assert tuned["type"] == "tuned"
        assert tuned["freq"] == "twr"
        assert tuned["mhz"] == "135.180"

        ws.send_json({"type": "ptt_start"})
        assert ws.receive_json()["type"] == "listening"
        ws.send_bytes(b"\x00\x01" * 1600)
        ws.send_bytes(b"\x00\x02" * 1600)
        ws.send_json({"type": "ptt_end"})

        pcm_received = bytearray()
        turn_done = None
        while True:
            msg = ws.receive()
            if msg.get("bytes") is not None:
                pcm_received.extend(msg["bytes"])
            elif msg.get("text") is not None:
                turn_done = json.loads(msg["text"])
                if turn_done.get("type") == "turn_complete":
                    break

        assert len(pcm_received) > 0 and len(pcm_received) % 2 == 0
        assert turn_done is not None
        assert "PH-HCC" in turn_done["transcript"]
        assert turn_done["drill_complete"] is False  # Turn 1 of 2-turn downwind drill

        # Explicit finish_drill immediately wraps up with instructor debrief + drill_complete=True
        ws.send_json({"type": "finish_drill"})
        pcm_grade = bytearray()
        grade_done = None
        while True:
            msg = ws.receive()
            if msg.get("bytes") is not None:
                pcm_grade.extend(msg["bytes"])
            elif msg.get("text") is not None:
                grade_done = json.loads(msg["text"])
                if grade_done.get("type") == "turn_complete":
                    break
        assert grade_done is not None and grade_done["drill_complete"] is True
        assert "Drill complete" in grade_done["transcript"]
        reply_id = grade_done["reply_id"]
        pcm_received = pcm_grade

    # Stored transcript renders cleanly as a 48,000-byte 1-bit E-Ink screen
    scr = client.get(f"/api/v1/screen/ptt?reply_id={reply_id}&orientation=portrait", headers=headers)
    assert scr.status_code == 200
    assert len(scr.content) == 48000
    assert scr.headers["X-Audio-Id"] == f"live_{reply_id}"

    # Replay audio is also retrievable via /api/v1/audio/{audio_id}
    aud = client.get(f"/api/v1/audio/live_{reply_id}", headers=headers)
    assert aud.status_code == 200
    assert aud.content == bytes(pcm_received)


def test_live_voice_ws_relays_gemini_live_bidi_protocol_and_resamples_24k_to_16k(tmp_path: Path):
    app = _make_app(tmp_path, gemini_api_key="test-live-key", allow_mock_ai=False)
    sent_to_gemini: list[dict] = []
    tone_24k = generate_tone_pcm16(520.0, 0.20, 24000)

    class _FakeGeminiLiveWs:
        def __init__(self) -> None:
            self._queue: asyncio.Queue[str | None] = asyncio.Queue()

        async def send(self, data: str) -> None:
            payload = json.loads(data)
            sent_to_gemini.append(payload)
            if "setup" in payload:
                await self._queue.put(json.dumps({"setupComplete": {}}))
            elif (payload.get("realtimeInput") or {}).get("activityEnd") is not None:
                await self._queue.put(
                    json.dumps(
                        {
                            "serverContent": {
                                "inputTranscription": {"text": "Lelystad Tower, PH-HCC, downwind 23."},
                                "outputTranscription": {"text": "PH-HCC, Lelystad Tower, roger, report final."},
                                "modelTurn": {
                                    "parts": [
                                        {
                                            "inlineData": {
                                                "mimeType": "audio/pcm;rate=24000",
                                                "data": base64.b64encode(tone_24k).decode("ascii"),
                                            }
                                        }
                                    ]
                                },
                            }
                        }
                    )
                )
                await self._queue.put(json.dumps({"serverContent": {"turnComplete": True}}))

        async def recv(self) -> str:
            item = await self._queue.get()
            if item is None:
                raise RuntimeError("closed")
            return item

        def __aiter__(self):
            return self

        async def __anext__(self) -> str:
            item = await self._queue.get()
            if item is None:
                raise StopAsyncIteration
            return item

    @asynccontextmanager
    async def _fake_connect(url: str, **_kwargs):
        assert "BidiGenerateContent" in url
        assert "key=test-live-key" in url
        fake = _FakeGeminiLiveWs()
        try:
            yield fake
        finally:
            await fake._queue.put(None)

    app.state.live_ws_connect = _fake_connect
    client = TestClient(app)
    headers = {"Authorization": "Bearer secret-tok"}

    with client.websocket_connect(
        "/api/v1/voice/live?mode=rt_drill&drill_id=pan_pan_urgency&token=secret-tok"
    ) as ws:
        ready = ws.receive_json()
        assert ready["type"] == "ready"
        assert ready["model"] == "gemini-3.8-live"

        ws.send_json({"type": "ptt_start"})
        assert ws.receive_json()["type"] == "listening"
        ws.send_bytes(b"\x10\x00" * 1024)
        ws.send_json({"type": "ptt_end"})

        pcm_16k = bytearray()
        done_msg = None
        while True:
            msg = ws.receive()
            if msg.get("bytes") is not None:
                pcm_16k.extend(msg["bytes"])
            elif msg.get("text") is not None:
                done_msg = json.loads(msg["text"])
                if done_msg.get("type") == "turn_complete":
                    break

    # Check exact Gemini Live setup & turn messages
    assert sent_to_gemini[0]["setup"]["model"] == "models/gemini-3.8-live"
    assert sent_to_gemini[0]["setup"]["realtimeInputConfig"]["automaticActivityDetection"]["disabled"] is True
    sys_inst = sent_to_gemini[0]["setup"]["systemInstruction"]["parts"][0]["text"]
    assert "PAN-PAN" in sys_inst
    assert "Papa Hotel Hotel Charlie Charlie" in sys_inst
    assert "ICAO phonetic" in sys_inst
    assert "NEVER change, swap, shorten, or omit the callsign" in sys_inst
    assert "activityStart" in sent_to_gemini[1]["realtimeInput"]
    assert sent_to_gemini[2]["realtimeInput"]["audio"]["mimeType"] == "audio/pcm;rate=16000"
    assert "activityEnd" in sent_to_gemini[3]["realtimeInput"]

    # 24 kHz (0.20s = 9600 B) resampled to 16 kHz (0.20s = ~6400 B)
    assert 6000 <= len(pcm_16k) <= 6800
    assert done_msg is not None
    assert "report final" in done_msg["transcript"]
    assert "downwind 23" in done_msg["input_transcript"]

    scr = client.get(f"/api/v1/screen/ptt?reply_id={done_msg['reply_id']}", headers=headers)
    assert scr.status_code == 200 and len(scr.content) == 48000
