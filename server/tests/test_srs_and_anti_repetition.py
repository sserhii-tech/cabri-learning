from __future__ import annotations

import json
import random
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.gemini_service import GeminiCoachService, validate_quiz_quality
from app.main import create_app
from app.models import ProgressLog, QuizData, QuizQuestion
from app.srs_store import (
    GRADUATED_MAX_DAYS,
    GRADUATED_MIN_DAYS,
    LONG_TERM_MIN_DAYS,
    SrsStore,
    concepts_match,
    stem_similarity,
)


@pytest.fixture(autouse=True)
def _block_outbound_async_http(monkeypatch: pytest.MonkeyPatch) -> None:
    """Prevent tests from making real outbound HTTP requests via httpx.AsyncClient."""
    original_send = httpx.AsyncClient.send

    async def _guarded_send(self, request: httpx.Request, *args, **kwargs):
        if isinstance(self._transport, httpx.MockTransport):
            return await original_send(self, request, *args, **kwargs)
        raise httpx.ConnectError(f"Blocked outbound request in test: {request.url}")

    monkeypatch.setattr(httpx.AsyncClient, "send", _guarded_send)


def test_srs_backoff_lifecycle_and_non_resurrection(tmp_path: Path):
    rng = random.Random(42)
    store = SrsStore(tmp_path / "profiles" / "alice", rng=rng)
    t0 = datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc)

    # 1. Miss a concept -> active_weak, immediately due
    store.record_quiz_outcome(
        missed=[("BARC backup switch", "What does the BARC BACKUP switch power?")],
        correct=[],
        now=t0,
    )
    plan0 = store.build_quiz_plan(external_weak_spots=["BARC backup switch"], count=10, now=t0)
    assert [t.label for t in plan0.due_targets] == ["BARC backup switch"]
    assert plan0.due_targets[0].previous_stems == ("What does the BARC BACKUP switch power?",)

    # 2. 1st correct answer (using slightly different wording -> fuzzy match!) -> cooling_down, skip next 2 quizzes / 24h
    t1 = t0 + timedelta(minutes=15)
    store.record_quiz_outcome(
        missed=[],
        correct=[("Cabri BARC backup switch", "Which power bus feeds BARC in BACKUP position?")],
        external_weak_spots=["BARC backup switch"],
        now=t1,
    )
    assert concepts_match("BARC backup switch", "Cabri BARC backup switch")
    # Immediately after 1st correct: NOT due (suppressed)
    plan1 = store.build_quiz_plan(external_weak_spots=["BARC backup switch"], count=10, now=t1 + timedelta(hours=1))
    assert plan1.due_targets == ()
    assert "BARC backup switch" in plan1.suppressed_concepts

    # After 24h (or 2 other quizzes): due again for 2nd verification!
    plan_24h = store.build_quiz_plan(
        external_weak_spots=["BARC backup switch"],
        count=10,
        now=t1 + timedelta(hours=25),
    )
    assert len(plan_24h.due_targets) == 1
    assert plan_24h.due_targets[0].status == "cooling_down"
    assert plan_24h.due_targets[0].streak == 1

    # 3. 2nd correct answer -> graduated, snoozed 7-14 days (strictly time-based, NOT brought back by quiz count!)
    t2 = t1 + timedelta(hours=25)
    store.record_quiz_outcome(
        missed=[],
        correct=[("BARC backup switch", "When is the BARC green light illuminated?")],
        external_weak_spots=["BARC backup switch"],
        now=t2,
    )
    # Even after 5 other quizzes and 5 days later, still snoozed AND external weak_spots_to_drill doesn't resurrect it!
    for i in range(5):
        store.record_quiz_outcome(
            missed=[],
            correct=[(f"Other topic {i}", f"Unique question stem number {i} about Cabri systems?")],
            external_weak_spots=["BARC backup switch"],
            now=t2 + timedelta(days=1, hours=i),
        )
    plan_early = store.build_quiz_plan(
        external_weak_spots=["BARC backup switch"],
        count=10,
        now=t2 + timedelta(days=GRADUATED_MIN_DAYS - 1),
    )
    assert plan_early.due_targets == ()

    # After 14 days, it comes back as a spaced-repetition check-in!
    t_checkin = t2 + timedelta(days=GRADUATED_MAX_DAYS + 1)
    plan_due = store.build_quiz_plan(
        external_weak_spots=["BARC backup switch"],
        count=10,
        now=t_checkin,
    )
    assert len(plan_due.due_targets) == 1
    assert plan_due.due_targets[0].status == "graduated"
    assert plan_due.due_targets[0].streak == 2

    # 4. 3rd correct answer -> snoozed 21-30 days
    store.record_quiz_outcome(
        missed=[],
        correct=[("BARC backup switch", "If MASTER is OFF, how do you view NR on BARC?")],
        now=t_checkin,
    )
    plan_mid = store.build_quiz_plan(
        external_weak_spots=["BARC backup switch"],
        count=10,
        now=t_checkin + timedelta(days=LONG_TERM_MIN_DAYS - 1),
    )
    assert plan_mid.due_targets == ()

    # 5. Miss on a later check-in -> resets back to active_weak (streak=0)
    store.record_quiz_outcome(
        missed=[("BARC backup switch", "Missed check-in stem")],
        correct=[],
        now=t_checkin + timedelta(days=35),
    )
    rec = store.load().concepts["barc backup switch"]
    assert rec.streak == 0
    assert rec.status == "active_weak"


def test_srs_caps_weak_spots_per_quiz_and_rotates_across_queue_slots(tmp_path: Path):
    store = SrsStore(tmp_path / "profiles" / "alice")
    eight_weak_spots = [
        "EPM fuel flow modes",
        "BARC NR low horn threshold",
        "Clutch oil pressure light",
        "Plasma ignition direct battery",
        "Translating tendency right cyclic",
        "Ground resonance elastomeric mounts",
        "Vortex ring state recovery",
        "Coriolis effect lead-lag dampers",
    ]

    # Each 10-question quiz slot gets AT MOST 2 due weak spots, and consecutive slots rotate cleanly
    slot0 = store.build_quiz_plan(external_weak_spots=eight_weak_spots, count=10, slot_index=0)
    slot1 = store.build_quiz_plan(external_weak_spots=eight_weak_spots, count=10, slot_index=1)
    slot2 = store.build_quiz_plan(external_weak_spots=eight_weak_spots, count=10, slot_index=2)

    assert len(slot0.due_targets) == 2
    assert len(slot1.due_targets) == 2
    assert len(slot2.due_targets) == 2

    labels0 = {t.label for t in slot0.due_targets}
    labels1 = {t.label for t in slot1.due_targets}
    labels2 = {t.label for t in slot2.due_targets}
    assert labels0.isdisjoint(labels1)
    assert labels1.isdisjoint(labels2)
    # Non-selected due weak spots are placed in suppressed_concepts so Gemini obeys the cap
    assert len(slot0.suppressed_concepts) >= 6


def test_similarity_and_duplicate_quality_gate():
    q_a = QuizQuestion(
        id=1,
        stem="What is the nominal main rotor RPM and Fenestron tail rotor RPM on the Cabri G2?",
        options={"A": "530 / 5148", "B": "530 / 4200", "C": "480 / 5148", "D": "480 / 4200"},
        correct="A",
        explanation="Nominal main rotor is 530 RPM and 7-blade Fenestron is 5148 RPM.",
        concept="Rotor nominal speeds",
    )
    q_dup_concept = q_a.model_copy(
        update={
            "id": 2,
            "stem": "Which transmission ratio drives the main gearbox spiral bevel gears?",
            "concept": "Cabri rotor nominal speeds",
        }
    )
    q_reworded = QuizQuestion(
        id=2,
        stem="During cruise, what turns the 7-blade Fenestron and what is its nominal speed?",
        options={"A": "TGB at 5148 RPM", "B": "MGB at 530 RPM", "C": "Poly-V belt at 2650 RPM", "D": "Governor at 2000 RPM"},
        correct="A",
        explanation="The TGB increases speed (25/11) to drive the 7-blade Fenestron at 5148 RPM.",
        concept="Tail rotor gearbox drive",
    )

    # Rejects intra-quiz duplicate concept
    with pytest.raises(ValueError, match="duplicates concept"):
        validate_quiz_quality(QuizData(topic="Dup", questions=[q_a, q_dup_concept]), check_duplicates=True)

    # Rejects near-verbatim stem from recent history
    near_copy = "What is the nominal main rotor RPM and Fenestron rotor RPM of the Cabri G2?"
    assert stem_similarity(q_a.stem, near_copy) >= 0.65
    with pytest.raises(ValueError, match="too similar"):
        validate_quiz_quality(
            QuizData(topic="Repeat", questions=[q_a]),
            check_duplicates=True,
            recent_stems=[near_copy],
        )

    # Accepts genuinely different wording / angle
    assert stem_similarity(q_reworded.stem, near_copy) < 0.65
    validate_quiz_quality(
        QuizData(topic="Fresh", questions=[q_reworded]),
        check_duplicates=True,
        recent_stems=[near_copy],
    )


@pytest.mark.asyncio
async def test_gemini_quiz_applies_srs_filter_2x2_rules_and_retries_verbatim_stem(tmp_path: Path):
    store = SrsStore(tmp_path / "profiles" / "alice")
    prior_stem = "What happens to the Cabri G2 clutch actuator when electrical power is lost in flight?"
    store.record_quiz_outcome(
        missed=[("Clutch electrical loss", prior_stem)],
        correct=[("Already Mastered Topic", "Old mastered stem about something else completely?")],
        now=datetime(2026, 12, 26, 12, 0, tzinfo=timezone.utc),
    )
    srs_plan = store.build_quiz_plan(
        external_weak_spots=["Clutch electrical loss", "Already Mastered Topic"],
        count=10,
        now=datetime(2026, 12, 26, 12, 5, tzinfo=timezone.utc),
    )

    attempts = 0
    captured: list[dict] = []

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        body = json.loads(request.content.decode("utf-8"))
        captured.append(body)
        if attempts == 1:
            # Attempt 1 repeats the prior stem nearly verbatim -> must be rejected by similarity gate!
            q = QuizData(
                topic="Attempt 1",
                questions=[
                    QuizQuestion(
                        id=1,
                        stem="What happens to the Cabri G2 clutch actuator if electrical power is lost in flight?",
                        options={"A": "Freezes", "B": "Disengages", "C": "Over-tensions", "D": "Cuts fuel"},
                        correct="A",
                        explanation="On electrical loss the clutch actuator freezes in its current position.",
                        concept="Clutch electrical loss",
                    )
                ],
            )
        else:
            # Attempt 2 tests the same concept from a fresh cockpit scenario angle -> accepted!
            q = QuizData(
                topic="Attempt 2",
                questions=[
                    QuizQuestion(
                        id=1,
                        stem="Mid-cruise you pull the Pump/Clutch breaker after an electrical smell; does the poly-V belt stay engaged?",
                        options={
                            "A": "Yes, the oil actuator freezes in position",
                            "B": "No, the gas spring immediately declutches",
                            "C": "No, the freewheeling unit disconnects",
                            "D": "Yes, only while above 594 NR",
                        },
                        correct="A",
                        explanation="Loss of electrical power freezes the 4-way distributor so the belt remains safely tensioned.",
                        concept="Clutch electrical loss",
                    )
                ],
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": f"<quiz_json>{q.model_dump_json()}</quiz_json>"}]}}]},
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(_handler)) as http_client:
        svc = GeminiCoachService(
            api_key="test-key",
            model="gemini-4-hydrogen",
            tts_model="tts-test",
            allow_mock=False,
            client=http_client,
        )
        progress = ProgressLog(
            next_day=21,
            weak_spots_to_drill=["Clutch electrical loss", "Already Mastered Topic"],
        )
        quiz = await svc.generate_quiz(progress, "BASE", count=10, srs_plan=srs_plan)

    assert attempts == 2
    assert quiz.topic == "Attempt 2"
    sys_txt = captured[0]["systemInstruction"]["parts"][0]["text"]
    usr_txt = captured[0]["contents"][0]["parts"][0]["text"]
    # Filtered system JSON only exposes the due target, NOT the cooling-down concept
    assert "Clutch electrical loss" in sys_txt
    assert '"Already Mastered Topic"' not in sys_txt
    # Prompt includes anti-shortcut 2x2 rule, prior stem ban, and suppressed concept
    assert "2x2 paired-distractor matrix" in usr_txt
    assert "PRIOR STEM (DO NOT reuse this wording" in usr_txt
    assert prior_stem in usr_txt
    assert "Already Mastered Topic" in usr_txt


def test_api_quiz_submit_infers_correct_concepts_without_quiz_id_and_resets_cleanly(tmp_path: Path):
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
        prefetch_enabled=False,
    )
    app = create_app(settings)
    client = TestClient(app)
    headers = {"Authorization": "Bearer secret-tok"}

    # 1. Generate a 4-question quiz (server remembers its questions/concepts)
    gen = client.post("/api/v1/quiz/generate", json={"count": 4}, headers=headers)
    assert gen.status_code == 200
    gdata = gen.json()
    topic = gdata["topic"]
    missed_concept = gdata["questions"][0]["concept"]

    # 2. Submit WITHOUT quiz_id or correct_concepts (exact legacy ESP32 firmware payload!)
    sub = client.post(
        "/api/v1/quiz/submit",
        json={"topic": topic, "score": "3/4", "missed_concepts": [missed_concept]},
        headers=headers,
    )
    assert sub.status_code == 200
    srs_summary = sub.json()["srs"]
    assert srs_summary["quizzes_completed"] == 1
    assert srs_summary["active_weak"] == 1       # The 1 missed question
    assert srs_summary["cooling_down"] == 3      # The 3 other questions inferred as correct!
    assert srs_summary["recent_questions"] == 4  # All 4 stems recorded

    # 3. Health exposes SRS summary
    health = client.get("/api/v1/health", headers=headers).json()
    assert health["srs"]["active_weak"] == 1
    assert health["srs"]["cooling_down"] == 3

    # 4. Resetting profile clears SRS state cleanly
    pid = health["active_profile_id"]
    rst = client.post(f"/api/v1/profiles/{pid}/reset", headers=headers)
    assert rst.status_code == 200
    health2 = client.get("/api/v1/health", headers=headers).json()
    assert health2["srs"]["quizzes_completed"] == 0
    assert health2["srs"]["recent_questions"] == 0
