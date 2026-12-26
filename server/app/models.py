import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator


Orientation = Literal["portrait", "landscape"]
PixelFormat = Literal["1bit", "4gray"]
PROFILE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}\Z")
SESSION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z")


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
    correct_concepts: list[str] = Field(default_factory=list)
    quiz_id: str | None = None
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
    atis_letter: str = "A"
    atis_phonetic: str = "Alpha"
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


class MsfsTrackPointENU(BaseModel):
    model_config = ConfigDict(extra="ignore")

    t_rel_s: float
    east_m: float
    north_m: float
    skid_agl_ft: float = 0.0
    ias_kt: float = 0.0
    phase: str = "ground"


class MsfsTouchdownEvent(BaseModel):
    model_config = ConfigDict(extra="ignore")

    t_rel_s: float = 0.0
    vertical_speed_fpm: float = 0.0
    groundspeed_kt: float = 0.0
    lateral_speed_kt: float = 0.0
    pitch_deg: float = 0.0
    bank_deg: float = 0.0
    grade: str = "smooth"


class MsfsHoverSegment(BaseModel):
    model_config = ConfigDict(extra="ignore")

    start_s: float = 0.0
    end_s: float = 0.0
    duration_s: float = 0.0
    kind: str = "spot_hover"
    mean_skid_agl_ft: float = 0.0
    std_skid_agl_ft: float = 0.0
    min_skid_agl_ft: float = 0.0
    max_skid_agl_ft: float = 0.0
    mean_drift_radius_m: float = 0.0
    max_drift_radius_m: float = 0.0
    box_ew_m: float = 0.0
    box_ns_m: float = 0.0
    heading_span_deg: float = 0.0
    cyclic_workload_std: float = 0.0
    pedal_workload_std: float = 0.0
    score: int = Field(default=100, ge=0, le=100)


class MsfsEnvelopeSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    nr_min_rpm: float = 0.0
    nr_max_rpm: float = 0.0
    nr_in_green_pct: float = 100.0
    nr_low_events: int = 0
    nr_high_events: int = 0
    vrs_risk_events: int = 0
    vrs_risk_seconds: float = 0.0
    max_map_inhg: float = 0.0
    max_torque_ft_lb: float = 0.0
    max_wind_kt: float = 0.0
    wind_limit_exceeded: bool = False
    autorotation_seconds: float = 0.0
    skid_bounce_count: int = 0


class MsfsEhleSummary(BaseModel):
    model_config = ConfigDict(extra="ignore")

    near_ehle: bool = False
    min_distance_nm: float | None = None
    inferred_rwy: Literal["05", "23", "unknown"] = "unknown"
    south_side_pct: float | None = None
    max_agl_ft: float = 0.0


class MsfsFlightDebrief(BaseModel):
    model_config = ConfigDict(extra="ignore")

    schema_version: str = "1.0"
    session_id: str
    started_at_utc: str
    ended_at_utc: str
    duration_s: float = Field(ge=0.0)
    airborne_s: float = 0.0
    aircraft_title: str = "Cabri G2"
    airport_icao: str | None = None
    overall_score: int = Field(ge=0, le=100)
    phase_seconds: dict[str, float] = Field(default_factory=dict)
    hover_segments: list[MsfsHoverSegment] = Field(default_factory=list)
    touchdowns: list[MsfsTouchdownEvent] = Field(default_factory=list)
    envelope: MsfsEnvelopeSummary = Field(default_factory=MsfsEnvelopeSummary)
    ehle: MsfsEhleSummary = Field(default_factory=MsfsEhleSummary)
    detected_weak_spots: list[str] = Field(default_factory=list)
    coach_prompt_context: str = ""
    track_enu_m: list[MsfsTrackPointENU] = Field(default_factory=list)

    @field_validator("session_id")
    @classmethod
    def validate_session_id(cls, v: str) -> str:
        if not SESSION_ID_RE.fullmatch(v):
            raise ValueError("session_id must match ^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\\Z")
        return v


class MsfsFlightSummary(BaseModel):
    session_id: str
    started_at_utc: str
    ended_at_utc: str
    duration_s: float
    airborne_s: float
    aircraft_title: str
    airport_icao: str | None = None
    overall_score: int
    inferred_rwy: str = "unknown"
    weak_spot_count: int = 0
    touchdown_count: int = 0
    hover_count: int = 0
    mission_id: str | None = None
    mission_verdict: Literal["PASS", "NEEDS WORK"] | None = None
    mission_score: int | None = None


class MissionWaypoint(BaseModel):
    model_config = ConfigDict(extra="ignore")

    code: str
    label: str
    east_m: float
    north_m: float
    radius_m: float = 350.0
    target_agl_ft: float | None = None
    target_ias_kt: float | None = None


class SimWeatherPrescription(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mode: Literal["live", "custom"]
    label: str
    wind_dir_deg: int | None = None
    wind_speed_kt: int = 0
    wind_gust_kt: int | None = None
    temp_c: int = 15
    qnh_hpa: int = 1013
    reason: str = ""
    advisories: list[str] = Field(default_factory=list)


class MissionBrief(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    title: str
    short_title: str
    rwy: Literal["05", "23"]
    circuit_dir: Literal["LH", "RH"]
    syllabus_days: str
    summary: str
    criteria_lines: list[str]
    waypoints: list[MissionWaypoint]
    sim_weather: SimWeatherPrescription | None = None


class MissionCheckResult(BaseModel):
    model_config = ConfigDict(extra="ignore")

    id: str
    category: Literal["waypoints", "speed_alt", "takeoff", "touchdown", "hover", "envelope"]
    label: str
    status: Literal["pass", "warn", "fail"]
    critical: bool = False
    measured: str
    target: str
    weak_spot: str | None = None


class MissionEvaluation(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mission_id: str
    mission_title: str
    rwy: Literal["05", "23"]
    circuit_dir: Literal["LH", "RH"]
    session_id: str
    evaluated_at_utc: str
    score: int = Field(ge=0, le=100)
    verdict: Literal["PASS", "NEEDS WORK"]
    checks: list[MissionCheckResult]
    gates_hit: list[str] = Field(default_factory=list)
    completed_laps: int = 0
    failed_weak_spots: list[str] = Field(default_factory=list)


class MissionSelectRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mission_id: str
    rwy_override: Literal["auto", "05", "23"] | None = None


class MissionState(BaseModel):
    model_config = ConfigDict(extra="ignore")

    armed_mission_id: str | None = None
    rwy_override: Literal["auto", "05", "23"] = "auto"
    evaluations: dict[str, MissionEvaluation] = Field(default_factory=dict)


class MissionCatalogItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    mission: MissionBrief
    is_armed: bool = False
    is_recommended: bool = False
    last_verdict: Literal["PASS", "NEEDS WORK"] | None = None
    last_score: int | None = None
    attempt_count: int = 0
