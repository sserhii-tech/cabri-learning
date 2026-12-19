from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.ehle_weather import parse_ehle_metar
from app.gemini_service import GeminiCoachService
from app.main import create_app
from app.models import LessonData, ProgressLog, QuizData, QuizQuestion
from app.prefetch_store import PrefetchStore, StaticAudioCache
from app.rt_drills import get_rt_drill


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    original_send = httpx.AsyncClient.send

    async def _guarded_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await original_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)


def _sample_quiz(topic: str, count: int = 10, concept_prefix: str = "Concept") -> QuizData:
    qs = [
        QuizQuestion(
            id=i + 1,
            stem=f"{topic} Q{i + 1}?",
            options={"A": "Opt A", "B": "Opt B", "C": "Opt C", "D": "Opt D"},
            correct="B",
            explanation="Because B is right.",
            concept=f"{concept_prefix} {i + 1}",
        )
        for i in range(count)
    ]
    return QuizData(topic=topic, questions=qs)


def _make_client(tmp_path: Path, **overrides) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        gemini_model="gemini-4-hydrogen",
        gemini_fast_model="gemini-3.8-flash",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
        **overrides,
    )
    app = create_app(settings)
    return TestClient(app), {"Authorization": "Bearer secret-tok"}


def test_prefetch_store_lessons_quiz_queue_and_isolation(tmp_path: Path):
    store_a = PrefetchStore(tmp_path / "profiles" / "alice")
    store_b = PrefetchStore(tmp_path / "profiles" / "sandbox")

    # Lesson save, read, prune
    for d in (4, 5, 6, 7):
        store_a.save_lesson(LessonData(day=d, title=f"Day {d}", markdown=f"# Day {d}", pages=[f"Day {d}"]))
    assert [r.lesson.day for r in store_a.list_lesson_records()] == [4, 5, 6, 7]
    store_a.prune_lessons(min_day=5, max_day=7)
    assert [r.lesson.day for r in store_a.list_lesson_records()] == [5, 6, 7]
    assert store_b.get_lesson(5) is None  # Profile isolation

    # Quiz queue: fresh preferred over stale, stale still returned if no fresh available
    r1 = store_a.append_quiz(_sample_quiz("Q1", 10, "Old"), count=10, context_sig="sig1")
    r2 = store_a.append_quiz(_sample_quiz("Q2", 10, "Old2"), count=10, context_sig="sig1")
    assert store_a.mark_quizzes_stale() == 2
    assert store_a.replace_quiz_slot(r2.slot_id, _sample_quiz("Q2-Fresh", 10, "New"), count=10, context_sig="sig2")

    popped_first = store_a.pop_quiz(10)
    assert popped_first is not None and popped_first.topic == "Q2-Fresh"
    popped_second = store_a.pop_quiz(10)
    assert popped_second is not None and popped_second.topic == "Q1"
    assert store_a.pop_quiz(10) is None
    assert r1.slot_id != r2.slot_id


def test_static_audio_cache_persists_and_prunes(tmp_path: Path):
    cache = StaticAudioCache(tmp_path / "audio_cache", max_files=2)
    cache.put("rt_ex_one", b"\x01\x02\x03\x04")
    cache.put("rt_ex_two", b"\x05\x06\x07\x08")
    assert cache.has("rt_ex_one")
    assert cache.get("rt_ex_two") == b"\x05\x06\x07\x08"

    # Re-instantiate to verify disk persistence
    cache2 = StaticAudioCache(tmp_path / "audio_cache", max_files=2)
    assert cache2.get("rt_ex_one") == b"\x01\x02\x03\x04"

    # Third file triggers LRU prune to max_files=2
    cache2.put("rt_ex_three", b"\x09\x0a")
    assert len(list((tmp_path / "audio_cache").glob("*.pcm"))) == 2


def test_prefetch_warm_instant_lessons_adaptive_quiz_queue_and_restart_persistence(tmp_path: Path):
    client, headers = _make_client(tmp_path, prefetch_lesson_count=3, prefetch_quiz_count=5, prefetch_quiz_questions=10)

    # 1. Warm up profile synchronously (3 lessons + 5x10 quizzes + ATIS & 11 RT example audio clips)
    warm = client.post("/api/v1/prefetch/warm?sync=true&include_audio=true", headers=headers)
    assert warm.status_code == 200
    wdata = warm.json()
    assert wdata["ok"] is True
    assert wdata["lessons_generated"] == 3
    assert wdata["quizzes_generated"] == 5
    assert wdata["audio_generated"] == 12  # 1 ATIS + 11 RT drill examples
    assert wdata["status"]["ready_lessons"] == 3
    assert wdata["status"]["queued_quizzes"] == 5
    assert wdata["status"]["fresh_quizzes"] == 5
    assert wdata["status"]["stale_quizzes"] == 0

    # Health exposes prefetch status & fast_model
    health = client.get("/api/v1/health", headers=headers).json()
    assert health["prefetch"]["ready_lessons"] == 3
    assert health["prefetch"]["queued_quizzes"] == 5
    assert health["prefetch"]["fast_model"] == "gemini-3.8-flash"

    # 2. Simulate container restart with a brand-new FastAPI app pointing at the same data_dir
    client2, headers2 = _make_client(tmp_path, prefetch_lesson_count=3, prefetch_quiz_count=5, prefetch_quiz_questions=10)

    # Lesson prepare hits persistent disk cache immediately
    lp = client2.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers2)
    assert lp.status_code == 200
    assert lp.json()["cached"] is True
    cur_day = lp.json()["day"]

    # Completing current lesson -> next day is ALREADY pre-generated on disk!
    done = client2.post("/api/v1/lesson/complete", json={"day": cur_day}, headers=headers2)
    assert done.status_code == 200
    lp_next = client2.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers2)
    assert lp_next.status_code == 200
    assert lp_next.json()["day"] == cur_day + 1
    assert lp_next.json()["cached"] is True

    # Quiz generate pops from the 5-quiz queue instantly (cached=True)
    qz1 = client2.post("/api/v1/quiz/generate", json={"count": 10}, headers=headers2)
    assert qz1.status_code == 200
    assert qz1.json()["cached"] is True
    assert qz1.json()["question_count"] == 10

    # Submitting quiz 1 marks remaining 4 queued quizzes stale for adaptive refresh
    sub = client2.post(
        "/api/v1/quiz/submit",
        json={"topic": qz1.json()["topic"], "score": "7/10", "missed_concepts": ["Hover taxi tailwind"]},
        headers=headers2,
    )
    assert sub.status_code == 200
    health_after_sub = client2.get("/api/v1/health", headers=headers2).json()
    assert health_after_sub["prefetch"]["queued_quizzes"] == 4
    assert health_after_sub["prefetch"]["stale_quizzes"] == 4

    # Even before background refresh completes, starting Quiz 2 is STILL instant (zero wait!)
    qz2 = client2.post("/api/v1/quiz/generate", json={"count": 10}, headers=headers2)
    assert qz2.status_code == 200
    assert qz2.json()["cached"] is True

    # Running warm refresh tops back up to 5 quizzes AND refreshes the 3 remaining stale slots
    warm2 = client2.post("/api/v1/prefetch/warm?sync=true&include_audio=false", headers=headers2)
    assert warm2.status_code == 200
    w2 = warm2.json()
    assert w2["quizzes_generated"] == 2  # refilled 3 -> 5
    assert w2["quizzes_refreshed"] == 3  # updated the 3 stale slots with new weak spots
    assert w2["status"]["queued_quizzes"] == 5
    assert w2["status"]["fresh_quizzes"] == 5
    assert w2["status"]["stale_quizzes"] == 0

    # Pre-cached RT example audio is served directly from disk after restart
    ex = client2.post("/api/v1/rt_drills/0/example_audio", headers=headers2)
    assert ex.status_code == 200
    pcm = client2.get(f"/api/v1/audio/{ex.json()['audio_id']}", headers=headers2)
    assert pcm.status_code == 200 and len(pcm.content) > 0


@pytest.mark.asyncio
async def test_gemini_uses_fast_model_and_lean_prompt_for_rt_and_primary_for_quizzes():
    captured: list[tuple[str, dict]] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append((str(request.url), body))
        if "quiz me:" in body["contents"][0]["parts"][0]["text"]:
            qjson = _sample_quiz("Day 6 Drill", count=2).model_dump_json()
            reply = f"<quiz_json>{qjson}</quiz_json>"
        else:
            reply = "PH-HCC, Lelystad Tower, roger.\n\n## Coaching Tips\n- Crisp call!"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": reply}]}}]})

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as http_client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            fast_model="gemini-3.8-flash",
            tts_model="gemini-2.5-flash-preview-tts",
            allow_mock=False,
            client=http_client,
        )
        wx = parse_ehle_metar("EHLE 131225Z 24011KT 9999 FEW030 10/04 Q1018")
        stage = get_rt_drill("downwind_report", wx)

        # 1. Interactive RT Drill -> uses fast_model + lean system prompt (no giant instructions blob)
        await svc.answer_voice_ptt(
            b"RIFF0000WAVE",
            "rt_drill",
            ProgressLog(),
            "HUGE_SYLLABUS_INSTRUCTIONS_SENTINEL",
            weather=wx,
            rt_drill=stage,
        )
        rt_url, rt_body = captured[-1]
        assert "/models/gemini-3.8-flash:generateContent" in rt_url
        assert "maxOutputTokens" not in rt_body.get("generationConfig", {})
        assert rt_body["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "LOW"
        assert "HUGE_SYLLABUS_INSTRUCTIONS_SENTINEL" not in rt_body["systemInstruction"]["parts"][0]["text"]
        assert "Lelystad Airport (EHLE)" in rt_body["systemInstruction"]["parts"][0]["text"]

        # 2. Interactive Coach PTT -> also uses fast_model with LOW thinking and no cramped token cap
        await svc.answer_voice_ptt(
            b"RIFF0000WAVE",
            "coach",
            ProgressLog(),
            "HUGE_SYLLABUS_INSTRUCTIONS_SENTINEL",
            weather=wx,
        )
        coach_url, coach_body = captured[-1]
        assert "/models/gemini-3.8-flash:generateContent" in coach_url
        assert "maxOutputTokens" not in coach_body.get("generationConfig", {})
        assert coach_body["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "LOW"

        # 3. Background Quiz generation -> uses primary high-quality model + diversity avoid_concepts
        await svc.generate_quiz(
            ProgressLog(),
            "HUGE_SYLLABUS_INSTRUCTIONS_SENTINEL",
            count=2,
            weather=wx,
            avoid_concepts=["ETL blowback", "Cabri NR green arc"],
        )
        qz_url, qz_body = captured[-1]
        assert "/models/gemini-4-hydrogen:generateContent" in qz_url
        assert "ETL blowback" in qz_body["contents"][0]["parts"][0]["text"]


def test_tts_pcm_endpoint_caches_on_disk_and_warm_coach(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        device_token="coach-tts-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
        prefetch_enabled=False,
    )
    app = create_app(settings)
    client = TestClient(app)
    headers = {"Authorization": "Bearer coach-tts-tok"}

    r1 = client.get("/api/v1/tts/pcm?text=Vortex+ring+state!+Forward+cyclic!", headers=headers)
    assert r1.status_code == 200
    assert r1.headers["X-Cache"] == "MISS"
    assert len(r1.content) > 0 and len(r1.content) % 2 == 0

    # Normalized case/whitespace hits the exact same cached audio clip
    r2 = client.get("/api/v1/tts/pcm?text=vortex+ring+state!++forward+cyclic!", headers=headers)
    assert r2.status_code == 200
    assert r2.headers["X-Cache"] == "HIT"
    assert r2.content == r1.content

    # Warm endpoint accepts request cleanly
    w = client.post("/api/v1/tts/warm_coach", headers=headers)
    assert w.status_code == 200 and w.json()["ok"] is True

