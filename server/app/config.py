from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    device_token: str = "dev-token"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_fast_model: str = "gemini-3.8-flash"
    gemini_live_model: str = "gemini-3.8-live"
    gemini_live_voice: str = "Puck"
    gemini_tts_model: str = "gemini-3.8-flash-tts"
    github_repo: str = "yaroslawaalice-W/cabri-g2-coach"
    github_token: str = ""
    github_pull_cache_seconds: int = 120
    ehle_metar_cache_seconds: int = 600
    data_dir: Path = Path("./data")
    port: int = 8742
    allow_mock_ai: bool = True
    prefetch_enabled: bool = True
    prefetch_lesson_count: int = 3
    prefetch_quiz_count: int = 5
    prefetch_quiz_questions: int = 10
    prefetch_morning_hour: int = 6
    prefetch_rt_audio: bool = True
    study_focus_mode: str = "poh_s1_s7_aero"


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
