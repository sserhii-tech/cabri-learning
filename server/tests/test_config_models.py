from pathlib import Path
from app.config import Settings
from app.models import ProgressLog, QuizData, QuizQuestion, QuizHistoryItem


def test_settings_defaults_and_env_override(monkeypatch, tmp_path: Path):
    monkeypatch.setenv("DEVICE_TOKEN", "tok-123")
    monkeypatch.setenv("DATA_DIR", str(tmp_path))
    settings = Settings(_env_file=None)
    assert settings.device_token == "tok-123"
    assert settings.github_repo == "yaroslawaalice-W/cabri-g2-coach"
    assert settings.ehle_metar_cache_seconds == 600
    assert settings.data_dir == tmp_path


def test_progress_log_matches_upstream_schema():
    raw = {
        "completed_days": [1, 2, 3, 4, 5],
        "next_day": 6,
        "study_time_cet": "20:00",
        "quiz_history": [{"topic": "Day 4: ETL", "score": "3/4"}],
        "weak_spots_to_drill": ["Power-Off VNE (110 KIAS)"],
    }
    log = ProgressLog.model_validate(raw)
    assert log.next_day == 6
    assert log.quiz_history == [QuizHistoryItem(topic="Day 4: ETL", score="3/4")]


def test_quiz_data_validates_four_options():
    quiz = QuizData(
        topic="Day 6: Approaches",
        questions=[
            QuizQuestion(
                id=1,
                stem="What is Power-Off VNE on the Cabri G2?",
                options={"A": "80 KIAS", "B": "110 KIAS", "C": "130 KIAS", "D": "50 KIAS"},
                correct="B",
                explanation="Power-off VNE is 110 KIAS; best glide is 80 KIAS.",
                concept="Power-Off VNE (110 KIAS)",
            )
        ],
    )
    assert quiz.questions[0].correct == "B"
