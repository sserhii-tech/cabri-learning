import hashlib
import json
from pathlib import Path
import pytest
from app.ehle_weather import parse_ehle_metar
from app.models import LessonData, ProgressLog, QuizData, QuizQuestion
from app.offline_packer import OfflinePacker
from app.renderer import EinkRenderer


def _make_quiz(topic: str = "Offline Drill", correct: str = "B") -> QuizData:
    return QuizData(
        topic=topic,
        questions=[
            QuizQuestion(
                id=1,
                stem="NR green arc?",
                options={"A": "400", "B": "515-540", "C": "600", "D": "300"},
                correct=correct,
                explanation="515-540 RPM.",
                concept="NR arc",
            )
        ],
    )


def test_offline_packer_builds_hashed_assets_and_two_quizzes(tmp_path: Path):
    packer = OfflinePacker(tmp_path / "offline", EinkRenderer())
    assert packer.get_manifest() is None

    progress = ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6, weak_spots_to_drill=["Spot 1"])
    weather = parse_ehle_metar("EHLE 291325Z 23010KT 9999 FEW030 14/07 Q1016")
    lesson = LessonData(day=6, title="Day 6", markdown="Page 1\n\nPage 2", pages=["Page 1", "Page 2"])
    q = _make_quiz()

    manifest = packer.build_bundle(progress, weather, lesson, [q, q])
    names = {a.name for a in manifest.assets}
    assert "ehle_circuit.epd" in names
    assert "cabri_limits.epd" in names
    assert "cabri_flows.epd" in names
    assert "weak_spots.epd" in names
    assert "idle_dashboard.epd" in names
    assert "ehle_atis.epd" in names
    assert "lesson_p0.epd" in names and "lesson_p1.epd" in names
    assert "lesson_meta.json" in names
    assert "quiz_0.json" in names and "quiz_0_q0.epd" in names and "quiz_0_e0.epd" in names
    assert "quiz_1.json" in names and "quiz_1_q0.epd" in names and "quiz_1_e0.epd" in names

    meta = json.loads(packer.get_asset_bytes("quiz_0.json").decode("utf-8"))
    assert meta["id"] == "offline_0"
    assert meta["topic"] == "Offline Drill"
    assert meta["questions"][0]["correct"] == "B"
    assert len(packer.get_asset_bytes("ehle_circuit.epd")) == 96000
    assert len(packer.get_asset_bytes("idle_dashboard.epd")) == 96000
    assert len(packer.get_asset_bytes("quiz_0_q0.epd")) == 48000
    assert len(packer.get_asset_bytes("quiz_0_e0.epd")) == 48000

    with pytest.raises(FileNotFoundError):
        packer.get_asset_bytes("../secrets.txt")


def test_offline_packer_hashes_manifest_persistence_and_caps_quizzes(tmp_path: Path):
    packer = OfflinePacker(tmp_path / "offline", EinkRenderer())
    progress = ProgressLog(completed_days=[1], next_day=2)
    weather = parse_ehle_metar("EHLE 291325Z 05012KT 9999 FEW030 14/07 Q1016")
    lesson = LessonData(day=2, title="Day 2", markdown="Only page", pages=["Only page"])
    quizzes = [_make_quiz("Q0", "A"), _make_quiz("Q1", "B"), _make_quiz("Q2", "C")]

    manifest = packer.build_bundle(progress, weather, lesson, quizzes)
    names = {a.name for a in manifest.assets}
    assert "quiz_0.json" in names
    assert "quiz_1.json" in names
    assert "quiz_2.json" not in names

    # Verify every asset's sha256 and byte length match disk bytes
    for entry in manifest.assets:
        raw = packer.get_asset_bytes(entry.name)
        assert len(raw) == entry.bytes
        assert hashlib.sha256(raw).hexdigest() == entry.sha256

    # Verify deterministic 12-char version hash and persisted manifest reload
    expected_version = hashlib.sha256(
        "".join(f"{e.name}:{e.sha256}" for e in manifest.assets).encode("utf-8")
    ).hexdigest()[:12]
    assert manifest.version == expected_version
    assert len(manifest.version) == 12

    loaded = packer.get_manifest()
    assert loaded is not None
    assert loaded == manifest

    # Safety checks on get_asset_bytes
    for bad_name in ["../secrets.txt", "sub/quiz_0.json", "QUIZ_0.json", "missing_asset.epd", "quiz_0.json\n"]:
        with pytest.raises(FileNotFoundError):
            packer.get_asset_bytes(bad_name)
