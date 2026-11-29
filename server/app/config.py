from functools import lru_cache
from pathlib import Path
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    device_token: str = "dev-token"
    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_tts_model: str = "gemini-2.5-flash-preview-tts"
    github_repo: str = "yaroslawaalice-W/cabri-g2-coach"
    github_token: str = ""
    ehle_metar_cache_seconds: int = 600
    data_dir: Path = Path("./data")
    port: int = 8742
    allow_mock_ai: bool = True


@lru_cache
def get_settings() -> Settings:
    settings = Settings()
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    return settings
