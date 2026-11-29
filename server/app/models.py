import re
from typing import Literal
from pydantic import BaseModel, Field, field_validator


Orientation = Literal["portrait", "landscape"]
PixelFormat = Literal["1bit", "4gray"]
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")


class QuizHistoryItem(BaseModel):
    topic: str
    score: str


class ProgressLog(BaseModel):
    completed_days: list[int] = Field(default_factory=list)
    next_day: int = 1
    study_time_cet: str = "20:00"
    quiz_history: list[QuizHistoryItem] = Field(default_factory=list)
    weak_spots_to_drill: list[str] = Field(default_factory=list)


class QuizQuestion(BaseModel):
    id: int
    stem: str
    options: dict[Literal["A", "B", "C", "D"], str]
    correct: Literal["A", "B", "C", "D"]
    explanation: str
    concept: str

    @field_validator("options")
    @classmethod
    def must_have_all_four_options(cls, v: dict[str, str]) -> dict[str, str]:
        if set(v.keys()) != {"A", "B", "C", "D"}:
            raise ValueError("options must contain exact keys A, B, C, D")
        return v


class QuizData(BaseModel):
    topic: str
    questions: list[QuizQuestion] = Field(min_length=1)


class LessonData(BaseModel):
    day: int
    title: str
    markdown: str
    pages: list[str] = Field(default_factory=list)


class QuizGenerateRequest(BaseModel):
    count: Literal[4, 10, 20] = 10


class QuizSubmitRequest(BaseModel):
    topic: str
    score: str
    missed_concepts: list[str] = Field(default_factory=list)
    offline_id: str | None = None


class LessonPrepareRequest(BaseModel):
    force_refresh: bool = False


class LessonCompleteRequest(BaseModel):
    day: int = Field(ge=1, le=37)


class EhleWeather(BaseModel):
    station: str = "EHLE"
    metar_raw: str
    observed_utc: str
    wind_dir_deg: int | None
    wind_speed_kt: int
    wind_gust_kt: int | None = None
    active_rwy: Literal["05", "23"]
    circuit_dir: Literal["LH", "RH"]
    headwind_kt: float
    crosswind_kt: float
    crosswind_from: Literal["L", "R", "CALM"]
    hover_wind_warning: bool
    qnh_hpa: int
    temp_c: int
    dewpoint_c: int
    density_altitude_ft: int
    visibility_str: str
    clouds_str: str
    atis_script: str
    cached: bool = False


class OfflineAssetEntry(BaseModel):
    name: str
    sha256: str
    bytes: int


class OfflineManifest(BaseModel):
    version: str
    generated_at_utc: str
    assets: list[OfflineAssetEntry]


class ProfileConfig(BaseModel):
    id: str
    display_name: str
    sync_github: bool = False
    github_repo: str = ""
    github_path: str = "progress_log.json"

    @field_validator("id")
    @classmethod
    def validate_profile_id(cls, v: str) -> str:
        norm = v.strip().lower()
        if not PROFILE_ID_RE.fullmatch(norm):
            raise ValueError("profile id must match [a-z0-9][a-z0-9_-]{0,31}")
        return norm


class ProfileCreateRequest(ProfileConfig):
    pass


class ProfileSummary(ProfileConfig):
    next_day: int = 1
    completed_count: int = 0
    active: bool = False
