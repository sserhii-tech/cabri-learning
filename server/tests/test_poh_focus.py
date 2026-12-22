from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.gemini_service import GeminiCoachService, extract_quiz_json, validate_quiz_quality
from app.main import create_app
from app.models import LessonData, ProgressLog, QuizData, QuizQuestion
from app.poh_focus import (
    ACTIVE_FOCUS_VERSION,
    CABRI_POH_S1_S7_AND_AERO_REFERENCE,
    FOCUS_TRACKS,
    build_lesson_focus_directive,
    build_quiz_focus_directive,
    resolve_focus_version,
    select_focus_track,
)
from app.prefetch_store import PrefetchStore, compute_context_signature


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    original_send = httpx.AsyncClient.send

    async def _guarded_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await original_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)


def test_poh_reference_contains_authoritative_cabri_s1_s7_facts_and_aero_rotation():
    # Exact Cabri G2 Flight Manual (J40-001 Issue 10/10.1) Section 1 & Section 7 specifications
    for needle in (
        "8.05 m",
        "7.20 m",
        "530 RPM",
        "5148 RPM",
        "0.855/1",
        "11/47",
        "25/11",
        "O360-J2A",
        "145 hp",
        "160 hp",
        "170 L",
        "1.5 L",
        ">3.6 bar",
        "12 V 25 Ah",
        "Plasma",
        "BARC",
        "EPM",
        "594",
        "466",
        "12 L",
        "stroking seats",
        "ground resonance",
    ):
        assert needle in CABRI_POH_S1_S7_AND_AERO_REFERENCE, f"Missing POH fact: {needle}"

    # Consecutive days cycle cleanly through all 6 POH Sec 1/7 + Aerodynamics tracks
    seen_indices = [select_focus_track(day).index for day in range(1, len(FOCUS_TRACKS) + 1)]
    assert seen_indices == list(range(len(FOCUS_TRACKS)))
    assert select_focus_track(1 + len(FOCUS_TRACKS)).index == 0

    assert resolve_focus_version("poh_s1_s7_aero") == ACTIVE_FOCUS_VERSION
    assert resolve_focus_version("off") == "none"
    assert build_lesson_focus_directive(1, "off") == ""
    assert build_quiz_focus_directive(1, 10, "off") == ""


@pytest.mark.asyncio
async def test_gemini_injects_poh_s1_s7_aero_focus_with_dilution_and_respects_off_mode():
    captured: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        user_txt = body["contents"][0]["parts"][0]["text"]
        if "quiz me:" in user_txt:
            q = QuizData(
                topic="POH & Aero Mix",
                questions=[
                    QuizQuestion(
                        id=1,
                        stem="What is the Cabri G2 nominal main rotor RPM?",
                        options={"A": "480", "B": "530", "C": "5148", "D": "2650"},
                        correct="B",
                        explanation="Nominal main rotor speed is 530 RPM (POH Sec 1).",
                        concept="Cabri G2 main rotor RPM",
                    )
                ],
            )
            text = f"<quiz_json>{q.model_dump_json()}</quiz_json>"
        else:
            text = "# Day 21: POH Sec 7 & Aerodynamics\nStudy content."
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        # Active focus mode
        svc_on = GeminiCoachService(
            api_key="test-key",
            model="gemini-test",
            tts_model="tts-test",
            allow_mock=False,
            client=http_client,
            study_focus_mode="poh_s1_s7_aero",
        )
        await svc_on.generate_lesson(ProgressLog(next_day=21), "BASE_INSTRUCTIONS")
        lesson_body = captured[-1]
        sys_txt = lesson_body["systemInstruction"]["parts"][0]["text"]
        usr_txt = lesson_body["contents"][0]["parts"][0]["text"]
        assert "Flight School Priority Focus" in sys_txt
        assert "O360-J2A" in sys_txt
        assert "60% Priority Focus / 40% Diluted" in usr_txt
        assert "POH Sec" in usr_txt

        await svc_on.generate_quiz(ProgressLog(next_day=21), "BASE_INSTRUCTIONS", count=10)
        quiz_body = captured[-1]
        quiz_usr = quiz_body["contents"][0]["parts"][0]["text"]
        assert "6 of 10 questions on Flight School Priority, 4 of 10 diluted" in quiz_usr
        assert "Helicopter Aerodynamics & Physics" in quiz_usr

        # Disabled focus mode
        svc_off = GeminiCoachService(
            api_key="test-key",
            model="gemini-test",
            tts_model="tts-test",
            allow_mock=False,
            client=http_client,
            study_focus_mode="off",
        )
        await svc_off.generate_lesson(ProgressLog(next_day=21), "BASE_INSTRUCTIONS")
        off_body = captured[-1]
        assert "Flight School Priority Focus" not in off_body["systemInstruction"]["parts"][0]["text"]
        assert off_body["contents"][0]["parts"][0]["text"] == "new day"


def test_outdated_focus_cache_is_invalidated_and_regenerated_on_upgrade(tmp_path: Path):
    # Context signature changes when focus version changes
    prog = ProgressLog(next_day=20)
    assert compute_context_signature(prog, focus_version="none") != compute_context_signature(
        prog, focus_version=ACTIVE_FOCUS_VERSION
    )

    # Simulate legacy cached lessons & quiz queue saved BEFORE POH Sec 1/7 focus existed (focus_version="")
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
        prefetch_lesson_count=2,
        prefetch_quiz_count=2,
        prefetch_quiz_questions=10,
        study_focus_mode="poh_s1_s7_aero",
    )
    app = create_app(settings)
    client = TestClient(app)
    headers = {"Authorization": "Bearer secret-tok"}

    health = client.get("/api/v1/health", headers=headers).json()
    active_profile = health["active_profile_id"]
    cur_day = health["next_day"]
    assert health["prefetch"]["study_focus"] == ACTIVE_FOCUS_VERSION

    store = PrefetchStore(tmp_path / "profiles" / active_profile)
    store.save_lesson(
        LessonData(day=cur_day, title="Legacy Pre-Focus Lesson", markdown="# Old", pages=["Old"]),
        context_sig="old_sig",
        stale=False,
        focus_version="",
    )
    legacy_quiz = QuizData(
        topic="Legacy Quiz",
        questions=[
            QuizQuestion(
                id=i + 1,
                stem=f"Legacy Q{i + 1}?",
                options={"A": "A", "B": "B", "C": "C", "D": "D"},
                correct="A",
                explanation="Legacy",
                concept=f"Legacy {i + 1}",
            )
            for i in range(10)
        ],
    )
    store.append_quiz(legacy_quiz, count=10, context_sig="old_sig", focus_version="")

    # 1. lesson/prepare detects outdated focus_version and regenerates immediately (cached=False)
    prep = client.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers)
    assert prep.status_code == 200
    assert prep.json()["cached"] is False
    updated_rec = store.get_lesson_record(cur_day)
    assert updated_rec is not None and updated_rec.focus_version == ACTIVE_FOCUS_VERSION

    # 2. Background warm marks legacy queued quiz stale and refreshes it with the active focus_version
    warm = client.post("/api/v1/prefetch/warm?sync=true&include_audio=false", headers=headers)
    assert warm.status_code == 200
    wdata = warm.json()
    assert wdata["quizzes_refreshed"] == 1
    assert wdata["status"]["stale_quizzes"] == 0
    for item in store.load_quiz_queue().items:
        assert item.focus_version == ACTIVE_FOCUS_VERSION


@pytest.mark.asyncio
async def test_quiz_rejects_chain_of_thought_leakage_and_uses_high_thinking():
    leaked = QuizData(
        topic="CW Rotor Yaw",
        questions=[
            QuizQuestion(
                id=1,
                stem="On engine failure in hover in a Cabri G2, which way does the nose yaw?",
                options={"A": "Right", "B": "Left", "C": "No yaw", "D": "Pitches down"},
                correct="B",
                explanation="Wait: no, Fenestron thrust yaws the nose RIGHT! WAIT A SECOND! Let's check this carefully.",
                concept="Hovering autorotation yaw",
            )
        ],
    )
    clean = QuizData(
        topic="CW Rotor Yaw",
        questions=[
            QuizQuestion(
                id=1,
                stem="On engine failure in hover in a Cabri G2, which way does the nose yaw?",
                options={"A": "Right (apply left pedal)", "B": "Left (apply right pedal)", "C": "No yaw", "D": "Nose up"},
                correct="A",
                explanation=(
                    "The Cabri G2 main rotor spins clockwise, so engine torque pulls the nose left and you hold right pedal. "
                    "When the engine quits, torque vanishes while Fenestron thrust pulls the nose right, requiring left pedal."
                ),
                concept="Hovering autorotation yaw",
            )
        ],
    )
    with pytest.raises(ValueError, match="leaked reasoning"):
        validate_quiz_quality(leaked)

    too_long = clean.model_copy(
        update={
            "questions": [
                clean.questions[0].model_copy(update={"explanation": "Word " * 120}),
            ]
        }
    )
    with pytest.raises(ValueError, match="too long"):
        validate_quiz_quality(too_long)

    # Gemini retry catches CoT leakage on attempt 1 and succeeds on attempt 2, with HIGH thinking enabled
    attempts = 0
    seen_bodies: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        seen_bodies.append(json.loads(request.content.decode("utf-8")))
        payload = leaked if attempts == 1 else clean
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": f"<quiz_json>{payload.model_dump_json()}</quiz_json>"}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            tts_model="tts-test",
            allow_mock=False,
            client=http_client,
        )
        got = await svc.generate_quiz(ProgressLog(next_day=21), "BASE", count=1)

    assert attempts == 2
    assert got.questions[0].correct == "A"
    assert seen_bodies[0]["generationConfig"]["thinkingConfig"]["thinkingLevel"] == "HIGH"


def test_prefetch_pop_quiz_drops_corrupted_and_skips_outdated_focus(tmp_path: Path):
    store = PrefetchStore(tmp_path / "profiles" / "alice")
    leaked = QuizData(
        topic="Corrupted",
        questions=[
            QuizQuestion(
                id=1,
                stem="Q1?",
                options={"A": "A", "B": "B", "C": "C", "D": "D"},
                correct="A",
                explanation="WAIT A SECOND! Let's verify 100% from physics.",
                concept="Bad",
            )
        ],
    )
    outdated = QuizData(
        topic="Old v1",
        questions=[
            QuizQuestion(
                id=1,
                stem="Q1?",
                options={"A": "A", "B": "B", "C": "C", "D": "D"},
                correct="A",
                explanation="Concise valid explanation.",
                concept="Old",
            )
        ],
    )
    fresh = QuizData(
        topic="Fresh v2",
        questions=[
            QuizQuestion(
                id=1,
                stem="Q1?",
                options={"A": "A", "B": "B", "C": "C", "D": "D"},
                correct="A",
                explanation="Concise valid explanation.",
                concept="Fresh",
            )
        ],
    )
    store.append_quiz(leaked, count=1, focus_version=ACTIVE_FOCUS_VERSION)
    store.append_quiz(outdated, count=1, focus_version="poh_s1_s7_aero_v1")
    store.append_quiz(fresh, count=1, focus_version=ACTIVE_FOCUS_VERSION)

    popped = store.pop_quiz(1, expected_focus_version=ACTIVE_FOCUS_VERSION)
    assert popped is not None and popped.topic == "Fresh v2"
    # Corrupted quiz was purged and outdated v1 quiz is not returned for active v2 focus
    assert store.pop_quiz(1, expected_focus_version=ACTIVE_FOCUS_VERSION) is None
