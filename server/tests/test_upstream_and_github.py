import base64
import json
from pathlib import Path
import httpx
import pytest
from app.models import ProgressLog, QuizHistoryItem
from app.upstream_sync import parse_data_js, UpstreamSyncService
from app.github_sync import merge_progress, GithubSyncService


SAMPLE_DATA_JS = r"""
window.CABRI_DATA = {
  DEFAULT_PROGRESS: {
    completed_days: [1, 2, 3],
    next_day: 4,
    study_time_cet: "20:00",
    quiz_history: [
      { topic: "Day 3: Hover Taxi", score: "4/4" }
    ],
    weak_spots_to_drill: [
      "Power-Off VNE (110 KIAS)"
    ]
  },

  SKILL_INSTRUCTIONS: `# Cabri G2 Coach
Use \`next_day\` carefully.`
};
"""


def test_parse_data_js_extracts_progress_and_instructions():
    progress, instructions = parse_data_js(SAMPLE_DATA_JS)
    assert progress.completed_days == [1, 2, 3]
    assert progress.next_day == 4
    assert progress.weak_spots_to_drill == ["Power-Off VNE (110 KIAS)"]
    assert "# Cabri G2 Coach" in instructions
    assert "`next_day`" in instructions


def test_merge_progress_unions_days_and_dedupes_quizzes():
    remote = ProgressLog(
        completed_days=[1, 2, 3, 4, 5],
        next_day=6,
        quiz_history=[QuizHistoryItem(topic="Day 5", score="20/20")],
        weak_spots_to_drill=["Spot A", "Spot B"],
    )
    local = ProgressLog(
        completed_days=[1, 2, 3, 4, 5, 6],
        next_day=7,
        quiz_history=[
            QuizHistoryItem(topic="Day 5", score="20/20"),
            QuizHistoryItem(topic="Day 6", score="9/10"),
        ],
        weak_spots_to_drill=["Spot B", "Spot C"],
    )
    merged = merge_progress(local, remote)
    assert merged.completed_days == [1, 2, 3, 4, 5, 6]
    assert merged.next_day == 7
    assert len(merged.quiz_history) == 2
    assert merged.weak_spots_to_drill == ["Spot A", "Spot B", "Spot C"]


async def test_github_sync_pull_merge_push(tmp_path: Path):
    remote_progress = {
        "completed_days": [1, 2, 3, 4, 5],
        "next_day": 6,
        "study_time_cet": "20:00",
        "quiz_history": [{"topic": "Day 5", "score": "19/20"}],
        "weak_spots_to_drill": ["Spot A"],
    }
    encoded = base64.b64encode(json.dumps(remote_progress).encode()).decode()
    pushed_bodies = []

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"sha": "abc123", "content": encoded})
        if request.method == "PUT":
            pushed_bodies.append(json.loads(request.content))
            return httpx.Response(200, json={"content": {"sha": "def456"}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GithubSyncService("owner/repo", "tok", tmp_path, client=client)
        local_update = ProgressLog(
            completed_days=[6],
            next_day=7,
            quiz_history=[QuizHistoryItem(topic="Day 6", score="10/10")],
            weak_spots_to_drill=["Spot B"],
        )
        merged, synced = await svc.push_progress(local_update)

    assert synced is True
    assert merged.completed_days == [1, 2, 3, 4, 5, 6]
    assert merged.next_day == 7
    assert pushed_bodies[0]["sha"] == "abc123"
    decoded_push = json.loads(base64.b64decode(pushed_bodies[0]["content"]).decode())
    assert decoded_push["completed_days"] == [1, 2, 3, 4, 5, 6]


async def test_upstream_sync_falls_back_to_cache_on_network_error(tmp_path: Path):
    cache_file = tmp_path / "upstream_data.js"
    cache_file.write_text(SAMPLE_DATA_JS, encoding="utf-8")

    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default()

    assert progress.next_day == 4
    assert "Cabri G2 Coach" in instructions
