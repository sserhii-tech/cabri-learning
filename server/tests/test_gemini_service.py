import base64
import json
import httpx
import pytest
from pydantic import ValidationError
from app.models import ProgressLog
from app.gemini_service import (
    extract_quiz_json,
    paginate_markdown,
    resample_pcm16_mono,
    generate_tone_pcm16,
    GeminiCoachService,
)


def test_extract_quiz_json_parses_tagged_payload():
    text = """Here is your quiz!
<quiz_json>
{
  "topic": "Day 6: Crosswind & Approaches",
  "questions": [
    {
      "id": 1,
      "stem": "Lowering collective on the Cabri G2 requires which pedal?",
      "options": {"A": "Right pedal", "B": "Left pedal", "C": "No pedal", "D": "Full aft cyclic"},
      "correct": "B",
      "explanation": "Clockwise main rotor means lowering collective requires left pedal.",
      "concept": "Pedal direction on power reduction"
    }
  ]
}
</quiz_json>
"""
    quiz = extract_quiz_json(text)
    assert quiz.topic == "Day 6: Crosswind & Approaches"
    assert quiz.questions[0].correct == "B"


def test_extract_quiz_json_handles_fenced_and_rejects_invalid():
    fenced = """```json
{
  "topic": "EHLE Circuit",
  "questions": [
    {
      "id": 1,
      "stem": "Active circuit for RWY 05 at EHLE?",
      "options": {"A": "Right-Hand", "B": "Left-Hand", "C": "Overhead", "D": "North-side"},
      "correct": "B",
      "explanation": "RWY 05 is Left-Hand south-side circuit.",
      "concept": "EHLE RWY 05 circuit"
    }
  ]
}
```"""
    quiz = extract_quiz_json(fenced)
    assert quiz.questions[0].correct == "B"

    with pytest.raises(ValidationError):
        extract_quiz_json('{"topic": "Broken", "questions": []}')


def test_extract_quiz_json_handles_fences_inside_tags():
    text = """Here you go:
<quiz_json>
```json
{
  "topic": "Day 7: Hover",
  "questions": [
    {
      "id": 1,
      "stem": "Hover pedal on collective UP?",
      "options": {"A": "Left", "B": "Right", "C": "None", "D": "Aft"},
      "correct": "B",
      "explanation": "Clockwise main rotor requires right pedal on collective up.",
      "concept": "Pedal direction on power increase"
    }
  ]
}
```
</quiz_json>
"""
    quiz = extract_quiz_json(text)
    assert quiz.topic == "Day 7: Hover"
    assert quiz.questions[0].correct == "B"


def test_extract_parts_and_text_guard_safety_null_content():
    assert GeminiCoachService._extract_parts({"candidates": [{"content": None, "finishReason": "SAFETY"}]}) == []
    assert GeminiCoachService._extract_text({"candidates": [{"content": None, "finishReason": "SAFETY"}]}) == ""
    assert GeminiCoachService._extract_parts({"candidates": [{"content": {"parts": None}}]}) == []
    assert GeminiCoachService._extract_parts({"candidates": [None]}) == []


async def test_call_gemini_sends_api_key_in_header_not_query():
    captured: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        captured.append(request)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "# Day 6\nStudy."}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(api_key="super-secret-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=client)
        lesson = await svc.generate_lesson(ProgressLog(next_day=6), "instructions")

    assert lesson.day == 6
    assert len(captured) == 1
    req = captured[0]
    assert req.headers.get("x-goog-api-key") == "super-secret-key"
    assert "key=" not in str(req.url)


def test_paginate_markdown_splits_long_text_cleanly():
    md = "\n\n".join(f"## Section {i}\n" + ("Cabri G2 hover drill text. " * 15) for i in range(4))
    pages = paginate_markdown(md, max_chars=500)
    assert len(pages) >= 3
    assert all(len(p) > 0 for p in pages)
    assert paginate_markdown("   ") == ["No content."]


def test_resample_pcm16_24k_to_16k():
    # 24000 samples (1.0 s at 24kHz) -> 16000 samples (32000 bytes at 16kHz)
    pcm_24k = b"\x00\x10" * 24000
    pcm_16k = resample_pcm16_mono(pcm_24k, src_rate=24000, dst_rate=16000)
    assert len(pcm_16k) == 32000


def test_generate_tone_pcm16_exact_byte_length():
    tone = generate_tone_pcm16(freq_hz=660.0, duration_s=0.25, sample_rate=16000)
    assert len(tone) == 8000  # 0.25 * 16000 samples * 2 bytes


async def test_generate_quiz_retries_once_on_malformed_json():
    attempts = 0
    valid_payload = json.dumps({
        "topic": "Day 6 Check",
        "questions": [{
            "id": 1,
            "stem": "EHLE Tower frequency?",
            "options": {"A": "120.730", "B": "123.680", "C": "135.180", "D": "121.500"},
            "correct": "C",
            "explanation": "EHLE Tower is 135.180 MHz.",
            "concept": "EHLE frequencies",
        }],
    })

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        text = "oops bad json" if attempts == 1 else f"<quiz_json>{valid_payload}</quiz_json>"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=client)
        quiz = await svc.generate_quiz(ProgressLog(next_day=6), "instructions", count=4)

    assert attempts == 2
    assert quiz.questions[0].correct == "C"


async def test_generate_quiz_raises_after_second_malformed_response():
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "not json"}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=client)
        with pytest.raises(ValueError, match="invalid quiz JSON"):
            await svc.generate_quiz(ProgressLog(next_day=6), "instructions", count=4)

    assert attempts == 2


async def test_voice_ptt_and_tts_resample_over_http():
    seen_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen_models.append(request.url.path)
        body = json.loads(request.content)
        if "tts-test" in request.url.path:
            pcm_24k = b"\x00\x08" * 2400
            return httpx.Response(200, json={
                "candidates": [{"content": {"parts": [{
                    "inlineData": {
                        "mimeType": "audio/L16;rate=24000",
                        "data": base64.b64encode(pcm_24k).decode("ascii"),
                    }
                }]}}]
            })
        parts = body["contents"][0]["parts"]
        assert parts[1]["inlineData"]["mimeType"] == "audio/wav"
        return httpx.Response(200, json={
            "candidates": [{"content": {"parts": [{"text": "## Readback\nRoger PH-G2, join RH downwind RWY 23."}]}}]
        })

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=client)
        reply, pages = await svc.answer_voice_ptt(b"RIFF\x00\x00\x00\x00WAVE", "rt_drill", ProgressLog(next_day=6), "instructions")
        pcm_16k = await svc.synthesize_pcm16(reply)

    assert "RWY 23" in reply
    assert len(pages) == 1
    assert len(pcm_16k) == 3200  # 2400 samples @ 24kHz -> 1600 samples @ 16kHz -> 3200 bytes
    assert len(seen_models) == 2


async def test_mock_mode_works_without_api_key():
    svc = GeminiCoachService(api_key="", model="gemini-test", tts_model="tts-test", allow_mock=True)
    lesson = await svc.generate_lesson(ProgressLog(next_day=6), "instructions")
    quiz = await svc.generate_quiz(ProgressLog(next_day=6), "instructions", count=4)
    reply, pages = await svc.answer_voice_ptt(b"RIFF....", "rt_drill", ProgressLog(next_day=6), "instructions")
    pcm = await svc.synthesize_pcm16("Lelystad Information")

    assert lesson.day == 6 and len(lesson.pages) >= 1
    assert len(quiz.questions) == 4
    assert "EHLE" in reply and len(pages) >= 1
    assert len(pcm) > 0 and len(pcm) % 2 == 0


async def test_tts_decodes_wav_container_and_falls_back_on_timeout():
    import io
    import wave

    # Build a valid 24 kHz mono 16-bit WAV container (matching gemini-3.8-flash-tts output)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(24000)
        wf.writeframes(b"\x01\x04" * 2400)
    wav_bytes = buf.getvalue()

    attempted_models: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempted_models.append(request.url.path)
        if "gemini-2.5-flash-preview-tts" in request.url.path:
            raise httpx.ReadTimeout("simulated preview TTS stall")
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/wav",
                                        "data": base64.b64encode(wav_bytes).decode("ascii"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            tts_model="gemini-2.5-flash-preview-tts",
            allow_mock=False,
            client=client,
        )
        pcm_16k = await svc.synthesize_pcm16("Lelystad Tower, PH-HCC, radio check.")

    assert len(attempted_models) == 2
    assert "gemini-2.5-flash-preview-tts" in attempted_models[0]
    assert "gemini-3.8-flash-tts" in attempted_models[1]
    assert len(pcm_16k) == 3200  # 2400 samples @ 24kHz -> 1600 samples @ 16kHz -> 3200 bytes


@pytest.mark.asyncio
async def test_tts_sends_clean_verbatim_text_without_meta_prompt():
    captured_texts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured_texts.append(body["contents"][0]["parts"][0]["text"])
        raw_24k = b"\x00\x00" * 2400
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "inlineData": {
                                        "mimeType": "audio/L16;rate=24000",
                                        "data": base64.b64encode(raw_24k).decode("ascii"),
                                    }
                                }
                            ]
                        }
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            tts_model="gemini-3.8-flash-tts",
            allow_mock=False,
            client=client,
        )
        await svc.synthesize_pcm16("## Coach Debrief\n- **Cleared** for takeoff runway 23, PH-HCC.")

    assert len(captured_texts) == 1
    assert "read aloud" not in captured_texts[0].lower()
    assert "atc controller" not in captured_texts[0].lower()
    assert (
        captured_texts[0]
        == "Coach Debrief Cleared for takeoff runway 23, Papa Hotel Hotel Charlie Charlie."
    )


