import base64
import json
from pathlib import Path
import httpx
import pytest
from app.models import ProgressLog, QuizHistoryItem
from app.upstream_sync import FALLBACK_INSTRUCTIONS, parse_data_js, UpstreamSyncService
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


def test_merge_progress_retains_newest_weak_spots_when_exceeding_cap():
    remote_spots = [f"Remote {i}" for i in range(1, 13)]
    remote = ProgressLog(completed_days=[1, 2], next_day=3, weak_spots_to_drill=remote_spots)
    local = ProgressLog(completed_days=[1, 2], next_day=3, weak_spots_to_drill=["New Miss 1", "New Miss 2"])

    merged = merge_progress(local, remote)
    assert len(merged.weak_spots_to_drill) == 12
    assert merged.weak_spots_to_drill[-2:] == ["New Miss 1", "New Miss 2"]
    assert "Remote 1" not in merged.weak_spots_to_drill
    assert "Remote 2" not in merged.weak_spots_to_drill
    assert merged.weak_spots_to_drill[0] == "Remote 3"

    # Re-missing an older remote spot refreshes it to the tail instead of letting it be evicted
    local_remiss = ProgressLog(completed_days=[1, 2], next_day=3, weak_spots_to_drill=["Remote 1", "New Miss 3"])
    merged2 = merge_progress(local_remiss, remote)
    assert len(merged2.weak_spots_to_drill) == 12
    assert merged2.weak_spots_to_drill[-2:] == ["Remote 1", "New Miss 3"]
    assert "Remote 2" not in merged2.weak_spots_to_drill
    assert merged2.weak_spots_to_drill[0] == "Remote 3"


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
    calls = 0

    def fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default(force_refresh=True)

    assert calls == 1
    assert progress.next_day == 4
    assert "Cabri G2 Coach" in instructions


async def test_upstream_sync_fetches_live_and_caches(tmp_path: Path):
    calls = 0

    def ok_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        return httpx.Response(200, text=SAMPLE_DATA_JS)

    async with httpx.AsyncClient(transport=httpx.MockTransport(ok_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default()

    assert calls == 1
    assert progress.completed_days == [1, 2, 3]
    assert progress.next_day == 4
    assert "# Cabri G2 Coach" in instructions
    assert svc.cache_file.exists()
    assert svc.cache_file.read_text(encoding="utf-8") == SAMPLE_DATA_JS


async def test_upstream_sync_zero_cache_network_error_returns_fallback(tmp_path: Path):
    calls = 0

    def fail_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default()

    assert calls == 1
    assert progress.completed_days == [1, 2, 3, 4, 5]
    assert progress.next_day == 6
    assert instructions == FALLBACK_INSTRUCTIONS


async def test_upstream_sync_corrupt_disk_cache_falls_back_to_default(tmp_path: Path):
    cache_file = tmp_path / "upstream_data.js"
    cache_file.write_text("<html>not valid data.js</html>", encoding="utf-8")

    def fail_handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(fail_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default(force_refresh=False)

    assert progress.completed_days == [1, 2, 3, 4, 5]
    assert progress.next_day == 6
    assert instructions == FALLBACK_INSTRUCTIONS


async def test_upstream_sync_unparseable_live_fetch_preserves_valid_disk_cache(tmp_path: Path):
    cache_file = tmp_path / "upstream_data.js"
    cache_file.write_text(SAMPLE_DATA_JS, encoding="utf-8")

    def bad_live_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(200, text="corrupted live response")

    async with httpx.AsyncClient(transport=httpx.MockTransport(bad_live_handler)) as client:
        svc = UpstreamSyncService("owner/repo", tmp_path, client=client)
        progress, instructions = await svc.get_instructions_and_default(force_refresh=True)

    assert progress.next_day == 4
    assert "# Cabri G2 Coach" in instructions
    assert cache_file.read_text(encoding="utf-8") == SAMPLE_DATA_JS


async def test_github_sync_pull_progress_merges_and_saves_local(tmp_path: Path):
    local_initial = ProgressLog(
        completed_days=[1, 6],
        next_day=7,
        quiz_history=[QuizHistoryItem(topic="Day 6", score="9/10")],
        weak_spots_to_drill=["Spot Local"],
    )
    remote_progress = {
        "completed_days": [1, 2, 3, 4, 5],
        "next_day": 6,
        "study_time_cet": "20:00",
        "quiz_history": [{"topic": "Day 5", "score": "19/20"}],
        "weak_spots_to_drill": ["Spot Remote"],
    }
    encoded = base64.b64encode(json.dumps(remote_progress).encode()).decode()

    def handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"sha": "abc123", "content": encoded})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GithubSyncService("owner/repo", "tok", tmp_path, client=client)
        svc.save_local(local_initial)
        merged = await svc.pull_progress(ProgressLog())

    assert merged.completed_days == [1, 2, 3, 4, 5, 6]
    assert merged.next_day == 7
    assert merged.weak_spots_to_drill == ["Spot Remote", "Spot Local"]
    assert len(merged.quiz_history) == 2
    saved = ProgressLog.model_validate_json(svc.local_file.read_text(encoding="utf-8"))
    assert saved == merged


async def test_github_sync_push_without_token_saves_local_only(tmp_path: Path):
    methods: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        methods.append(request.method)
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GithubSyncService("owner/repo", "", tmp_path, client=client)
        local_update = ProgressLog(
            completed_days=[1, 2],
            next_day=3,
            quiz_history=[QuizHistoryItem(topic="Day 2", score="5/5")],
            weak_spots_to_drill=["Spot A"],
        )
        merged, synced = await svc.push_progress(local_update)

    assert synced is False
    assert "PUT" not in methods
    assert merged.completed_days == [1, 2]
    assert merged.next_day == 3
    saved = ProgressLog.model_validate_json(svc.local_file.read_text(encoding="utf-8"))
    assert saved == merged


async def test_github_sync_ttl_cache_avoids_redundant_gets_and_updates_on_push(tmp_path: Path):
    remote_progress = {
        "completed_days": [1, 2, 3],
        "next_day": 4,
        "study_time_cet": "20:00",
        "quiz_history": [],
        "weak_spots_to_drill": ["Hover drift"],
    }
    encoded = base64.b64encode(json.dumps(remote_progress).encode()).decode()
    get_calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal get_calls
        if request.method == "GET":
            get_calls += 1
            return httpx.Response(200, json={"sha": "sha1", "content": encoded})
        if request.method == "PUT":
            return httpx.Response(200, json={"content": {"sha": "sha2"}})
        return httpx.Response(404)

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GithubSyncService("owner/repo", "tok", tmp_path, client=client, cache_seconds=120)
        p1 = await svc.pull_progress(ProgressLog())
        p2 = await svc.pull_progress(ProgressLog())
        p3 = await svc.pull_progress(ProgressLog())
        assert p1 == p2 == p3
        assert get_calls == 1  # Served from TTL cache on calls 2 & 3

        # force_refresh bypasses cache
        await svc.pull_progress(ProgressLog(), force_refresh=True)
        assert get_calls == 2

        # push_progress updates cached progress immediately so next pull returns new state without extra GET
        merged, synced = await svc.push_progress(ProgressLog(completed_days=[1, 2, 3, 4], next_day=5))
        assert synced is True
        assert merged.next_day == 5
        calls_after_push = get_calls
        p4 = await svc.pull_progress(ProgressLog())
        assert p4.next_day == 5
        assert get_calls == calls_after_push

