# Phase 1: Synology Docker Bridge (`cabri-bridge`) & Interactive Hardware Emulator Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build the Synology-ready Python FastAPI backend (`server/`) and a pixel-accurate browser Hardware Emulator (`/emulator`) so every e-ink screen, A/B/C/D quiz, PTT voice/audio flow, live EHLE ATIS card, and offline kneeboard bundle can be tested and polished on PC before the ESP32-S3 hardware arrives.

**Architecture:** `cabri-bridge` is a lightweight Python 3.12 FastAPI service using pure Pillow for deterministic 1-bit (`48,000` B) and 2-bit 4-gray (`96,000` B) e-ink bitmap rendering, `httpx` for async Gemini/GitHub/AviationWeather API calls, and a filesystem cache under `/data` for offline bundle packing. The built-in `/emulator` web page decodes the exact `.epd` binary protocol over HTTP, simulates `S1–S4`, `HOME` (with 90° rotation), `EC11` rotation/press, the glowing `DFR0991` RGB PTT button (real PC mic WAV upload + 16 kHz PCM speaker playback), and an `Online / Offline` flight-bag toggle.

**Tech Stack:** Python 3.12 (`uv`), FastAPI, Uvicorn, `httpx`, Pillow, Pydantic v2, `pydantic-settings`, `pytest`, Docker (`python:3.12-slim`).

## Global Constraints

- **Display Geometry:** Waveshare 7.5" V2 B&W physical panel is `800 × 480` pixels; Portrait (`480 × 800`) is rotated 90° CCW internally into the panel's `800 × 480` frame buffer.
- **Exact Frame Byte Sizes:** 1-bit packed `.epd` = `48,000` bytes (`800 * 480 / 8`, MSB first, `1 = white`, `0 = black`); 2-bit 4-gray packed `.epd` = `96,000` bytes (`800 * 480 / 4`, 2 bits per pixel MSB first: `00=black, 01=dark gray, 10=light gray, 11=white`).
- **Audio Format:** PTT uploads are `audio/wav` (16 kHz, 16-bit signed PCM, mono); audio downloads from `/api/v1/audio/{audio_id}` are raw `16,000 Hz`, 16-bit little-endian signed mono PCM (`application/octet-stream`).
- **Upstream Compatibility:** Must preserve exact `progress_log.json` schema (`completed_days`, `next_day`, `study_time_cet`, `quiz_history`, `weak_spots_to_drill`) of `yaroslawaalice-W/cabri-g2-coach` via safe pull-merge-push.
- **Aviation Constants (EHLE / Cabri G2):** EHLE frequencies `120.730` ATIS / `123.680` Delivery / `135.180` Tower; elevation `-13 ft` AMSL; `RWY 05` (052°) = Left-Hand south-side circuit, `RWY 23` (232°) = Right-Hand south-side circuit; NR power-on green arc `515–540 RPM`; Power-On VNE `130 KIAS`, Power-Off VNE `110 KIAS`, Best Glide `80 KIAS`, Max Hover Wind `35 kt`.
- **Rendering Dependency Limit:** Pure Pillow only (no Chromium/Playwright, no native `libcairo2`) so `uv run pytest` works identically on Windows and Synology Linux Docker.
- **Security:** `GEMINI_API_KEY` and `GITHUB_TOKEN` live strictly in `.env` on the server; `/api/v1/*` requires `Authorization: Bearer <DEVICE_TOKEN>`.
- **Development Runner:** All Python commands run from `server/` using `uv run ...`.

---

## File Structure Overview

- `.gitignore` — Ignores `.env`, `.venv`, `__pycache__`, `.pytest_cache`, `server/data/`, and editor artifacts.
- `server/pyproject.toml` — `uv` project definition & dependencies.
- `server/.env.example` — Documented environment template for local dev and Synology Docker.
- `server/Dockerfile` & `server/docker-compose.yml` — Synology deployment container with DejaVu fonts and persistent `/data` volume.
- `server/app/config.py` — `Settings` loaded from `.env`.
- `server/app/models.py` — Shared Pydantic data models (`ProgressLog`, `QuizData`, `EhleWeather`, `OfflineManifest`, etc.).
- `server/app/upstream_sync.py` — Fetches and safely parses `data.js` from `yaroslawaalice-W/cabri-g2-coach` without JS execution.
- `server/app/github_sync.py` — Conflict-safe pull-merge-push for `progress_log.json`.
- `server/app/ehle_weather.py` — Live AviationWeather.gov METAR/TAF parser, active RWY 05/23 selection, wind/crosswind/DA math, and spoken ATIS script builder.
- `server/app/gemini_service.py` — Gemini API client for lessons, validated `<quiz_json>` quizzes (with retry), PTT voice Q&A/RT drill, and 16 kHz mono PCM TTS synthesis.
- `server/app/epd_pack.py` — Deterministic pack/unpack between Pillow `Image` and `48,000` B / `96,000` B `.epd` buffers with Portrait/Landscape rotation.
- `server/app/renderer.py` — Crisp e-ink UI & aviation diagram renderer (Home, Lesson pages, Quiz Question/Explanation, PTT Reply, EHLE Circuit Map, EHLE Live ATIS, Cabri Limits, Cabri Flows, Weak Spots, Desk Idle).
- `server/app/offline_packer.py` — Builds versioned SHA-256 offline bundle (diagrams, lesson pages, weak spots, idle card, and 2× 10Q pre-rendered quizzes).
- `server/app/main.py` — FastAPI routes (`/api/v1/*`, `/debug/preview/*`, `/emulator`), auth dependency, and in-memory/disk state wiring.
- `server/app/static/emulator.html` — Self-contained interactive Hardware Emulator (decodes raw `.epd` bytes onto HTML5 Canvas, simulates all hardware buttons, rotary knob, 90° orientation flip, glowing RGB PTT mic capture + PCM speaker playback, e-ink flash timings, and Offline toggle).

---

### Task 1: Project Scaffold, Config & Core Data Models

**Files:**
- Create: `.gitignore`
- Create: `server/pyproject.toml`
- Create: `server/.env.example`
- Create: `server/app/__init__.py`
- Create: `server/app/config.py`
- Create: `server/app/models.py`
- Test: `server/tests/test_config_models.py`

**Interfaces:**
- Produces:
  - `Settings` (`app.config.Settings`, `get_settings() -> Settings`) with fields `device_token`, `gemini_api_key`, `gemini_model`, `gemini_tts_model`, `github_repo`, `github_token`, `ehle_metar_cache_seconds`, `data_dir`, `port`, `allow_mock_ai`.
  - `QuizHistoryItem`, `ProgressLog`, `QuizQuestion`, `QuizData`, `QuizSubmitRequest`, `LessonCompleteRequest`, `EhleWeather`, `OfflineAssetEntry`, `OfflineManifest` in `app.models`.

- [ ] **Step 1: Create `.gitignore`, `server/pyproject.toml`, `server/.env.example`, and `server/app/__init__.py`**

Write `.gitignore`:
```gitignore
.env
server/.env
server/data/
.venv/
server/.venv/
__pycache__/
*.pyc
.pytest_cache/
*.egg-info/
```

Write `server/pyproject.toml`:
```toml
[project]
name = "cabri-bridge"
version = "0.1.0"
description = "Synology Docker bridge and emulator for Cabri G2 E-Ink Flight Coach"
requires-python = ">=3.12"
dependencies = [
    "fastapi>=0.115.0",
    "uvicorn[standard]>=0.32.0",
    "httpx>=0.28.0",
    "pillow>=11.0.0",
    "pydantic>=2.10.0",
    "pydantic-settings>=2.6.0",
]

[dependency-groups]
dev = [
    "pytest>=8.3.0",
    "pytest-asyncio>=0.24.0",
]

[tool.pytest.ini_options]
pythonpath = ["."]
asyncio_mode = "auto"
```

Write `server/.env.example`:
```ini
DEVICE_TOKEN=change-me-32-byte-secret
GEMINI_API_KEY=
GEMINI_MODEL=gemini-4-hydrogen
GEMINI_TTS_MODEL=gemini-2.5-flash-preview-tts
GITHUB_REPO=yaroslawaalice-W/cabri-g2-coach
GITHUB_TOKEN=
EHLE_METAR_CACHE_SECONDS=600
DATA_DIR=./data
PORT=8742
ALLOW_MOCK_AI=true
```

Write empty `server/app/__init__.py`.

- [ ] **Step 2: Write the failing test `server/tests/test_config_models.py`**

```python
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
```

- [ ] **Step 3: Run test to verify it fails**

Run (from `server/`): `uv run pytest tests/test_config_models.py -v`
Expected: FAIL with `ModuleNotFoundError: No module named 'app.config'`

- [ ] **Step 4: Implement `server/app/config.py` and `server/app/models.py`**

Write `server/app/config.py`:
```python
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
```

Write `server/app/models.py`:
```python
from typing import Literal
from pydantic import BaseModel, Field, field_validator


Orientation = Literal["portrait", "landscape"]
PixelFormat = Literal["1bit", "4gray"]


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
```

- [ ] **Step 5: Run tests to verify they pass**

Run (from `server/`): `uv run pytest tests/test_config_models.py -v`
Expected: PASS (3 passed)

- [ ] **Step 6: Commit**

```bash
git add .gitignore server/pyproject.toml server/.env.example server/app/__init__.py server/app/config.py server/app/models.py server/tests/test_config_models.py
git commit -m "feat(server): scaffold uv project, settings, and core data models"
```

---

### Task 2: Upstream `data.js` Parser & Safe 2-Way GitHub Sync

**Files:**
- Create: `server/app/upstream_sync.py`
- Create: `server/app/github_sync.py`
- Test: `server/tests/test_upstream_and_github.py`

**Interfaces:**
- Consumes: `ProgressLog`, `QuizHistoryItem` from `app.models`.
- Produces:
  - `parse_data_js(raw_js: str) -> tuple[ProgressLog, str]` (returns `(default_progress, skill_instructions)`).
  - `UpstreamSyncService(repo: str, cache_dir: Path, client: httpx.AsyncClient | None = None)` with `async get_instructions_and_default() -> tuple[ProgressLog, str]`.
  - `merge_progress(local: ProgressLog, remote: ProgressLog) -> ProgressLog` (pure conflict-free merge).
  - `GithubSyncService(repo: str, token: str, cache_dir: Path, client: httpx.AsyncClient | None = None)` with `async pull_progress(fallback: ProgressLog) -> ProgressLog` and `async push_progress(local_update: ProgressLog) -> tuple[ProgressLog, bool]`.

- [ ] **Step 1: Write the failing tests `server/tests/test_upstream_and_github.py`**

```python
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
```

- [ ] **Step 2: Run tests to verify they fail**

Run (from `server/`): `uv run pytest tests/test_upstream_and_github.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/upstream_sync.py` and `server/app/github_sync.py`**

Write `server/app/upstream_sync.py`:
```python
import json
import re
from pathlib import Path
import httpx
from app.models import ProgressLog

FALLBACK_INSTRUCTIONS = """# Cabri G2 Flight Prep & MSFS Training Coach
Prepare a PPL(H) student flying the Guimbal Cabri G2 at Lelystad Airport (EHLE).
Clockwise main rotor: collective UP -> RIGHT pedal; collective DOWN -> LEFT pedal.
EHLE freqs: ATIS 120.730, Delivery 123.680, Tower 135.180. Elevation -13 ft AMSL.
RWY 05 = Left-Hand south-side circuit; RWY 23 = Right-Hand south-side circuit.
NR power-on green arc 515-540 RPM; VY 50 KIAS; Best Glide 80 KIAS; Power-Off VNE 110 KIAS; Power-On VNE 130 KIAS; Max hover wind 35 kt.
"""


def _js_object_to_json(obj_text: str) -> str:
    # Quote bare JS object keys like `completed_days:` -> `"completed_days":`
    quoted = re.sub(r'([{\[,]\s*)([A-Za-z_][A-Za-z0-9_]*)\s*:', r'\1"\2":', obj_text)
    # Remove trailing commas before } or ]
    return re.sub(r',\s*([}\]])', r'\1', quoted)


def parse_data_js(raw_js: str) -> tuple[ProgressLog, str]:
    prog_match = re.search(
        r'DEFAULT_PROGRESS\s*:\s*(\{.*?\})\s*,\s*SKILL_INSTRUCTIONS\s*:',
        raw_js,
        flags=re.DOTALL,
    )
    if not prog_match:
        raise ValueError("Could not locate DEFAULT_PROGRESS in data.js")
    progress_dict = json.loads(_js_object_to_json(prog_match.group(1)))
    progress = ProgressLog.model_validate(progress_dict)

    inst_match = re.search(
        r'SKILL_INSTRUCTIONS\s*:\s*`((?:\\.|[^`])*)`',
        raw_js,
        flags=re.DOTALL,
    )
    if not inst_match:
        raise ValueError("Could not locate SKILL_INSTRUCTIONS in data.js")
    instructions = inst_match.group(1).replace("\\`", "`").replace("\\$", "$")
    return progress, instructions


class UpstreamSyncService:
    def __init__(self, repo: str, cache_dir: Path, client: httpx.AsyncClient | None = None):
        self.repo = repo
        self.cache_file = cache_dir / "upstream_data.js"
        self._client = client

    async def get_instructions_and_default(self, force_refresh: bool = False) -> tuple[ProgressLog, str]:
        url = f"https://raw.githubusercontent.com/{self.repo}/main/data.js"
        raw_js: str | None = None
        if force_refresh or not self.cache_file.exists():
            try:
                if self._client is not None:
                    resp = await self._client.get(url, timeout=10.0)
                else:
                    async with httpx.AsyncClient(timeout=10.0) as client:
                        resp = await client.get(url)
                if resp.status_code == 200:
                    raw_js = resp.text
                    self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_file.write_text(raw_js, encoding="utf-8")
            except httpx.HTTPError:
                raw_js = None

        if raw_js is None and self.cache_file.exists():
            raw_js = self.cache_file.read_text(encoding="utf-8")

        if raw_js is not None:
            return parse_data_js(raw_js)
        return ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6), FALLBACK_INSTRUCTIONS
```

Write `server/app/github_sync.py`:
```python
import base64
import json
from pathlib import Path
import httpx
from app.models import ProgressLog, QuizHistoryItem


def merge_progress(local: ProgressLog, remote: ProgressLog) -> ProgressLog:
    completed = sorted(set(remote.completed_days) | set(local.completed_days))
    inferred_next = (max(completed) + 1) if completed else 1
    next_day = max(remote.next_day, local.next_day, inferred_next)

    seen_quizzes: set[tuple[str, str]] = set()
    merged_quizzes: list[QuizHistoryItem] = []
    for item in [*remote.quiz_history, *local.quiz_history]:
        key = (item.topic.strip(), item.score.strip())
        if key not in seen_quizzes:
            seen_quizzes.add(key)
            merged_quizzes.append(item)

    merged_spots: list[str] = []
    seen_spots: set[str] = set()
    for spot in [*remote.weak_spots_to_drill, *local.weak_spots_to_drill]:
        norm = spot.strip()
        if norm and norm.lower() not in seen_spots:
            seen_spots.add(norm.lower())
            merged_spots.append(norm)

    return ProgressLog(
        completed_days=completed,
        next_day=next_day,
        study_time_cet=local.study_time_cet or remote.study_time_cet,
        quiz_history=merged_quizzes,
        weak_spots_to_drill=merged_spots[:12],
    )


class GithubSyncService:
    def __init__(self, repo: str, token: str, cache_dir: Path, client: httpx.AsyncClient | None = None):
        self.repo = repo
        self.token = token
        self.local_file = cache_dir / "progress_log.json"
        self._client = client

    def load_local(self, fallback: ProgressLog) -> ProgressLog:
        if self.local_file.exists():
            return ProgressLog.model_validate_json(self.local_file.read_text(encoding="utf-8"))
        return fallback

    def save_local(self, progress: ProgressLog) -> None:
        self.local_file.parent.mkdir(parents=True, exist_ok=True)
        self.local_file.write_text(progress.model_dump_json(indent=2) + "\n", encoding="utf-8")

    def _headers(self) -> dict[str, str]:
        headers = {"Accept": "application/vnd.github+json"}
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"
        return headers

    async def _fetch_remote(self) -> tuple[ProgressLog | None, str | None]:
        url = f"https://api.github.com/repos/{self.repo}/contents/progress_log.json"
        try:
            if self._client is not None:
                resp = await self._client.get(url, headers=self._headers(), timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.get(url, headers=self._headers())
            if resp.status_code != 200:
                return None, None
            payload = resp.json()
            decoded = base64.b64decode(payload["content"].replace("\n", "")).decode("utf-8")
            return ProgressLog.model_validate_json(decoded), payload.get("sha")
        except (httpx.HTTPError, ValueError, KeyError):
            return None, None

    async def pull_progress(self, fallback: ProgressLog) -> ProgressLog:
        local = self.load_local(fallback)
        remote, _ = await self._fetch_remote()
        merged = merge_progress(local, remote) if remote else local
        self.save_local(merged)
        return merged

    async def push_progress(self, local_update: ProgressLog) -> tuple[ProgressLog, bool]:
        current_local = self.load_local(local_update)
        combined = merge_progress(local_update, current_local)
        remote, sha = await self._fetch_remote()
        merged = merge_progress(combined, remote) if remote else combined
        self.save_local(merged)

        if not self.token:
            return merged, False

        url = f"https://api.github.com/repos/{self.repo}/contents/progress_log.json"
        content_b64 = base64.b64encode((merged.model_dump_json(indent=2) + "\n").encode("utf-8")).decode("ascii")
        body: dict[str, object] = {
            "message": f"Update Cabri G2 progress (Next: Day {merged.next_day})",
            "content": content_b64,
        }
        if sha:
            body["sha"] = sha

        try:
            if self._client is not None:
                resp = await self._client.put(url, headers=self._headers(), json=body, timeout=10.0)
            else:
                async with httpx.AsyncClient(timeout=10.0) as client:
                    resp = await client.put(url, headers=self._headers(), json=body)
            return merged, resp.status_code in (200, 201)
        except httpx.HTTPError:
            return merged, False
```

- [ ] **Step 4: Run tests to verify they pass**

Run (from `server/`): `uv run pytest tests/test_upstream_and_github.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add server/app/upstream_sync.py server/app/github_sync.py server/tests/test_upstream_and_github.py
git commit -m "feat(server): add upstream data.js parser and conflict-safe GitHub sync"
```

---

### Task 3: Live EHLE Weather, Active Runway Math & Spoken ATIS Script

**Files:**
- Create: `server/app/ehle_weather.py`
- Test: `server/tests/test_ehle_weather.py`

**Interfaces:**
- Consumes: `EhleWeather` from `app.models`.
- Produces:
  - `parse_ehle_metar(metar_raw: str) -> EhleWeather`
  - `EhleWeatherService(cache_dir: Path, cache_seconds: int = 600, client: httpx.AsyncClient | None = None)` with `async get_weather(force_refresh: bool = False) -> EhleWeather`.

- [ ] **Step 1: Write the failing tests `server/tests/test_ehle_weather.py`**

```python
from pathlib import Path
import httpx
from app.ehle_weather import parse_ehle_metar, EhleWeatherService


def test_parse_metar_selects_rwy23_rh_and_calculates_crosswind():
    metar = "EHLE 291325Z 25014G22KT 9999 FEW025 SCT040 12/06 Q1018"
    wx = parse_ehle_metar(metar)
    assert wx.active_rwy == "23"
    assert wx.circuit_dir == "RH"
    assert wx.wind_dir_deg == 250
    assert wx.wind_speed_kt == 14
    assert wx.wind_gust_kt == 22
    assert wx.headwind_kt > 12.0
    assert wx.crosswind_from == "R"
    assert wx.hover_wind_warning is False
    assert wx.qnh_hpa == 1018
    assert "Runway two three in use" in wx.atis_script
    assert "right hand helicopter circuit" in wx.atis_script.lower()


def test_parse_metar_selects_rwy05_lh_and_flags_high_hover_wind():
    metar = "EHLE 291355Z 07026G36KT 8000 BKN018 08/05 Q1004"
    wx = parse_ehle_metar(metar)
    assert wx.active_rwy == "05"
    assert wx.circuit_dir == "LH"
    assert wx.hover_wind_warning is True
    assert wx.density_altitude_ft < 500
    assert "Runway zero five in use" in wx.atis_script
    assert "left hand helicopter circuit" in wx.atis_script.lower()


def test_parse_metar_handles_calm_and_negative_temps():
    metar = "EHLE 290625Z 00000KT CAVOK M02/M04 Q1025"
    wx = parse_ehle_metar(metar)
    assert wx.wind_speed_kt == 0
    assert wx.crosswind_from == "CALM"
    assert wx.temp_c == -2
    assert wx.dewpoint_c == -4


async def test_weather_service_caches_and_survives_offline(tmp_path: Path):
    calls = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        if calls == 1:
            return httpx.Response(200, json=[{"rawOb": "EHLE 291325Z 24011KT 9999 FEW030 14/07 Q1015"}])
        raise httpx.ConnectError("offline")

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = EhleWeatherService(tmp_path, cache_seconds=600, client=client)
        w1 = await svc.get_weather()
        w2 = await svc.get_weather()  # memory/disk cache hit
        w3 = await svc.get_weather(force_refresh=True)  # fails network, falls back to cache

    assert calls == 2
    assert w1.active_rwy == "23"
    assert w2.cached is True
    assert w3.cached is True
    assert w3.qnh_hpa == 1015
```

- [ ] **Step 2: Run tests to verify they fail**

Run (from `server/`): `uv run pytest tests/test_ehle_weather.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/ehle_weather.py`**

```python
import math
import re
import time
from pathlib import Path
import httpx
from app.models import EhleWeather

EHLE_ELEVATION_FT = -13
RWY_05_HDG = 52
RWY_23_HDG = 232
FALLBACK_METAR = "EHLE 011200Z 23008KT 9999 FEW030 15/08 Q1013"


def _parse_signed_temp(token: str) -> int:
    return -int(token[1:]) if token.startswith("M") else int(token)


def _wind_components(wind_dir: int | None, speed_kt: int, rwy_hdg: int) -> tuple[float, float, str]:
    if wind_dir is None or speed_kt == 0:
        return 0.0, 0.0, "CALM"
    angle_deg = ((wind_dir - rwy_hdg + 540) % 360) - 180
    rad = math.radians(angle_deg)
    headwind = round(speed_kt * math.cos(rad), 1)
    crosswind_signed = speed_kt * math.sin(rad)
    crosswind = round(abs(crosswind_signed), 1)
    side = "CALM" if crosswind < 0.5 else ("R" if crosswind_signed > 0 else "L")
    return headwind, crosswind, side


def _density_altitude_ft(elev_ft: int, qnh_hpa: int, oat_c: int) -> int:
    pressure_alt = elev_ft + (1013 - qnh_hpa) * 30
    isa_temp_c = 15.0 - 0.00198 * pressure_alt
    return int(round(pressure_alt + 120.0 * (oat_c - isa_temp_c)))


def parse_ehle_metar(metar_raw: str, cached: bool = False) -> EhleWeather:
    raw = " ".join(metar_raw.strip().split())
    time_m = re.search(r"\b(\d{6}Z)\b", raw)
    observed = time_m.group(1) if time_m else "000000Z"

    wind_m = re.search(r"\b(VRB|\d{3})(\d{2,3})(?:G(\d{2,3}))?KT\b", raw)
    if wind_m:
        dir_tok, spd_tok, gust_tok = wind_m.groups()
        wind_dir = None if dir_tok == "VRB" or (dir_tok == "000" and int(spd_tok) == 0) else int(dir_tok)
        wind_speed = int(spd_tok)
        wind_gust = int(gust_tok) if gust_tok else None
    else:
        wind_dir, wind_speed, wind_gust = None, 0, None

    hw05, cw05, side05 = _wind_components(wind_dir, wind_speed, RWY_05_HDG)
    hw23, cw23, side23 = _wind_components(wind_dir, wind_speed, RWY_23_HDG)
    if hw05 > hw23:
        active_rwy, circuit_dir = "05", "LH"
        headwind, crosswind, crosswind_from = hw05, cw05, side05
    else:
        active_rwy, circuit_dir = "23", "RH"
        headwind, crosswind, crosswind_from = hw23, cw23, side23

    temp_m = re.search(r"\b(M?\d{2})/(M?\d{2})\b", raw)
    temp_c = _parse_signed_temp(temp_m.group(1)) if temp_m else 15
    dew_c = _parse_signed_temp(temp_m.group(2)) if temp_m else 8

    qnh_m = re.search(r"\bQ(\d{4})\b", raw)
    qnh = int(qnh_m.group(1)) if qnh_m else 1013

    vis_m = re.search(r"\b(CAVOK|\d{4})\b", raw)
    vis_str = "CAVOK" if (vis_m and vis_m.group(1) == "CAVOK") else (f"{vis_m.group(1)} m" if vis_m else "9999 m")

    cloud_tokens = re.findall(r"\b(?:FEW|SCT|BKN|OVC)\d{3}(?:CB|TCU)?\b", raw)
    clouds_str = " ".join(cloud_tokens) if cloud_tokens else ("CAVOK" if "CAVOK" in raw else "NSC")

    peak_wind = max(wind_speed, wind_gust or 0)
    hover_warn = peak_wind >= 25
    da_ft = _density_altitude_ft(EHLE_ELEVATION_FT, qnh, temp_c)

    rwy_spoken = "zero five" if active_rwy == "05" else "two three"
    circ_spoken = "left hand" if circuit_dir == "LH" else "right hand"
    wind_spoken = (
        "wind calm"
        if wind_speed == 0
        else f"wind {'variable' if wind_dir is None else f'{wind_dir:03d} degrees'}, {wind_speed} knots"
        + (f", gusting {wind_gust} knots" if wind_gust else "")
    )
    atis_script = (
        f"Lelystad Information, time {observed[2:6]} Zulu. "
        f"Runway {rwy_spoken} in use, {circ_spoken} helicopter circuit south side. "
        f"{wind_spoken.capitalize()}. Visibility {vis_str}, clouds {clouds_str}. "
        f"Temperature {temp_c}, dewpoint {dew_c}. QNH {qnh} hectopascals. "
        f"Advise on initial contact you have Lelystad weather."
    )

    return EhleWeather(
        station="EHLE",
        metar_raw=raw,
        observed_utc=observed,
        wind_dir_deg=wind_dir,
        wind_speed_kt=wind_speed,
        wind_gust_kt=wind_gust,
        active_rwy=active_rwy,
        circuit_dir=circuit_dir,
        headwind_kt=headwind,
        crosswind_kt=crosswind,
        crosswind_from=crosswind_from,
        hover_wind_warning=hover_warn,
        qnh_hpa=qnh,
        temp_c=temp_c,
        dewpoint_c=dew_c,
        density_altitude_ft=da_ft,
        visibility_str=vis_str,
        clouds_str=clouds_str,
        atis_script=atis_script,
        cached=cached,
    )


class EhleWeatherService:
    def __init__(self, cache_dir: Path, cache_seconds: int = 600, client: httpx.AsyncClient | None = None):
        self.cache_file = cache_dir / "ehle_metar.txt"
        self.cache_seconds = cache_seconds
        self._client = client
        self._last_fetch: float = 0.0
        self._cached_raw: str | None = None

    async def get_weather(self, force_refresh: bool = False) -> EhleWeather:
        now = time.monotonic()
        if not force_refresh and self._cached_raw and (now - self._last_fetch) < self.cache_seconds:
            return parse_ehle_metar(self._cached_raw, cached=True)

        url = "https://aviationweather.gov/api/data/metar?ids=EHLE&format=json"
        try:
            if self._client is not None:
                resp = await self._client.get(url, timeout=8.0)
            else:
                async with httpx.AsyncClient(timeout=8.0) as client:
                    resp = await client.get(url)
            if resp.status_code == 200:
                items = resp.json()
                if isinstance(items, list) and items and items[0].get("rawOb"):
                    raw = items[0]["rawOb"]
                    self._cached_raw = raw
                    self._last_fetch = now
                    self.cache_file.parent.mkdir(parents=True, exist_ok=True)
                    self.cache_file.write_text(raw, encoding="utf-8")
                    return parse_ehle_metar(raw, cached=False)
        except (httpx.HTTPError, ValueError, KeyError):
            pass

        if self._cached_raw:
            return parse_ehle_metar(self._cached_raw, cached=True)
        if self.cache_file.exists():
            raw = self.cache_file.read_text(encoding="utf-8").strip()
            if raw:
                self._cached_raw = raw
                return parse_ehle_metar(raw, cached=True)
        return parse_ehle_metar(FALLBACK_METAR, cached=True)
```

- [ ] **Step 4: Run tests to verify they pass**

Run (from `server/`): `uv run pytest tests/test_ehle_weather.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add server/app/ehle_weather.py server/tests/test_ehle_weather.py
git commit -m "feat(server): add EHLE METAR parser, runway/wind math, and ATIS script"
```

---

### Task 4: Gemini Flight Coach, Quiz Validator & 16 kHz PCM Audio Pipeline

**Files:**
- Create: `server/app/gemini_service.py`
- Test: `server/tests/test_gemini_service.py`

**Interfaces:**
- Consumes: `ProgressLog`, `QuizData`, `LessonData` from `app.models`.
- Produces:
  - `extract_quiz_json(text: str) -> QuizData`
  - `paginate_markdown(markdown: str, max_chars: int = 820) -> list[str]`
  - `resample_pcm16_mono(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes`
  - `generate_tone_pcm16(freq_hz: float = 660.0, duration_s: float = 0.25, sample_rate: int = 16000) -> bytes`
  - `GeminiCoachService(api_key: str, model: str, tts_model: str, allow_mock: bool = True, client: httpx.AsyncClient | None = None)` with:
    - `async generate_lesson(progress: ProgressLog, instructions: str) -> LessonData`
    - `async generate_quiz(progress: ProgressLog, instructions: str, count: int = 10) -> QuizData`
    - `async answer_voice_ptt(wav_bytes: bytes, mode: str, progress: ProgressLog, instructions: str) -> tuple[str, list[str]]`
    - `async synthesize_pcm16(text: str) -> bytes`

- [ ] **Step 1: Write the failing tests `server/tests/test_gemini_service.py`**

```python
import json
import httpx
import pytest
from app.models import ProgressLog
from app.gemini_service import (
    extract_quiz_json,
    paginate_markdown,
    resample_pcm16_mono,
    GeminiCoachService,
)


def test_extract_quiz_json_parses_tagged_payload():
    text = """Here is your quiz!
<quiz_json>
{
  "topic": "Day 6: Crosswind & Approaches",
  "questions": [
    {
      "id": 1,
      "stem": "Lowering collective on the Cabri G2 requires which pedal?",
      "options": {"A": "Right pedal", "B": "Left pedal", "C": "No pedal", "D": "Full aft cyclic"},
      "correct": "B",
      "explanation": "Clockwise main rotor means lowering collective requires left pedal.",
      "concept": "Pedal direction on power reduction"
    }
  ]
}
</quiz_json>
"""
    quiz = extract_quiz_json(text)
    assert quiz.topic == "Day 6: Crosswind & Approaches"
    assert quiz.questions[0].correct == "B"


def test_paginate_markdown_splits_long_text_cleanly():
    md = "\n\n".join(f"## Section {i}\n" + ("Cabri G2 hover drill text. " * 15) for i in range(4))
    pages = paginate_markdown(md, max_chars=500)
    assert len(pages) >= 3
    assert all(len(p) > 0 for p in pages)


def test_resample_pcm16_24k_to_16k():
    # 24000 samples (1.0 s at 24kHz) -> 16000 samples (32000 bytes at 16kHz)
    pcm_24k = b"\x00\x10" * 24000
    pcm_16k = resample_pcm16_mono(pcm_24k, src_rate=24000, dst_rate=16000)
    assert len(pcm_16k) == 32000


async def test_generate_quiz_retries_once_on_malformed_json():
    attempts = 0
    valid_payload = json.dumps({
        "topic": "Day 6 Check",
        "questions": [{
            "id": 1,
            "stem": "EHLE Tower frequency?",
            "options": {"A": "120.730", "B": "123.680", "C": "135.180", "D": "121.500"},
            "correct": "C",
            "explanation": "EHLE Tower is 135.180 MHz.",
            "concept": "EHLE frequencies",
        }],
    })

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        text = "oops bad json" if attempts == 1 else f"<quiz_json>{valid_payload}</quiz_json>"
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": text}]}}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        svc = GeminiCoachService(api_key="test-key", model="gemini-test", tts_model="tts-test", allow_mock=False, client=client)
        quiz = await svc.generate_quiz(ProgressLog(next_day=6), "instructions", count=4)

    assert attempts == 2
    assert quiz.questions[0].correct == "C"


async def test_mock_mode_works_without_api_key():
    svc = GeminiCoachService(api_key="", model="gemini-test", tts_model="tts-test", allow_mock=True)
    lesson = await svc.generate_lesson(ProgressLog(next_day=6), "instructions")
    quiz = await svc.generate_quiz(ProgressLog(next_day=6), "instructions", count=4)
    reply, pages = await svc.answer_voice_ptt(b"RIFF....", "rt_drill", ProgressLog(next_day=6), "instructions")
    pcm = await svc.synthesize_pcm16("Lelystad Information")

    assert lesson.day == 6 and len(lesson.pages) >= 1
    assert len(quiz.questions) == 4
    assert "EHLE" in reply and len(pages) >= 1
    assert len(pcm) > 0 and len(pcm) % 2 == 0
```

- [ ] **Step 2: Run tests to verify they fail**

Run (from `server/`): `uv run pytest tests/test_gemini_service.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/gemini_service.py`**

```python
import base64
import json
import math
import re
import struct
import httpx
from app.models import LessonData, ProgressLog, QuizData, QuizQuestion


def extract_quiz_json(text: str) -> QuizData:
    match = re.search(r"<quiz_json>\s*(\{.*?\})\s*</quiz_json>", text, flags=re.DOTALL)
    raw = match.group(1) if match else text.strip()
    raw = re.sub(r"^```json\s*|\s*```$", "", raw, flags=re.DOTALL)
    return QuizData.model_validate_json(raw)


def paginate_markdown(markdown: str, max_chars: int = 760) -> list[str]:
    blocks = [b.strip() for b in re.split(r"\n{2,}", markdown.strip()) if b.strip()]
    if not blocks:
        return ["No content."]
    pages: list[str] = []
    current = ""
    for block in blocks:
        candidate = f"{current}\n\n{block}".strip() if current else block
        if len(candidate) <= max_chars or not current:
            current = candidate
        else:
            pages.append(current)
            current = block
    if current:
        pages.append(current)
    return pages


def resample_pcm16_mono(pcm: bytes, src_rate: int, dst_rate: int = 16000) -> bytes:
    if src_rate == dst_rate or len(pcm) < 4:
        return pcm
    count = len(pcm) // 2
    samples = struct.unpack(f"<{count}h", pcm[: count * 2])
    out_count = max(1, int(round(count * dst_rate / src_rate)))
    ratio = (count - 1) / max(1, out_count - 1)
    out = []
    for i in range(out_count):
        pos = i * ratio
        idx = int(pos)
        frac = pos - idx
        s0 = samples[idx]
        s1 = samples[min(idx + 1, count - 1)]
        out.append(int(round(s0 + (s1 - s0) * frac)))
    return struct.pack(f"<{len(out)}h", *out)


def generate_tone_pcm16(freq_hz: float = 660.0, duration_s: float = 0.25, sample_rate: int = 16000) -> bytes:
    n = int(sample_rate * duration_s)
    amp = 8000
    samples = [int(amp * math.sin(2.0 * math.pi * freq_hz * i / sample_rate)) for i in range(n)]
    return struct.pack(f"<{n}h", *samples)


def _mock_quiz(day: int, count: int) -> QuizData:
    bank = [
        QuizQuestion(
            id=1,
            stem="Lowering collective on the Cabri G2 requires which anti-torque input?",
            options={"A": "Right pedal", "B": "Left pedal", "C": "No pedal change", "D": "Forward cyclic only"},
            correct="B",
            explanation="Cabri G2 has a clockwise main rotor: collective DOWN = LEFT pedal; collective UP = RIGHT pedal.",
            concept="Pedal direction on power reduction",
        ),
        QuizQuestion(
            id=2,
            stem="What is the Cabri G2 Power-Off VNE vs. Best Glide airspeed?",
            options={"A": "130 / 70 KIAS", "B": "110 / 80 KIAS", "C": "100 / 50 KIAS", "D": "120 / 60 KIAS"},
            correct="B",
            explanation="Power-Off VNE is 110 KIAS and Best Glide / Best Range is 80 KIAS.",
            concept="Power-Off VNE (110 KIAS) vs. Best Glide (80 KIAS)",
        ),
        QuizQuestion(
            id=3,
            stem="At Lelystad (EHLE), which circuit direction is flown when Runway 23 is active?",
            options={"A": "Left-Hand (north)", "B": "Right-Hand (south)", "C": "Left-Hand (south)", "D": "Straight-in only"},
            correct="B",
            explanation="EHLE keeps helicopter circuits on the south side: RWY 23 = Right-Hand, RWY 05 = Left-Hand.",
            concept="EHLE circuit directions (RWY 23 RH / RWY 05 LH)",
        ),
        QuizQuestion(
            id=4,
            stem="What is the Cabri G2 nominal power-on rotor RPM (NR) green arc?",
            options={"A": "470 - 510 RPM", "B": "515 - 540 RPM", "C": "550 - 590 RPM", "D": "380 - 420 RPM"},
            correct="B",
            explanation="Power-on NR green arc is 515 to 540 RPM (governed ~530 RPM).",
            concept="Cabri G2 NR green arc (515-540 RPM)",
        ),
    ]
    questions = []
    for i in range(count):
        base = bank[i % len(bank)]
        questions.append(base.model_copy(update={"id": i + 1}))
    return QuizData(topic=f"Day {day}: Cabri G2 & EHLE Drill ({count}Q)", questions=questions)


class GeminiCoachService:
    def __init__(
        self,
        api_key: str,
        model: str,
        tts_model: str,
        allow_mock: bool = True,
        client: httpx.AsyncClient | None = None,
    ):
        self.api_key = api_key
        self.model = model
        self.tts_model = tts_model
        self.allow_mock = allow_mock
        self._client = client

    def _build_system_prompt(self, instructions: str, progress: ProgressLog) -> str:
        return (
            f"{instructions}\n\n"
            f"## Current Progress JSON\n```json\n{progress.model_dump_json(indent=2)}\n```\n"
            f"Keep formatting concise and clean for an 800x480 e-ink aviation kneeboard."
        )

    async def _call_gemini(self, parts: list[dict], system_text: str, model_override: str | None = None, extra_gen_config: dict | None = None) -> dict:
        model = model_override or self.model
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={self.api_key}"
        payload: dict = {
            "contents": [{"role": "user", "parts": parts}],
        }
        if system_text:
            payload["systemInstruction"] = {"parts": [{"text": system_text}]}
        if extra_gen_config:
            payload["generationConfig"] = extra_gen_config

        if self._client is not None:
            resp = await self._client.post(url, json=payload, timeout=45.0)
        else:
            async with httpx.AsyncClient(timeout=45.0) as client:
                resp = await client.post(url, json=payload)
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _extract_text(data: dict) -> str:
        parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
        return "\n".join(p.get("text", "") for p in parts if p.get("text")).strip()

    async def generate_lesson(self, progress: ProgressLog, instructions: str) -> LessonData:
        if not self.api_key and self.allow_mock:
            md = (
                f"# Day {progress.next_day}: Approaches & Crosswind Precision\n\n"
                "## 1. Ground Study (30-45 min)\n"
                "- Review Cabri POH Sec. 4 & FAA Ch. 9 steep (~15 deg) vs shallow (~6 deg) approaches.\n"
                "- Weak-spot refresher: collective controls glide angle; cyclic controls closure rate.\n"
                "- Power reduction = LEFT pedal; losing ETL on final (<16 kt) = aft cyclic + up-collective + RIGHT pedal.\n\n"
                "## 2. Key Numbers & Verbal Flow\n"
                "- NR Green Arc: 515-540 RPM | VY: 50 KIAS | Best Glide: 80 KIAS | Power-Off VNE: 110 KIAS.\n"
                "- Out-loud flow: Spot fixed -> Decel through 20 kt -> Anticipate ETL sink -> Right pedal + collective -> Hover 3 ft.\n\n"
                "## 3. MSFS Exercise at EHLE\n"
                "- Setup: EHLE RWY 23 (RH south-side circuit), 70 KIAS @ 500 ft AMSL, wind 320/10 kt.\n"
                "- Radio (Tower 135.180): 'Lelystad Tower, PH-G2, right downwind Runway 23, full stop.'\n"
                "- Drill: 3x steep approaches to helipad + 90-deg right-crosswind hover (left pedal + right cyclic)."
            )
            return LessonData(day=progress.next_day, title=f"Day {progress.next_day} Prep", markdown=md, pages=paginate_markdown(md))

        data = await self._call_gemini([{"text": "new day"}], self._build_system_prompt(instructions, progress))
        md = self._extract_text(data)
        first_line = md.splitlines()[0].lstrip("# ").strip() if md else f"Day {progress.next_day}"
        return LessonData(day=progress.next_day, title=first_line[:48], markdown=md, pages=paginate_markdown(md))

    async def generate_quiz(self, progress: ProgressLog, instructions: str, count: int = 10) -> QuizData:
        if not self.api_key and self.allow_mock:
            return _mock_quiz(progress.next_day, count)

        sys_prompt = self._build_system_prompt(instructions, progress)
        prompt = f"quiz me: {count} questions"
        last_err: Exception | None = None
        for attempt in range(2):
            if attempt == 1:
                prompt = (
                    f"quiz me: {count} questions. Return ONLY valid JSON wrapped in <quiz_json>...</quiz_json> "
                    "with keys topic and questions[{id,stem,options:{A,B,C,D},correct,explanation,concept}]."
                )
            data = await self._call_gemini([{"text": prompt}], sys_prompt)
            try:
                return extract_quiz_json(self._extract_text(data))
            except Exception as err:
                last_err = err
        raise ValueError(f"Gemini returned invalid quiz JSON after retry: {last_err}")

    async def answer_voice_ptt(
        self,
        wav_bytes: bytes,
        mode: str,
        progress: ProgressLog,
        instructions: str,
    ) -> tuple[str, list[str]]:
        if not self.api_key and self.allow_mock:
            if mode == "rt_drill":
                reply = (
                    "## EHLE Tower Readback (135.180)\n"
                    "'PH-G2, Lelystad Tower, roger, join right-hand downwind Runway 23, report final, QNH 1018.'\n\n"
                    "## Phraseology Tip\n"
                    "- Good callsign & position. Always include QNH readback and south-side circuit direction."
                )
            else:
                reply = (
                    "## Coach Debrief\n"
                    "- Drift on pickup is classic Cabri leftward translating tendency (Fenestron thrust).\n"
                    "- Pre-apply slight right cyclic (right-skid-low) and smooth right pedal as you raise collective."
                )
            return reply, paginate_markdown(reply)

        mode_hint = (
            "The student is practicing an EASA/Dutch Lelystad (EHLE) radio call. "
            "Respond first with a realistic ATC readback, then 2 concise bullet coaching tips."
            if mode == "rt_drill"
            else "Listen to the student pilot's question or MSFS debrief and reply concisely for an e-ink screen."
        )
        parts = [
            {"text": mode_hint},
            {"inlineData": {"mimeType": "audio/wav", "data": base64.b64encode(wav_bytes).decode("ascii")}},
        ]
        data = await self._call_gemini(parts, self._build_system_prompt(instructions, progress))
        text = self._extract_text(data)
        return text, paginate_markdown(text)

    async def synthesize_pcm16(self, text: str) -> bytes:
        if not self.api_key:
            return generate_tone_pcm16(660.0, 0.35, 16000)
        try:
            data = await self._call_gemini(
                [{"text": f"Read aloud clearly as an aviation flight instructor / ATC controller: {text[:900]}"}],
                system_text="",
                model_override=self.tts_model,
                extra_gen_config={"responseModalities": ["AUDIO"]},
            )
            parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
            for part in parts:
                inline = part.get("inlineData")
                if inline and inline.get("data"):
                    raw_pcm = base64.b64decode(inline["data"])
                    mime = inline.get("mimeType", "")
                    rate_m = re.search(r"rate=(\d+)", mime)
                    src_rate = int(rate_m.group(1)) if rate_m else 24000
                    return resample_pcm16_mono(raw_pcm, src_rate=src_rate, dst_rate=16000)
        except Exception:
            pass
        return generate_tone_pcm16(520.0, 0.25, 16000)
```

- [ ] **Step 4: Run tests to verify they pass**

Run (from `server/`): `uv run pytest tests/test_gemini_service.py -v`
Expected: PASS (5 passed)

- [ ] **Step 5: Commit**

```bash
git add server/app/gemini_service.py server/tests/test_gemini_service.py
git commit -m "feat(server): add Gemini coach, validated quiz parser, and 16kHz PCM audio pipeline"
```

---

### Task 5: E-Ink Bit-Packer (`48,000` / `96,000` B) & Pillow Screen/Diagram Renderer

**Files:**
- Create: `server/app/epd_pack.py`
- Create: `server/app/renderer.py`
- Test: `server/tests/test_epd_pack_and_renderer.py`

**Interfaces:**
- Consumes: `ProgressLog`, `QuizData`, `LessonData`, `EhleWeather`, `Orientation`, `PixelFormat` from `app.models`.
- Produces:
  - `PANEL_WIDTH = 800`, `PANEL_HEIGHT = 480`, `FRAME_BYTES_1BIT = 48000`, `FRAME_BYTES_4GRAY = 96000`.
  - `pack_1bit(img: Image.Image) -> bytes`, `unpack_1bit(buf: bytes) -> Image.Image`.
  - `pack_4gray(img: Image.Image) -> bytes`, `unpack_4gray(buf: bytes) -> Image.Image`.
  - `to_panel_image(img: Image.Image, orientation: Orientation) -> Image.Image` (rotates Portrait `480×800` into physical `800×480` panel orientation).
  - `EinkRenderer` with methods returning Pillow `Image` (in logical orientation) + `encode(img, orientation, pixel_format) -> bytes`:
    - `render_home(progress, weather, orientation, online, battery_pct)`
    - `render_lesson_page(lesson, page_idx, orientation)`
    - `render_quiz_question(quiz, q_idx, orientation, selected_opt=None)`
    - `render_quiz_explanation(quiz, q_idx, chosen_opt, orientation)`
    - `render_ptt_reply(title, page_text, page_idx, total_pages, orientation)`
    - `render_ehle_atis(weather, orientation)`
    - `render_ehle_circuit_diagram(weather=None, orientation="landscape")`
    - `render_cabri_limits(orientation="landscape")`
    - `render_cabri_flows(orientation="portrait")`
    - `render_weak_spots(progress, orientation="portrait")`
    - `render_idle_dashboard(progress, weather, battery_pct)`

- [ ] **Step 1: Write the failing tests `server/tests/test_epd_pack_and_renderer.py`**

```python
from PIL import Image
from app.models import ProgressLog, LessonData, QuizData, QuizQuestion
from app.ehle_weather import parse_ehle_metar
from app.epd_pack import (
    FRAME_BYTES_1BIT,
    FRAME_BYTES_4GRAY,
    pack_1bit,
    unpack_1bit,
    pack_4gray,
    unpack_4gray,
    to_panel_image,
)
from app.renderer import EinkRenderer


def test_pack_unpack_1bit_exact_size_and_pixels():
    img = Image.new("L", (800, 480), 255)
    img.putpixel((0, 0), 0)
    img.putpixel((7, 0), 0)
    img.putpixel((799, 479), 0)
    packed = pack_1bit(img)
    assert len(packed) == FRAME_BYTES_1BIT == 48000
    restored = unpack_1bit(packed)
    assert restored.getpixel((0, 0)) == 0
    assert restored.getpixel((1, 0)) == 255
    assert restored.getpixel((7, 0)) == 0
    assert restored.getpixel((799, 479)) == 0


def test_pack_unpack_4gray_exact_size_and_levels():
    img = Image.new("L", (800, 480), 255)
    img.putpixel((0, 0), 0)
    img.putpixel((1, 0), 85)
    img.putpixel((2, 0), 170)
    img.putpixel((3, 0), 255)
    packed = pack_4gray(img)
    assert len(packed) == FRAME_BYTES_4GRAY == 96000
    restored = unpack_4gray(packed)
    assert [restored.getpixel((x, 0)) for x in range(4)] == [0, 85, 170, 255]


def test_portrait_image_rotates_to_800x480_panel():
    portrait = Image.new("L", (480, 800), 255)
    panel = to_panel_image(portrait, "portrait")
    assert panel.size == (800, 480)


def test_renderer_produces_valid_frames_for_all_screens():
    renderer = EinkRenderer()
    progress = ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6, weak_spots_to_drill=["Power-Off VNE 110 KIAS"])
    weather = parse_ehle_metar("EHLE 291325Z 24012KT 9999 FEW025 14/07 Q1018")
    lesson = LessonData(day=6, title="Day 6: Approaches", markdown="## Study\n- Spot fixed.", pages=["## Study\n- Spot fixed."])
    quiz = QuizData(
        topic="Day 6 Quiz",
        questions=[
            QuizQuestion(
                id=1,
                stem="Power-off VNE?",
                options={"A": "80", "B": "110", "C": "130", "D": "50"},
                correct="B",
                explanation="110 KIAS power-off VNE.",
                concept="Power-Off VNE",
            )
        ],
    )

    screens = [
        (renderer.render_home(progress, weather, "portrait", True, 88), "portrait", "1bit"),
        (renderer.render_home(progress, weather, "landscape", False, 52), "landscape", "1bit"),
        (renderer.render_lesson_page(lesson, 0, "portrait"), "portrait", "1bit"),
        (renderer.render_quiz_question(quiz, 0, "portrait"), "portrait", "1bit"),
        (renderer.render_quiz_explanation(quiz, 0, "B", "portrait"), "portrait", "1bit"),
        (renderer.render_ptt_reply("EHLE RT Drill", "Good callsign.", 0, 1, "portrait"), "portrait", "1bit"),
        (renderer.render_ehle_atis(weather, "landscape"), "landscape", "1bit"),
        (renderer.render_ehle_circuit_diagram(weather, "landscape"), "landscape", "4gray"),
        (renderer.render_cabri_limits("landscape"), "landscape", "1bit"),
        (renderer.render_cabri_flows("portrait"), "portrait", "1bit"),
        (renderer.render_weak_spots(progress, "portrait"), "portrait", "1bit"),
        (renderer.render_idle_dashboard(progress, weather, 88), "landscape", "4gray"),
    ]
    for img, orient, fmt in screens:
        raw = renderer.encode(img, orient, fmt)
        expected_len = FRAME_BYTES_1BIT if fmt == "1bit" else FRAME_BYTES_4GRAY
        assert len(raw) == expected_len
```

- [ ] **Step 2: Run tests to verify they fail**

Run (from `server/`): `uv run pytest tests/test_epd_pack_and_renderer.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/epd_pack.py` and `server/app/renderer.py`**

Write `server/app/epd_pack.py`:
```python
from PIL import Image
from app.models import Orientation, PixelFormat

PANEL_WIDTH = 800
PANEL_HEIGHT = 480
FRAME_BYTES_1BIT = (PANEL_WIDTH * PANEL_HEIGHT) // 8      # 48,000 bytes
FRAME_BYTES_4GRAY = (PANEL_WIDTH * PANEL_HEIGHT) // 4     # 96,000 bytes
GRAY_LEVELS = (0, 85, 170, 255)


def to_panel_image(img: Image.Image, orientation: Orientation) -> Image.Image:
    gray = img.convert("L")
    if orientation == "portrait":
        if gray.size != (PANEL_HEIGHT, PANEL_WIDTH):
            gray = gray.resize((PANEL_HEIGHT, PANEL_WIDTH))
        # Rotate 90 deg CCW so portrait bottom bezel maps to landscape right bezel
        return gray.transpose(Image.Transpose.ROTATE_90)
    if gray.size != (PANEL_WIDTH, PANEL_HEIGHT):
        gray = gray.resize((PANEL_WIDTH, PANEL_HEIGHT))
    return gray


def pack_1bit(panel_img: Image.Image) -> bytes:
    if panel_img.size != (PANEL_WIDTH, PANEL_HEIGHT):
        raise ValueError(f"Expected {(PANEL_WIDTH, PANEL_HEIGHT)}, got {panel_img.size}")
    bw = panel_img.convert("L").point(lambda p: 255 if p >= 128 else 0, mode="1")
    return bw.tobytes()


def unpack_1bit(buf: bytes) -> Image.Image:
    if len(buf) != FRAME_BYTES_1BIT:
        raise ValueError(f"Expected {FRAME_BYTES_1BIT} bytes, got {len(buf)}")
    return Image.frombytes("1", (PANEL_WIDTH, PANEL_HEIGHT), buf).convert("L")


def pack_4gray(panel_img: Image.Image) -> bytes:
    if panel_img.size != (PANEL_WIDTH, PANEL_HEIGHT):
        raise ValueError(f"Expected {(PANEL_WIDTH, PANEL_HEIGHT)}, got {panel_img.size}")
    pixels = panel_img.convert("L").tobytes()
    out = bytearray(FRAME_BYTES_4GRAY)
    for i in range(0, len(pixels), 4):
        b = 0
        for j in range(4):
            p = pixels[i + j]
            q = 0 if p < 43 else (1 if p < 128 else (2 if p < 213 else 3))
            b = (b << 2) | q
        out[i >> 2] = b
    return bytes(out)


def unpack_4gray(buf: bytes) -> Image.Image:
    if len(buf) != FRAME_BYTES_4GRAY:
        raise ValueError(f"Expected {FRAME_BYTES_4GRAY} bytes, got {len(buf)}")
    pixels = bytearray(PANEL_WIDTH * PANEL_HEIGHT)
    idx = 0
    for byte in buf:
        pixels[idx] = GRAY_LEVELS[(byte >> 6) & 3]
        pixels[idx + 1] = GRAY_LEVELS[(byte >> 4) & 3]
        pixels[idx + 2] = GRAY_LEVELS[(byte >> 2) & 3]
        pixels[idx + 3] = GRAY_LEVELS[byte & 3]
        idx += 4
    return Image.frombytes("L", (PANEL_WIDTH, PANEL_HEIGHT), bytes(pixels))


def encode_frame(img: Image.Image, orientation: Orientation, pixel_format: PixelFormat) -> bytes:
    panel = to_panel_image(img, orientation)
    return pack_1bit(panel) if pixel_format == "1bit" else pack_4gray(panel)
```

Write `server/app/renderer.py`:
```python
import math
import textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from app.epd_pack import encode_frame
from app.models import EhleWeather, LessonData, Orientation, PixelFormat, ProgressLog, QuizData

FONT_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "C:/Windows/Fonts/segoeui.ttf",
    "C:/Windows/Fonts/arial.ttf",
]
FONT_BOLD_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/segoeuib.ttf",
    "C:/Windows/Fonts/arialbd.ttf",
]
FONT_MONO_CANDIDATES = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf",
    "C:/Windows/Fonts/consolab.ttf",
    "C:/Windows/Fonts/courbd.ttf",
]


def _load_font(candidates: list[str], size: int) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    for path in candidates:
        if Path(path).exists():
            return ImageFont.truetype(path, size=size)
    return ImageFont.load_default()


class EinkRenderer:
    def __init__(self):
        self.f_xs = _load_font(FONT_CANDIDATES, 14)
        self.f_sm = _load_font(FONT_CANDIDATES, 17)
        self.f_md = _load_font(FONT_CANDIDATES, 20)
        self.f_b_sm = _load_font(FONT_BOLD_CANDIDATES, 16)
        self.f_b_md = _load_font(FONT_BOLD_CANDIDATES, 21)
        self.f_b_lg = _load_font(FONT_BOLD_CANDIDATES, 28)
        self.f_mono = _load_font(FONT_MONO_CANDIDATES, 18)
        self.f_mono_lg = _load_font(FONT_MONO_CANDIDATES, 26)

    def encode(self, img: Image.Image, orientation: Orientation, pixel_format: PixelFormat = "1bit") -> bytes:
        return encode_frame(img, orientation, pixel_format)

    def _canvas(self, orientation: Orientation) -> tuple[Image.Image, ImageDraw.ImageDraw, int, int]:
        w, h = (480, 800) if orientation == "portrait" else (800, 480)
        img = Image.new("L", (w, h), 255)
        return img, ImageDraw.Draw(img), w, h

    def _draw_header(self, draw: ImageDraw.ImageDraw, w: int, title: str, right_badge: str) -> int:
        draw.rectangle([0, 0, w, 46], fill=0)
        draw.text((14, 11), title, fill=255, font=self.f_b_md)
        bbox = draw.textbbox((0, 0), right_badge, font=self.f_mono)
        bw = bbox[2] - bbox[0]
        draw.text((w - bw - 14, 13), right_badge, fill=255, font=self.f_mono)
        return 54

    def _draw_softkeys(
        self,
        draw: ImageDraw.ImageDraw,
        w: int,
        h: int,
        orientation: Orientation,
        labels: list[str],
        active_idx: int | None = None,
    ) -> tuple[int, int]:
        """Draws 4 softkey boxes aligned to the physical short-edge button bar.
        Returns usable content area (content_w, content_h_bottom).
        """
        labels = (labels + ["", "", "", ""])[:4]
        if orientation == "portrait":
            bar_h = 62
            y0 = h - bar_h
            draw.line([0, y0, w, y0], fill=0, width=2)
            slot_w = w // 4
            for i, label in enumerate(labels):
                x0, x1 = i * slot_w + 4, (i + 1) * slot_w - 4
                fill_bg = 0 if active_idx == i else 255
                fill_fg = 255 if active_idx == i else 0
                draw.rounded_rectangle([x0, y0 + 6, x1, h - 6], radius=6, fill=fill_bg, outline=0, width=2)
                draw.text((x0 + 8, y0 + 10), f"S{i+1}", fill=fill_fg, font=self.f_xs)
                draw.text((x0 + 8, y0 + 28), label[:11], fill=fill_fg, font=self.f_b_sm)
            return w, y0 - 4
        else:
            bar_w = 132
            x0 = w - bar_w
            draw.line([x0, 46, x0, h], fill=0, width=2)
            slot_h = (h - 46) // 4
            for i, label in enumerate(labels):
                y0 = 46 + i * slot_h + 6
                y1 = 46 + (i + 1) * slot_h - 6
                fill_bg = 0 if active_idx == i else 255
                fill_fg = 255 if active_idx == i else 0
                draw.rounded_rectangle([x0 + 6, y0, w - 6, y1], radius=6, fill=fill_bg, outline=0, width=2)
                draw.text((x0 + 14, y0 + 10), f"S{i+1}", fill=fill_fg, font=self.f_xs)
                draw.text((x0 + 14, y0 + 34), label[:11], fill=fill_fg, font=self.f_b_sm)
            return x0 - 4, h

    def _draw_wrapped(
        self,
        draw: ImageDraw.ImageDraw,
        text: str,
        x: int,
        y: int,
        max_w: int,
        max_y: int,
        font,
        line_h: int,
        fill: int = 0,
    ) -> int:
        approx_chars = max(18, int(max_w / max(7, line_h * 0.45)))
        for raw_line in text.splitlines():
            stripped = raw_line.strip()
            if not stripped:
                y += line_h // 2
                continue
            cur_font = self.f_b_md if stripped.startswith("#") else font
            clean = stripped.lstrip("# ").replace("**", "")
            for line in textwrap.wrap(clean, width=approx_chars) or [""]:
                if y + line_h > max_y:
                    return y
                draw.text((x, y), line, fill=fill, font=cur_font)
                y += line_h
        return y

    def render_home(
        self,
        progress: ProgressLog,
        weather: EhleWeather,
        orientation: Orientation = "portrait",
        online: bool = True,
        battery_pct: int = 100,
    ) -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        badge = f"{'ONLINE' if online else 'OFFLINE'} {battery_pct}%"
        y = self._draw_header(draw, w, "CABRI G2 COACH", badge)
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Lesson", "Quiz", "EHLE ATIS", "Kneeboard"])

        # Status card
        draw.rounded_rectangle([14, y + 8, cw - 14, y + 132], radius=8, outline=0, width=2)
        draw.text((28, y + 18), f"NEXT LESSON: DAY {progress.next_day} / 37", fill=0, font=self.f_b_lg)
        done = len(progress.completed_days)
        bar_w = cw - 56
        draw.rectangle([28, y + 60, 28 + bar_w, y + 78], outline=0, width=2)
        fill_w = int(bar_w * min(1.0, done / 37.0))
        if fill_w > 2:
            draw.rectangle([30, y + 62, 28 + fill_w, y + 76], fill=0)
        draw.text((28, y + 90), f"Completed: {done}/37  |  Quizzes: {len(progress.quiz_history)}", fill=0, font=self.f_sm)

        # Live EHLE Strip
        y2 = y + 148
        draw.rounded_rectangle([14, y2, cw - 14, y2 + 96], radius=8, fill=240, outline=0, width=2)
        draw.text((28, y2 + 12), f"EHLE ACTIVE: RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=0, font=self.f_b_md)
        wind_txt = f"WIND {weather.wind_dir_deg or 'VRB'}°/{weather.wind_speed_kt}kt  QNH {weather.qnh_hpa}  DA {weather.density_altitude_ft}ft"
        draw.text((28, y2 + 44), wind_txt, fill=0, font=self.f_mono)
        draw.text((28, y2 + 70), "ATIS 120.730  |  DEL 123.680  |  TWR 135.180", fill=0, font=self.f_xs)

        # Top weak spots
        y3 = y2 + 114
        draw.text((18, y3), "WEAK SPOTS TO DRILL", fill=0, font=self.f_b_md)
        y3 += 30
        spots = progress.weak_spots_to_drill[:4] or ["No weak spots logged yet!"]
        for spot in spots:
            y3 = self._draw_wrapped(draw, f"- {spot}", 22, y3, cw - 40, cy_max - 26, self.f_sm, 22)
            y3 += 6

        draw.text((18, cy_max - 24), "Hold RGB PTT for Voice Coach / RT Drill  |  2x HOME: Rotate", fill=0, font=self.f_xs)
        return img

    def render_lesson_page(self, lesson: LessonData, page_idx: int, orientation: Orientation = "portrait") -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        total = max(1, len(lesson.pages))
        idx = max(0, min(page_idx, total - 1))
        y = self._draw_header(draw, w, f"DAY {lesson.day} LESSON", f"P {idx+1}/{total}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Prev", "Next", "Quiz 10Q", "Complete"])
        self._draw_wrapped(draw, lesson.pages[idx], 18, y + 10, cw - 36, cy_max - 10, self.f_md, 26)
        return img

    def render_quiz_question(
        self,
        quiz: QuizData,
        q_idx: int,
        orientation: Orientation = "portrait",
        selected_opt: str | None = None,
    ) -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        active_idx = {"A": 0, "B": 1, "C": 2, "D": 3}.get(selected_opt or "")
        y = self._draw_header(draw, w, quiz.topic[:24], f"Q {q_idx+1}/{len(quiz.questions)}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Ans A", "Ans B", "Ans C", "Ans D"], active_idx=active_idx)

        y = self._draw_wrapped(draw, q.stem, 18, y + 12, cw - 36, y + 210, self.f_b_md, 27)
        y += 14
        for letter in ("A", "B", "C", "D"):
            box_h = 74 if orientation == "portrait" else 56
            if y + box_h > cy_max - 4:
                break
            is_sel = selected_opt == letter
            draw.rounded_rectangle([16, y, cw - 16, y + box_h], radius=6, fill=(0 if is_sel else 255), outline=0, width=2)
            self._draw_wrapped(
                draw,
                f"{letter}) {q.options[letter]}",
                26,
                y + 10,
                cw - 52,
                y + box_h - 4,
                self.f_sm,
                21,
                fill=(255 if is_sel else 0),
            )
            y += box_h + 10
        return img

    def render_quiz_explanation(
        self,
        quiz: QuizData,
        q_idx: int,
        chosen_opt: str,
        orientation: Orientation = "portrait",
    ) -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        q = quiz.questions[q_idx]
        is_correct = chosen_opt == q.correct
        verdict = "CORRECT" if is_correct else f"INCORRECT (ANS: {q.correct})"
        y = self._draw_header(draw, w, verdict, f"Q {q_idx+1}/{len(quiz.questions)}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Next Q", "Listen", "WeakSpot", "Home"])

        draw.rounded_rectangle([16, y + 10, cw - 16, y + 84], radius=6, fill=(240 if is_correct else 0), outline=0, width=2)
        fg = 0 if is_correct else 255
        draw.text((28, y + 20), f"Your answer: {chosen_opt}  |  Correct: {q.correct}", fill=fg, font=self.f_b_md)
        draw.text((28, y + 50), f"Concept: {q.concept[:42]}", fill=fg, font=self.f_sm)

        self._draw_wrapped(draw, q.explanation, 18, y + 102, cw - 36, cy_max - 12, self.f_md, 27)
        return img

    def render_ptt_reply(
        self,
        title: str,
        page_text: str,
        page_idx: int,
        total_pages: int,
        orientation: Orientation = "portrait",
    ) -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, title[:24], f"P {page_idx+1}/{max(1, total_pages)}")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Play Audio", "Next Pg", "RT Mode", "Home"])
        self._draw_wrapped(draw, page_text, 18, y + 12, cw - 36, cy_max - 12, self.f_md, 26)
        return img

    def render_ehle_atis(self, weather: EhleWeather, orientation: Orientation = "landscape") -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        tag = f"CACHED {weather.observed_utc}" if weather.cached else weather.observed_utc
        y = self._draw_header(draw, w, "EHLE LIVE WEATHER & ATIS", tag)
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Play ATIS", "Refresh", "Circuit", "Home"])

        draw.rounded_rectangle([14, y + 8, cw - 14, y + 108], radius=8, fill=0)
        draw.text((28, y + 18), f"ACTIVE RWY {weather.active_rwy}  ({weather.circuit_dir} SOUTH CIRCUIT)", fill=255, font=self.f_b_lg)
        draw.text((28, y + 60), f"ATIS 120.730   DEL 123.680   TWR 135.180   ELEV -13 FT", fill=255, font=self.f_mono)

        y2 = y + 124
        cols = [
            ("WIND", f"{weather.wind_dir_deg or 'VRB'}° / {weather.wind_speed_kt}kt" + (f" G{weather.wind_gust_kt}" if weather.wind_gust_kt else "")),
            ("HEAD / XWIND", f"HW {weather.headwind_kt:+.0f}kt  XW {weather.crosswind_kt:.0f}kt {weather.crosswind_from}"),
            ("QNH / DA", f"QNH {weather.qnh_hpa}  |  DA {weather.density_altitude_ft} ft"),
            ("TEMP / VIS", f"{weather.temp_c}/{weather.dewpoint_c}°C  |  {weather.visibility_str}"),
        ]
        for label, val in cols:
            draw.text((20, y2), f"{label}:", fill=0, font=self.f_b_sm)
            draw.text((168, y2), val, fill=0, font=self.f_mono)
            y2 += 34

        if weather.hover_wind_warning:
            draw.rectangle([16, y2 + 4, cw - 16, y2 + 40], fill=0)
            draw.text((28, y2 + 12), "CAUTION: HIGH WIND — CHECK CABRI 35 KT HOVER LIMIT", fill=255, font=self.f_b_sm)
            y2 += 48

        draw.line([16, y2 + 6, cw - 16, y2 + 6], fill=0, width=1)
        self._draw_wrapped(draw, f"RAW METAR: {weather.metar_raw}", 18, y2 + 16, cw - 36, cy_max - 10, self.f_sm, 22)
        return img

    def render_ehle_circuit_diagram(
        self,
        weather: EhleWeather | None = None,
        orientation: Orientation = "landscape",
    ) -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        rwy_label = f"RWY {weather.active_rwy} {weather.circuit_dir}" if weather else "OFFLINE MAP"
        y = self._draw_header(draw, w, "EHLE HELICOPTER CIRCUIT (SOUTH)", rwy_label)
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Limits", "Flows", "ATIS", "Home"])

        # Runway 05/23 oriented SW -> NE across upper-middle of diagram
        cx, cy = cw // 2, y + 115
        dx, dy = 165, -72  # roughly 052 deg visual slope
        p05 = (cx - dx, cy - dy)
        p23 = (cx + dx, cy + dy)
        draw.line([p05, p23], fill=0, width=16)
        draw.line([p05, p23], fill=255, width=2)
        draw.text((p05[0] - 40, p05[1] - 10), "05", fill=0, font=self.f_b_lg)
        draw.text((p23[0] + 12, p23[1] - 16), "23", fill=0, font=self.f_b_lg)

        # North arrow
        draw.text((24, y + 14), "N", fill=0, font=self.f_b_md)
        draw.line([(31, y + 38), (31, y + 76)], fill=0, width=3)
        draw.polygon([(31, y + 34), (25, y + 46), (37, y + 46)], fill=0)

        # Fixed-wing north separation label
        draw.text((cx - 125, y + 16), "NORTH SIDE: FIXED-WING TRAFFIC", fill=110, font=self.f_b_sm)

        # South-side helicopter circuit box (dashed-style rounded track south of runway)
        south_poly = [
            (p05[0] + 10, p05[1] + 24),
            (p23[0] + 10, p23[1] + 24),
            (p23[0] + 50, p23[1] + 135),
            (p05[0] + 50, p05[1] + 135),
            (p05[0] + 10, p05[1] + 24),
        ]
        draw.line(south_poly, fill=85, width=4)
        draw.text((cx - 110, cy + 88), "HELI CIRCUIT: 500 ft AMSL / 70 KIAS", fill=0, font=self.f_b_sm)
        draw.text((cx - 110, cy + 114), "RWY 05 = LEFT-HAND   |   RWY 23 = RIGHT-HAND", fill=0, font=self.f_sm)

        # Wind arrow if weather provided
        if weather and weather.wind_dir_deg is not None and weather.wind_speed_kt > 0:
            wx0, wy0 = cw - 92, y + 66
            draw.ellipse([wx0 - 34, wy0 - 34, wx0 + 34, wy0 + 34], outline=0, width=2)
            rad = math.radians(weather.wind_dir_deg - 90)
            x1 = wx0 + int(28 * math.cos(rad))
            y1 = wy0 + int(28 * math.sin(rad))
            x2 = wx0 - int(22 * math.cos(rad))
            y2 = wy0 - int(22 * math.sin(rad))
            draw.line([(x1, y1), (x2, y2)], fill=0, width=3)
            draw.text((wx0 - 32, wy0 + 38), f"{weather.wind_dir_deg:03d}°/{weather.wind_speed_kt}kt", fill=0, font=self.f_xs)

        # Footer frequency strip
        fy = cy_max - 64
        draw.rounded_rectangle([14, fy, cw - 14, cy_max - 8], radius=6, fill=230, outline=0, width=2)
        draw.text((24, fy + 10), "ATIS: 120.730   DEL: 123.680   TWR: 135.180   ELEV: -13 ft", fill=0, font=self.f_mono)
        draw.text((24, fy + 34), "Hover 3 ft AGL  |  Ground Effect <= 24 ft (7.2 m)  |  Taxi 3-5 kt", fill=0, font=self.f_xs)
        return img

    def render_cabri_limits(self, orientation: Orientation = "landscape") -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "GUIMBAL CABRI G2 — KEY LIMITS", "OFFLINE")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["EHLE Map", "Flows", "WeakSpots", "Home"])

        rows = [
            ("Main Rotor", "Clockwise (above) -> Coll UP = RIGHT pedal, DOWN = LEFT"),
            ("NR Power-On", "515 - 540 RPM green arc (governed ~530 RPM)"),
            ("Normal Climb (VY)", "50 KIAS   |   Safe Climb Gate: 30 KIAS / 300 ft AGL"),
            ("Circuit Cruise", "70 KIAS @ 500 ft AMSL (EHLE south side)"),
            ("Best Glide / Range", "80 KIAS   |   Power-Off VNE: 110 KIAS"),
            ("Power-On VNE", "130 KIAS SL (-2 KIAS per 1,000 ft altitude)"),
            ("Max Hover Wind", "35 knots all-quadrant (strong Fenestron weathercock)"),
            ("Transverse Flow", "10 - 20 KIAS (vibration + right roll -> left cyclic)"),
            ("ETL Band", "16 - 24 KIAS (takeoff nose-up / final sink + right pedal)"),
            ("VRS Envelope", "<24 KIAS + >300 fpm descent + 20-100% power"),
        ]
        row_y = y + 8
        for k, v in rows:
            if row_y + 34 > cy_max:
                break
            draw.text((18, row_y), k, fill=0, font=self.f_b_sm)
            draw.text((195, row_y), v, fill=0, font=self.f_sm)
            draw.line([16, row_y + 28, cw - 16, row_y + 28], fill=190, width=1)
            row_y += 34
        return img

    def render_cabri_flows(self, orientation: Orientation = "portrait") -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "CABRI G2 — CRITICAL FLOWS", "OFFLINE")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["EHLE Map", "Limits", "WeakSpots", "Home"])
        flows = (
            "## HOVER ENGINE FAILURE\n"
            "- DO NOT lower collective.\n"
            "- Immediate LEFT pedal to stop right yaw.\n"
            "- Hold level attitude; cushion with up-collective before touchdown.\n\n"
            "## AUTOROTATION ENTRY\n"
            "- Collective FULL DOWN + LEFT pedal + aft cyclic to 50 KIAS (or 80 KIAS max range).\n"
            "- Check NR 515-540 RPM; gates at 500 / 300 ft; ~60 ft flare, level, cushion.\n\n"
            "## VRS RECOVERY\n"
            "- Forward cyclic past 24 KIAS BEFORE raising collective (or Vuichard: right cyclic + right pedal + up-collective).\n\n"
            "## SHORT-FINAL ETL LOSS (<16 KT)\n"
            "- Expect nose-down pitch & sink -> aft cyclic + up-collective + RIGHT pedal."
        )
        self._draw_wrapped(draw, flows, 18, y + 10, cw - 36, cy_max - 10, self.f_sm, 23)
        return img

    def render_weak_spots(self, progress: ProgressLog, orientation: Orientation = "portrait") -> Image.Image:
        img, draw, w, h = self._canvas(orientation)
        y = self._draw_header(draw, w, "WEAK SPOTS TO DRILL", f"{len(progress.weak_spots_to_drill)} ITEMS")
        cw, cy_max = self._draw_softkeys(draw, w, h, orientation, ["Quiz 10Q", "EHLE Map", "Limits", "Home"])
        cur_y = y + 14
        for idx, spot in enumerate(progress.weak_spots_to_drill or ["All clear!"], start=1):
            cur_y = self._draw_wrapped(draw, f"{idx}. {spot}", 18, cur_y, cw - 36, cy_max - 12, self.f_md, 25)
            cur_y += 10
        return img

    def render_idle_dashboard(self, progress: ProgressLog, weather: EhleWeather, battery_pct: int = 100) -> Image.Image:
        img, draw, w, h = self._canvas("landscape")
        y = self._draw_header(draw, w, "CABRI G2  •  EHLE FLIGHT DESK", f"DAY {progress.next_day}/37  |  {battery_pct}%")
        # Left pane: EHLE Active Runway & Weather
        draw.rounded_rectangle([16, y + 10, 390, h - 18], radius=8, outline=0, width=2)
        draw.rectangle([16, y + 10, 390, y + 54], fill=0)
        draw.text((28, y + 20), f"EHLE RWY {weather.active_rwy} ({weather.circuit_dir} SOUTH)", fill=255, font=self.f_b_md)
        info = (
            f"Wind: {weather.wind_dir_deg or 'VRB'}° / {weather.wind_speed_kt} kt\n"
            f"HW: {weather.headwind_kt:+.0f} kt  |  XW: {weather.crosswind_kt:.0f} kt {weather.crosswind_from}\n"
            f"QNH: {weather.qnh_hpa} hPa  |  DA: {weather.density_altitude_ft} ft\n"
            f"Temp: {weather.temp_c}/{weather.dewpoint_c}°C  |  {weather.visibility_str}\n\n"
            "ATIS 120.730  DEL 123.680\n"
            "TWR 135.180   ELEV -13 ft"
        )
        self._draw_wrapped(draw, info, 28, y + 68, 344, h - 26, self.f_mono, 26)

        # Right pane: Progress & Top Weak Spots
        draw.rounded_rectangle([406, y + 10, w - 16, h - 18], radius=8, outline=0, width=2)
        draw.text((422, y + 22), f"NEXT: DAY {progress.next_day}  ({len(progress.completed_days)}/37 DONE)", fill=0, font=self.f_b_md)
        draw.line([418, y + 54, w - 28, y + 54], fill=0, width=2)
        cur_y = y + 66
        for spot in (progress.weak_spots_to_drill[:4] or ["Ready for next flight!"]):
            cur_y = self._draw_wrapped(draw, f"- {spot}", 422, cur_y, w - 456, h - 42, self.f_sm, 22)
            cur_y += 8
        draw.text((422, h - 40), "Press any button or knob to wake", fill=90, font=self.f_xs)
        return img
```

- [ ] **Step 4: Run tests to verify they pass**

Run (from `server/`): `uv run pytest tests/test_epd_pack_and_renderer.py -v`
Expected: PASS (4 passed)

- [ ] **Step 5: Commit**

```bash
git add server/app/epd_pack.py server/app/renderer.py server/tests/test_epd_pack_and_renderer.py
git commit -m "feat(server): add 1-bit/4-gray EPD bit-packer and Pillow aviation renderer"
```

---

### Task 6: Offline Bundle Packer (Versioned SHA-256 Manifest + Pre-Rendered Quizzes)

**Files:**
- Create: `server/app/offline_packer.py`
- Test: `server/tests/test_offline_packer.py`

**Interfaces:**
- Consumes: `EinkRenderer` (`app.renderer`), `ProgressLog`, `LessonData`, `QuizData`, `EhleWeather`, `OfflineManifest`, `OfflineAssetEntry` (`app.models`).
- Produces:
  - `OfflinePacker(bundle_dir: Path, renderer: EinkRenderer)` with:
    - `build_bundle(progress: ProgressLog, weather: EhleWeather, lesson: LessonData, quizzes: list[QuizData]) -> OfflineManifest`
    - `get_manifest() -> OfflineManifest | None`
    - `get_asset_bytes(name: str) -> bytes` (safe filename validation, raises `FileNotFoundError`).

- [ ] **Step 1: Write the failing test `server/tests/test_offline_packer.py`**

```python
import json
from pathlib import Path
import pytest
from app.models import LessonData, ProgressLog, QuizData, QuizQuestion
from app.ehle_weather import parse_ehle_metar
from app.renderer import EinkRenderer
from app.offline_packer import OfflinePacker


def test_offline_packer_builds_hashed_assets_and_two_quizzes(tmp_path: Path):
    packer = OfflinePacker(tmp_path / "offline", EinkRenderer())
    progress = ProgressLog(completed_days=[1, 2, 3, 4, 5], next_day=6, weak_spots_to_drill=["Spot 1"])
    weather = parse_ehle_metar("EHLE 291325Z 23010KT 9999 FEW030 14/07 Q1016")
    lesson = LessonData(day=6, title="Day 6", markdown="Page 1\n\nPage 2", pages=["Page 1", "Page 2"])
    q = QuizData(
        topic="Offline Drill",
        questions=[
            QuizQuestion(
                id=1,
                stem="NR green arc?",
                options={"A": "400", "B": "515-540", "C": "600", "D": "300"},
                correct="B",
                explanation="515-540 RPM.",
                concept="NR arc",
            )
        ],
    )

    manifest = packer.build_bundle(progress, weather, lesson, [q, q])
    names = {a.name for a in manifest.assets}
    assert "ehle_circuit.epd" in names
    assert "cabri_limits.epd" in names
    assert "cabri_flows.epd" in names
    assert "weak_spots.epd" in names
    assert "idle_dashboard.epd" in names
    assert "lesson_p0.epd" in names and "lesson_p1.epd" in names
    assert "quiz_0.json" in names and "quiz_0_q0.epd" in names and "quiz_0_e0.epd" in names
    assert "quiz_1.json" in names

    meta = json.loads(packer.get_asset_bytes("quiz_0.json").decode("utf-8"))
    assert meta["questions"][0]["correct"] == "B"
    assert len(packer.get_asset_bytes("ehle_circuit.epd")) == 96000
    assert len(packer.get_asset_bytes("quiz_0_q0.epd")) == 48000

    with pytest.raises(FileNotFoundError):
        packer.get_asset_bytes("../secrets.txt")
```

- [ ] **Step 2: Run test to verify it fails**

Run (from `server/`): `uv run pytest tests/test_offline_packer.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/offline_packer.py`**

```python
import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path
from app.models import EhleWeather, LessonData, OfflineAssetEntry, OfflineManifest, ProgressLog, QuizData
from app.renderer import EinkRenderer

SAFE_ASSET_RE = re.compile(r"^[a-z0-9_]+\.(epd|json)$")


class OfflinePacker:
    def __init__(self, bundle_dir: Path, renderer: EinkRenderer):
        self.bundle_dir = bundle_dir
        self.renderer = renderer
        self.manifest_path = bundle_dir / "manifest.json"

    def _write_asset(self, name: str, data: bytes) -> OfflineAssetEntry:
        path = self.bundle_dir / name
        path.write_bytes(data)
        return OfflineAssetEntry(
            name=name,
            sha256=hashlib.sha256(data).hexdigest(),
            bytes=len(data),
        )

    def build_bundle(
        self,
        progress: ProgressLog,
        weather: EhleWeather,
        lesson: LessonData,
        quizzes: list[QuizData],
    ) -> OfflineManifest:
        self.bundle_dir.mkdir(parents=True, exist_ok=True)
        entries: list[OfflineAssetEntry] = []

        # Static + dynamic kneeboard diagrams
        entries.append(self._write_asset(
            "ehle_circuit.epd",
            self.renderer.encode(self.renderer.render_ehle_circuit_diagram(weather, "landscape"), "landscape", "4gray"),
        ))
        entries.append(self._write_asset(
            "cabri_limits.epd",
            self.renderer.encode(self.renderer.render_cabri_limits("landscape"), "landscape", "1bit"),
        ))
        entries.append(self._write_asset(
            "cabri_flows.epd",
            self.renderer.encode(self.renderer.render_cabri_flows("portrait"), "portrait", "1bit"),
        ))
        entries.append(self._write_asset(
            "weak_spots.epd",
            self.renderer.encode(self.renderer.render_weak_spots(progress, "portrait"), "portrait", "1bit"),
        ))
        entries.append(self._write_asset(
            "idle_dashboard.epd",
            self.renderer.encode(self.renderer.render_idle_dashboard(progress, weather, 100), "landscape", "4gray"),
        ))
        entries.append(self._write_asset(
            "ehle_atis.epd",
            self.renderer.encode(self.renderer.render_ehle_atis(weather, "landscape"), "landscape", "1bit"),
        ))

        # Cached lesson pages
        for idx in range(len(lesson.pages)):
            entries.append(self._write_asset(
                f"lesson_p{idx}.epd",
                self.renderer.encode(self.renderer.render_lesson_page(lesson, idx, "portrait"), "portrait", "1bit"),
            ))
        entries.append(self._write_asset(
            "lesson_meta.json",
            json.dumps({"day": lesson.day, "title": lesson.title, "pages": len(lesson.pages)}).encode("utf-8"),
        ))

        # Pre-rendered offline quizzes (question + explanation bitmaps)
        for qz_idx, quiz in enumerate(quizzes[:2]):
            meta_questions = []
            for q_idx, q in enumerate(quiz.questions):
                entries.append(self._write_asset(
                    f"quiz_{qz_idx}_q{q_idx}.epd",
                    self.renderer.encode(self.renderer.render_quiz_question(quiz, q_idx, "portrait"), "portrait", "1bit"),
                ))
                entries.append(self._write_asset(
                    f"quiz_{qz_idx}_e{q_idx}.epd",
                    self.renderer.encode(self.renderer.render_quiz_explanation(quiz, q_idx, q.correct, "portrait"), "portrait", "1bit"),
                ))
                meta_questions.append({"id": q.id, "correct": q.correct, "concept": q.concept})
            entries.append(self._write_asset(
                f"quiz_{qz_idx}.json",
                json.dumps({"id": f"offline_{qz_idx}", "topic": quiz.topic, "questions": meta_questions}).encode("utf-8"),
            ))

        version_hash = hashlib.sha256(
            "".join(f"{e.name}:{e.sha256}" for e in entries).encode("utf-8")
        ).hexdigest()[:12]
        manifest = OfflineManifest(
            version=version_hash,
            generated_at_utc=datetime.now(timezone.utc).isoformat(),
            assets=entries,
        )
        self.manifest_path.write_text(manifest.model_dump_json(indent=2), encoding="utf-8")
        return manifest

    def get_manifest(self) -> OfflineManifest | None:
        if not self.manifest_path.exists():
            return None
        return OfflineManifest.model_validate_json(self.manifest_path.read_text(encoding="utf-8"))

    def get_asset_bytes(self, name: str) -> bytes:
        if not SAFE_ASSET_RE.match(name):
            raise FileNotFoundError(name)
        path = self.bundle_dir / name
        if not path.exists():
            raise FileNotFoundError(name)
        return path.read_bytes()
```

- [ ] **Step 4: Run test to verify it passes**

Run (from `server/`): `uv run pytest tests/test_offline_packer.py -v`
Expected: PASS (1 passed)

- [ ] **Step 5: Commit**

```bash
git add server/app/offline_packer.py server/tests/test_offline_packer.py
git commit -m "feat(server): add versioned SHA-256 offline bundle packer"
```

---

### Task 7: FastAPI Server, Docker Deployment & Interactive Hardware Emulator (`/emulator`)

**Files:**
- Create: `server/app/main.py`
- Create: `server/app/static/emulator.html`
- Create: `server/Dockerfile`
- Create: `server/docker-compose.yml`
- Test: `server/tests/test_api_and_emulator.py`

**Interfaces:**
- Consumes: All modules from Tasks 1–6 (`config`, `models`, `upstream_sync`, `github_sync`, `ehle_weather`, `gemini_service`, `epd_pack`, `renderer`, `offline_packer`).
- Produces:
  - `create_app(settings: Settings | None = None) -> FastAPI`
  - Authenticated `/api/v1/*` routes matching Spec Section 7.1.
  - `/debug/preview/{screen_id}` PNG preview endpoint.
  - `/emulator` Interactive Hardware Emulator page (pixel-exact `.epd` decoder, `S1–S4`, `HOME` short/long/double-click rotation, `EC11` rotary wheel/press, glowing `DFR0991` RGB PTT button with real browser microphone 16 kHz WAV upload + 16 kHz PCM speaker playback, simulated e-ink refresh cadence, and `Online / Offline` flight-bag toggle).

- [ ] **Step 1: Write the failing test `server/tests/test_api_and_emulator.py`**

```python
from pathlib import Path
from fastapi.testclient import TestClient
from app.config import Settings
from app.main import create_app


def _make_client(tmp_path: Path) -> tuple[TestClient, dict[str, str]]:
    settings = Settings(
        _env_file=None,
        device_token="secret-tok",
        gemini_api_key="",
        github_token="",
        data_dir=tmp_path,
        allow_mock_ai=True,
    )
    app = create_app(settings)
    return TestClient(app), {"Authorization": "Bearer secret-tok"}


def test_auth_rejects_missing_token(tmp_path: Path):
    client, _ = _make_client(tmp_path)
    resp = client.get("/api/v1/health")
    assert resp.status_code == 401


def test_core_endpoints_and_screen_frames(tmp_path: Path):
    client, headers = _make_client(tmp_path)

    health = client.get("/api/v1/health", headers=headers)
    assert health.status_code == 200
    assert health.json()["ok"] is True

    # Home screen binary .epd frame
    home = client.get("/api/v1/screen/home?orientation=portrait", headers=headers)
    assert home.status_code == 200
    assert len(home.content) == 48000
    assert home.headers["X-Pixel-Format"] == "1bit"

    # EHLE circuit 4-gray binary frame
    circuit = client.get("/api/v1/screen/ehle_circuit?orientation=landscape", headers=headers)
    assert circuit.status_code == 200
    assert len(circuit.content) == 96000
    assert circuit.headers["X-Pixel-Format"] == "4gray"

    # Lesson prepare + render + complete
    prep = client.post("/api/v1/lesson/prepare", json={"force_refresh": False}, headers=headers)
    assert prep.status_code == 200 and prep.json()["pages"] >= 1
    lp = client.get("/api/v1/screen/lesson?orientation=portrait&page=0", headers=headers)
    assert lp.status_code == 200 and len(lp.content) == 48000

    # Quiz generate + question + explanation + submit
    qz = client.post("/api/v1/quiz/generate", json={"count": 4}, headers=headers)
    assert qz.status_code == 200
    qid = qz.json()["quiz_id"]
    qq = client.get(f"/api/v1/screen/quiz_q?quiz_id={qid}&page=0&orientation=portrait", headers=headers)
    assert qq.status_code == 200 and len(qq.content) == 48000
    qe = client.get(f"/api/v1/screen/quiz_e?quiz_id={qid}&page=0&chosen=B&orientation=portrait", headers=headers)
    assert qe.status_code == 200 and len(qe.content) == 48000
    sub = client.post(
        "/api/v1/quiz/submit",
        json={"topic": "Day 6 Drill", "score": "3/4", "missed_concepts": ["ETL blowback"]},
        headers=headers,
    )
    assert sub.status_code == 200 and sub.json()["ok"] is True

    # PTT voice upload + PCM audio playback
    ptt = client.post("/api/v1/voice/ptt?mode=rt_drill", content=b"RIFF0000WAVE", headers=headers)
    assert ptt.status_code == 200
    audio_id = ptt.json()["audio_id"]
    pcm = client.get(f"/api/v1/audio/{audio_id}", headers=headers)
    assert pcm.status_code == 200 and len(pcm.content) > 0 and len(pcm.content) % 2 == 0

    # Offline bundle manifest & asset download
    man = client.get("/api/v1/offline/manifest", headers=headers)
    assert man.status_code == 200 and len(man.json()["assets"]) >= 8
    asset = client.get("/api/v1/offline/asset/ehle_circuit.epd", headers=headers)
    assert asset.status_code == 200 and len(asset.content) == 96000

    # Debug PNG preview & Emulator HTML
    png = client.get("/debug/preview/ehle_circuit?orientation=landscape")
    assert png.status_code == 200 and png.content.startswith(b"\x89PNG")
    emu = client.get("/emulator")
    assert emu.status_code == 200 and "Cabri G2 Hardware Emulator" in emu.text
```

- [ ] **Step 2: Run tests to verify they fail**

Run (from `server/`): `uv run pytest tests/test_api_and_emulator.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `server/app/main.py`, `server/app/static/emulator.html`, `server/Dockerfile`, and `server/docker-compose.yml`**

Write `server/app/main.py`:
```python
import io
import uuid
from pathlib import Path
from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import HTMLResponse, Response
from app.config import Settings, get_settings
from app.ehle_weather import EhleWeatherService
from app.gemini_service import GeminiCoachService
from app.github_sync import GithubSyncService
from app.models import (
    LessonCompleteRequest,
    LessonData,
    LessonPrepareRequest,
    Orientation,
    PixelFormat,
    ProgressLog,
    QuizData,
    QuizGenerateRequest,
    QuizHistoryItem,
    QuizSubmitRequest,
)
from app.offline_packer import OfflinePacker
from app.renderer import EinkRenderer
from app.upstream_sync import UpstreamSyncService

STATIC_DIR = Path(__file__).parent / "static"


def create_app(settings: Settings | None = None) -> FastAPI:
    cfg = settings or get_settings()
    cfg.data_dir.mkdir(parents=True, exist_ok=True)

    app = FastAPI(title="Cabri G2 E-Ink Bridge", version="0.1.0")
    renderer = EinkRenderer()
    upstream = UpstreamSyncService(cfg.github_repo, cfg.data_dir)
    github = GithubSyncService(cfg.github_repo, cfg.github_token, cfg.data_dir)
    weather_svc = EhleWeatherService(cfg.data_dir, cfg.ehle_metar_cache_seconds)
    gemini = GeminiCoachService(cfg.gemini_api_key, cfg.gemini_model, cfg.gemini_tts_model, cfg.allow_mock_ai)
    packer = OfflinePacker(cfg.data_dir / "offline_bundle", renderer)

    state: dict = {
        "lesson": None,
        "quizzes": {},      # quiz_id -> QuizData
        "ptt_replies": {},  # reply_id -> {title, pages, audio_id}
        "audio_clips": {},  # audio_id -> bytes (16kHz 16-bit mono PCM)
    }

    def require_token(authorization: str | None = Header(default=None)) -> None:
        if authorization != f"Bearer {cfg.device_token}":
            raise HTTPException(status_code=401, detail="Invalid or missing bearer token")

    async def _get_context() -> tuple[ProgressLog, str]:
        default_prog, instructions = await upstream.get_instructions_and_default()
        progress = await github.pull_progress(default_prog)
        return progress, instructions

    def _frame_response(
        img,
        orientation: Orientation,
        pixel_format: PixelFormat,
        total_pages: int = 1,
        audio_id: str = "",
    ) -> Response:
        raw = renderer.encode(img, orientation, pixel_format)
        return Response(
            content=raw,
            media_type="application/octet-stream",
            headers={
                "X-Pixel-Format": pixel_format,
                "X-Orientation": orientation,
                "X-Total-Pages": str(total_pages),
                "X-Audio-Id": audio_id,
            },
        )

    @app.get("/api/v1/health", dependencies=[Depends(require_token)])
    async def health():
        progress, _ = await _get_context()
        wx = await weather_svc.get_weather()
        man = packer.get_manifest()
        return {
            "ok": True,
            "next_day": progress.next_day,
            "completed_count": len(progress.completed_days),
            "ehle_rwy": f"{wx.active_rwy} {wx.circuit_dir}",
            "offline_bundle_version": man.version if man else None,
        }

    @app.post("/api/v1/lesson/prepare", dependencies=[Depends(require_token)])
    async def lesson_prepare(req: LessonPrepareRequest):
        progress, instructions = await _get_context()
        cached: LessonData | None = state["lesson"]
        if not req.force_refresh and cached and cached.day == progress.next_day:
            return {"day": cached.day, "title": cached.title, "pages": len(cached.pages), "cached": True}
        lesson = await gemini.generate_lesson(progress, instructions)
        state["lesson"] = lesson
        return {"day": lesson.day, "title": lesson.title, "pages": len(lesson.pages), "cached": False}

    @app.post("/api/v1/lesson/complete", dependencies=[Depends(require_token)])
    async def lesson_complete(req: LessonCompleteRequest):
        progress, _ = await _get_context()
        updated = progress.model_copy(
            update={
                "completed_days": sorted(set(progress.completed_days) | {req.day}),
                "next_day": max(progress.next_day, req.day + 1),
            }
        )
        merged, synced = await github.push_progress(updated)
        state["lesson"] = None
        return {"ok": True, "next_day": merged.next_day, "synced_github": synced}

    @app.post("/api/v1/quiz/generate", dependencies=[Depends(require_token)])
    async def quiz_generate(req: QuizGenerateRequest):
        progress, instructions = await _get_context()
        quiz = await gemini.generate_quiz(progress, instructions, count=req.count)
        quiz_id = uuid.uuid4().hex[:10]
        state["quizzes"][quiz_id] = quiz
        return {
            "quiz_id": quiz_id,
            "topic": quiz.topic,
            "question_count": len(quiz.questions),
            "questions": [{"id": q.id, "correct": q.correct, "concept": q.concept} for q in quiz.questions],
        }

    @app.post("/api/v1/quiz/submit", dependencies=[Depends(require_token)])
    async def quiz_submit(req: QuizSubmitRequest):
        progress, _ = await _get_context()
        updated = progress.model_copy(
            update={
                "quiz_history": [*progress.quiz_history, QuizHistoryItem(topic=req.topic, score=req.score)],
                "weak_spots_to_drill": [*progress.weak_spots_to_drill, *req.missed_concepts],
            }
        )
        merged, synced = await github.push_progress(updated)
        return {"ok": True, "synced_github": synced, "weak_spots_count": len(merged.weak_spots_to_drill)}

    @app.post("/api/v1/voice/ptt", dependencies=[Depends(require_token)])
    async def voice_ptt(request: Request, mode: str = Query(default="coach")):
        wav_bytes = await request.body()
        progress, instructions = await _get_context()
        reply_text, pages = await gemini.answer_voice_ptt(wav_bytes, mode, progress, instructions)
        pcm = await gemini.synthesize_pcm16(reply_text)
        reply_id = uuid.uuid4().hex[:10]
        audio_id = uuid.uuid4().hex[:10]
        state["audio_clips"][audio_id] = pcm
        state["ptt_replies"][reply_id] = {
            "title": "EHLE RT DRILL" if mode == "rt_drill" else "COACH REPLY",
            "pages": pages,
            "audio_id": audio_id,
        }
        return {
            "reply_id": reply_id,
            "pages": len(pages),
            "transcript_summary": reply_text[:180],
            "audio_id": audio_id,
        }

    @app.get("/api/v1/ehle/atis", dependencies=[Depends(require_token)])
    async def ehle_atis(include_audio: bool = False, force_refresh: bool = False):
        wx = await weather_svc.get_weather(force_refresh=force_refresh)
        audio_id = ""
        if include_audio:
            pcm = await gemini.synthesize_pcm16(wx.atis_script)
            audio_id = f"atis_{wx.observed_utc}"
            state["audio_clips"][audio_id] = pcm
        return {**wx.model_dump(), "audio_id": audio_id}

    @app.get("/api/v1/audio/{audio_id}", dependencies=[Depends(require_token)])
    async def get_audio(audio_id: str):
        pcm = state["audio_clips"].get(audio_id)
        if pcm is None:
            raise HTTPException(status_code=404, detail="Audio clip not found")
        return Response(content=pcm, media_type="application/octet-stream")

    async def _render_screen_image(
        screen_id: str,
        orientation: Orientation,
        page: int,
        quiz_id: str,
        chosen: str,
        reply_id: str,
        battery: int,
        online: bool,
    ):
        progress, instructions = await _get_context()
        wx = await weather_svc.get_weather()

        if screen_id == "home":
            return renderer.render_home(progress, wx, orientation, online=online, battery_pct=battery), "1bit", 1, ""
        if screen_id == "lesson":
            lesson: LessonData | None = state["lesson"]
            if lesson is None or lesson.day != progress.next_day:
                lesson = await gemini.generate_lesson(progress, instructions)
                state["lesson"] = lesson
            return renderer.render_lesson_page(lesson, page, orientation), "1bit", len(lesson.pages), ""
        if screen_id == "quiz_q":
            quiz: QuizData | None = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            return renderer.render_quiz_question(quiz, page, orientation, selected_opt=(chosen or None)), "1bit", len(quiz.questions), ""
        if screen_id == "quiz_e":
            quiz = state["quizzes"].get(quiz_id)
            if not quiz:
                raise HTTPException(status_code=404, detail="Quiz not found")
            return renderer.render_quiz_explanation(quiz, page, chosen or "A", orientation), "1bit", len(quiz.questions), ""
        if screen_id == "ptt":
            rep = state["ptt_replies"].get(reply_id)
            if not rep:
                raise HTTPException(status_code=404, detail="PTT reply not found")
            pages = rep["pages"]
            idx = max(0, min(page, len(pages) - 1))
            return renderer.render_ptt_reply(rep["title"], pages[idx], idx, len(pages), orientation), "1bit", len(pages), rep["audio_id"]
        if screen_id == "ehle_atis":
            return renderer.render_ehle_atis(wx, orientation), "1bit", 1, ""
        if screen_id == "ehle_circuit":
            return renderer.render_ehle_circuit_diagram(wx, orientation), "4gray", 1, ""
        if screen_id == "cabri_limits":
            return renderer.render_cabri_limits(orientation), "1bit", 1, ""
        if screen_id == "cabri_flows":
            return renderer.render_cabri_flows(orientation), "1bit", 1, ""
        if screen_id == "weak_spots":
            return renderer.render_weak_spots(progress, orientation), "1bit", 1, ""
        if screen_id == "idle":
            return renderer.render_idle_dashboard(progress, wx, battery), "4gray", 1, ""
        raise HTTPException(status_code=404, detail=f"Unknown screen_id: {screen_id}")

    @app.get("/api/v1/screen/{screen_id}", dependencies=[Depends(require_token)])
    async def get_screen(
        screen_id: str,
        orientation: Orientation = "portrait",
        page: int = 0,
        quiz_id: str = "",
        chosen: str = "",
        reply_id: str = "",
        battery: int = 100,
        online: bool = True,
    ):
        img, fmt, total_pages, audio_id = await _render_screen_image(
            screen_id, orientation, page, quiz_id, chosen, reply_id, battery, online
        )
        return _frame_response(img, orientation, fmt, total_pages=total_pages, audio_id=audio_id)

    @app.get("/api/v1/offline/manifest", dependencies=[Depends(require_token)])
    async def offline_manifest(rebuild: bool = False):
        man = None if rebuild else packer.get_manifest()
        if man is None:
            progress, instructions = await _get_context()
            wx = await weather_svc.get_weather()
            lesson = state["lesson"] or await gemini.generate_lesson(progress, instructions)
            state["lesson"] = lesson
            q1 = await gemini.generate_quiz(progress, instructions, count=10)
            q2 = await gemini.generate_quiz(progress, instructions, count=10)
            man = packer.build_bundle(progress, wx, lesson, [q1, q2])
        return man

    @app.get("/api/v1/offline/asset/{name}", dependencies=[Depends(require_token)])
    async def offline_asset(name: str):
        try:
            data = packer.get_asset_bytes(name)
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="Offline asset not found")
        media = "application/json" if name.endswith(".json") else "application/octet-stream"
        return Response(content=data, media_type=media)

    @app.get("/debug/preview/{screen_id}")
    async def debug_preview(screen_id: str, orientation: Orientation = "portrait", page: int = 0):
        img, _, _, _ = await _render_screen_image(screen_id, orientation, page, "", "", "", 95, True)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        return Response(content=buf.getvalue(), media_type="image/png")

    @app.get("/emulator", response_class=HTMLResponse)
    async def emulator_page():
        html = (STATIC_DIR / "emulator.html").read_text(encoding="utf-8")
        return HTMLResponse(html.replace("__DEFAULT_TOKEN__", cfg.device_token))

    return app


app = create_app()
```

Write `server/app/static/emulator.html`:
```html
<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0" />
  <title>Cabri G2 Hardware Emulator</title>
  <style>
    :root { --bg:#12161c; --shell:#232830; --ink-bg:#ecebe4; --accent:#22d3ee; }
    * { box-sizing:border-box; font-family: system-ui, -apple-system, sans-serif; }
    body { margin:0; background:var(--bg); color:#e6edf3; display:flex; flex-direction:column; align-items:center; padding:16px; gap:14px; }
    .toolbar { display:flex; flex-wrap:wrap; gap:10px; align-items:center; background:#1b2028; padding:10px 14px; border-radius:10px; border:1px solid #30363d; }
    .toolbar label { font-size:13px; display:flex; align-items:center; gap:6px; }
    .toolbar input[type=text] { background:#0d1117; color:#fff; border:1px solid #30363d; border-radius:6px; padding:4px 8px; width:140px; }
    .toolbar button { background:#2d333b; color:#fff; border:1px solid #444c56; border-radius:6px; padding:5px 10px; cursor:pointer; }
    .device { background:var(--shell); border-radius:18px; padding:16px; box-shadow:0 20px 50px rgba(0,0,0,.6); display:flex; gap:14px; border:2px solid #39404b; transition:all .2s; }
    .device.portrait { flex-direction:column; align-items:center; }
    .device.landscape { flex-direction:row; align-items:center; }
    .screen-frame { background:#111; padding:8px; border-radius:8px; position:relative; }
    canvas { display:block; background:var(--ink-bg); image-rendering:pixelated; border-radius:2px; }
    .flash { animation: epdflash 0.35s ease; }
    @keyframes epdflash { 0%{filter:invert(1);} 50%{filter:invert(.3);} 100%{filter:none;} }
    .bezel { display:flex; gap:10px; align-items:center; justify-content:center; }
    .device.portrait .bezel { flex-direction:column; width:480px; }
    .device.landscape .bezel { flex-direction:row; height:480px; }
    .softkeys { display:flex; gap:10px; }
    .device.portrait .softkeys { flex-direction:row; width:100%; justify-content:space-between; }
    .device.landscape .softkeys { flex-direction:column; height:100%; justify-content:space-around; }
    .btn { background:#323944; color:#f0f6fc; border:2px solid #4d5665; border-radius:8px; padding:10px 14px; font-weight:700; cursor:pointer; min-width:96px; }
    .btn:active { transform:scale(.96); background:#444d5c; }
    .aux { display:flex; gap:12px; align-items:center; justify-content:center; }
    .device.landscape .aux { flex-direction:column; }
    .ptt { width:58px; height:58px; border-radius:12px; border:3px solid #555; font-weight:800; cursor:pointer; background:#1c3b29; color:#fff; box-shadow:0 0 12px #22c55e88; }
    .ptt.recording { background:#b91c1c; box-shadow:0 0 18px #ef4444; }
    .ptt.thinking { background:#0e7490; box-shadow:0 0 18px #22d3ee; }
    .encoder { display:flex; gap:4px; align-items:center; background:#181c22; padding:6px; border-radius:999px; border:2px solid #4d5665; }
    .encoder button { width:34px; height:34px; border-radius:50%; border:none; background:#323944; color:#fff; font-weight:700; cursor:pointer; }
    .log { width:820px; max-width:96vw; background:#0d1117; border:1px solid #30363d; border-radius:8px; padding:10px; font-family:monospace; font-size:12px; height:120px; overflow:auto; color:#8b949e; }
  </style>
</head>
<body>
  <div class="toolbar">
    <strong>Cabri G2 Hardware Emulator</strong>
    <label>Token <input id="tokenInput" type="text" value="__DEFAULT_TOKEN__" /></label>
    <label><input id="offlineToggle" type="checkbox" /> Offline Flight-Bag Mode</label>
    <label><input id="simFlash" type="checkbox" checked /> Sim E-Ink Flash</label>
    <button id="syncOfflineBtn">Sync Offline Pack</button>
    <button id="flipBtn">Rotate 90° (2x HOME)</button>
    <button id="idleBtn">Sleep / Desk Idle</button>
  </div>

  <div id="device" class="device portrait">
    <div class="screen-frame">
      <canvas id="epdCanvas" width="480" height="800"></canvas>
    </div>
    <div class="bezel">
      <div class="softkeys">
        <button class="btn" data-sk="0">S1 / A</button>
        <button class="btn" data-sk="1">S2 / B</button>
        <button class="btn" data-sk="2">S3 / C</button>
        <button class="btn" data-sk="3">S4 / D</button>
      </div>
      <div class="aux">
        <button id="pttBtn" class="ptt" title="Hold to speak">PTT</button>
        <button id="homeBtn" class="btn" style="min-width:74px;">HOME</button>
        <div class="encoder" title="EC11 Rotary Encoder">
          <button id="encCCW">↺</button>
          <button id="encPush">◎</button>
          <button id="encCW">↻</button>
        </div>
      </div>
    </div>
  </div>

  <div id="log" class="log"></div>

<script>
const GRAY = [18, 96, 178, 236];
const state = {
  screen: "home",
  orientation: "portrait",
  page: 0,
  totalPages: 1,
  quizId: "",
  quizMeta: null,
  quizCorrectCount: 0,
  quizMissed: [],
  chosen: "",
  replyId: "",
  audioId: "",
  rtMode: false,
  offline: false,
  offlineCache: {},
  pendingSync: [],
};

const canvas = document.getElementById("epdCanvas");
const ctx = canvas.getContext("2d");
const deviceEl = document.getElementById("device");
const pttBtn = document.getElementById("pttBtn");
const logEl = document.getElementById("log");

function log(msg) {
  const ts = new Date().toLocaleTimeString();
  logEl.innerHTML = `[${ts}] ${msg}<br/>` + logEl.innerHTML;
}

function authHeaders() {
  return { Authorization: "Bearer " + document.getElementById("tokenInput").value.trim() };
}

function renderPackedEpd(bytes, pixelFormat, targetOrientation) {
  // Decode physical 800x480 panel bytes
  const panel = new Uint8ClampedArray(800 * 480);
  if (pixelFormat === "4gray") {
    let idx = 0;
    for (let i = 0; i < bytes.length; i++) {
      const b = bytes[i];
      panel[idx++] = GRAY[(b >> 6) & 3];
      panel[idx++] = GRAY[(b >> 4) & 3];
      panel[idx++] = GRAY[(b >> 2) & 3];
      panel[idx++] = GRAY[b & 3];
    }
  } else {
    let idx = 0;
    for (let i = 0; i < bytes.length; i++) {
      const b = bytes[i];
      for (let bit = 7; bit >= 0; bit--) {
        panel[idx++] = ((b >> bit) & 1) ? GRAY[3] : GRAY[0];
      }
    }
  }

  const w = targetOrientation === "portrait" ? 480 : 800;
  const h = targetOrientation === "portrait" ? 800 : 480;
  canvas.width = w;
  canvas.height = h;
  deviceEl.className = "device " + targetOrientation;
  const imgData = ctx.createImageData(w, h);
  for (let py = 0; py < 480; py++) {
    for (let px = 0; px < 800; px++) {
      const v = panel[py * 800 + px];
      let dx = px, dy = py;
      if (targetOrientation === "portrait") {
        // Inverse of ROTATE_90 CCW: portrait (x, y) mapped to panel (y, 479-x)
        dx = 479 - py;
        dy = px;
      }
      const o = (dy * w + dx) * 4;
      imgData.data[o] = v;
      imgData.data[o + 1] = v;
      imgData.data[o + 2] = Math.max(0, v - 6);
      imgData.data[o + 3] = 255;
    }
  }
  ctx.putImageData(imgData, 0, 0);
  if (document.getElementById("simFlash").checked) {
    canvas.classList.remove("flash");
    void canvas.offsetWidth;
    canvas.classList.add("flash");
  }
}

async function fetchScreen(screenId, extra = {}) {
  state.screen = screenId;
  if (state.offline) {
    return renderOfflineScreen(screenId);
  }
  const params = new URLSearchParams({
    orientation: state.orientation,
    page: String(state.page),
    quiz_id: state.quizId,
    chosen: state.chosen,
    reply_id: state.replyId,
    online: "true",
    ...extra,
  });
  const resp = await fetch(`/api/v1/screen/${screenId}?${params}`, { headers: authHeaders() });
  if (!resp.ok) { log(`Screen error ${resp.status}`); return; }
  const fmt = resp.headers.get("X-Pixel-Format") || "1bit";
  state.totalPages = parseInt(resp.headers.get("X-Total-Pages") || "1", 10);
  state.audioId = resp.headers.get("X-Audio-Id") || "";
  const buf = new Uint8Array(await resp.arrayBuffer());
  renderPackedEpd(buf, fmt, state.orientation);
  log(`Rendered ${screenId} (${state.orientation}, ${fmt}, ${buf.length}B, page ${state.page + 1}/${state.totalPages})`);
}

function renderOfflineScreen(screenId) {
  const map = {
    ehle_circuit: ["ehle_circuit.epd", "4gray", "landscape"],
    cabri_limits: ["cabri_limits.epd", "1bit", "landscape"],
    cabri_flows: ["cabri_flows.epd", "1bit", "portrait"],
    weak_spots: ["weak_spots.epd", "1bit", "portrait"],
    ehle_atis: ["ehle_atis.epd", "1bit", "landscape"],
    idle: ["idle_dashboard.epd", "4gray", "landscape"],
    home: ["idle_dashboard.epd", "4gray", "landscape"],
    lesson: [`lesson_p${state.page}.epd`, "1bit", "portrait"],
    quiz_q: [`quiz_0_q${state.page}.epd`, "1bit", "portrait"],
    quiz_e: [`quiz_0_e${state.page}.epd`, "1bit", "portrait"],
  };
  const entry = map[screenId] || map.idle;
  const asset = state.offlineCache[entry[0]];
  if (!asset) { log(`Offline asset ${entry[0]} not cached yet — click Sync Offline Pack first!`); return; }
  state.orientation = entry[2];
  renderPackedEpd(asset, entry[1], entry[2]);
  log(`[OFFLINE] Rendered ${entry[0]}`);
}

async function syncOfflinePack() {
  log("Downloading offline bundle from bridge...");
  const mResp = await fetch("/api/v1/offline/manifest", { headers: authHeaders() });
  if (!mResp.ok) { log(`Manifest error ${mResp.status}`); return; }
  const man = await mResp.json();
  for (const a of man.assets) {
    const r = await fetch(`/api/v1/offline/asset/${a.name}`, { headers: authHeaders() });
    if (a.name.endsWith(".json")) {
      state.offlineCache[a.name] = await r.json();
    } else {
      state.offlineCache[a.name] = new Uint8Array(await r.arrayBuffer());
    }
  }
  log(`Offline bundle v${man.version} synced (${man.assets.length} assets).`);
}

async function playPcmAudio(audioId) {
  if (!audioId) { log("No audio clip available for this screen."); return; }
  const resp = await fetch(`/api/v1/audio/${audioId}`, { headers: authHeaders() });
  if (!resp.ok) { log("Audio fetch failed"); return; }
  const raw = new Int16Array(await resp.arrayBuffer());
  const actx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
  const buf = actx.createBuffer(1, raw.length, 16000);
  const ch = buf.getChannelData(0);
  for (let i = 0; i < raw.length; i++) ch[i] = raw[i] / 32768;
  const src = actx.createBufferSource();
  src.buffer = buf;
  src.connect(actx.destination);
  src.start();
  log(`Playing 16kHz PCM audio (${(raw.length / 16000).toFixed(1)}s)`);
}

async function startQuiz(count = 10) {
  state.page = 0; state.quizCorrectCount = 0; state.quizMissed = []; state.chosen = "";
  state.orientation = "portrait";
  if (state.offline) {
    state.quizMeta = state.offlineCache["quiz_0.json"];
    return fetchScreen("quiz_q");
  }
  log(`Generating ${count}Q quiz...`);
  const resp = await fetch("/api/v1/quiz/generate", {
    method: "POST",
    headers: { ...authHeaders(), "Content-Type": "application/json" },
    body: JSON.stringify({ count }),
  });
  const data = await resp.json();
  state.quizId = data.quiz_id;
  state.quizMeta = data;
  await fetchScreen("quiz_q");
}

async function handleSoftkey(idx) {
  if (state.screen === "home") {
    if (idx === 0) { state.orientation = "portrait"; state.page = 0; if (!state.offline) await fetch("/api/v1/lesson/prepare", { method:"POST", headers:{...authHeaders(),"Content-Type":"application/json"}, body:"{}" }); await fetchScreen("lesson"); }
    if (idx === 1) await startQuiz(10);
    if (idx === 2) { state.orientation = "landscape"; await fetchScreen("ehle_atis"); }
    if (idx === 3) { state.orientation = "landscape"; await fetchScreen("ehle_circuit"); }
  } else if (state.screen === "lesson") {
    if (idx === 0 && state.page > 0) { state.page--; await fetchScreen("lesson"); }
    if (idx === 1 && state.page + 1 < state.totalPages) { state.page++; await fetchScreen("lesson"); }
    if (idx === 2) await startQuiz(10);
    if (idx === 3 && !state.offline) {
      const h = await (await fetch("/api/v1/health", { headers: authHeaders() })).json();
      await fetch("/api/v1/lesson/complete", { method:"POST", headers:{...authHeaders(),"Content-Type":"application/json"}, body: JSON.stringify({ day: h.next_day }) });
      log(`Marked Day ${h.next_day} complete!`);
      state.orientation = "portrait";
      await fetchScreen("home");
    }
  } else if (state.screen === "quiz_q") {
    const letter = ["A", "B", "C", "D"][idx];
    state.chosen = letter;
    const q = state.quizMeta?.questions?.[state.page];
    if (q) {
      if (letter === q.correct) state.quizCorrectCount++;
      else state.quizMissed.push(q.concept);
    }
    await fetchScreen("quiz_e");
  } else if (state.screen === "quiz_e") {
    if (idx === 0) {
      const total = state.quizMeta?.questions?.length || 1;
      if (state.page + 1 < total) { state.page++; state.chosen = ""; await fetchScreen("quiz_q"); }
      else {
        const payload = { topic: state.quizMeta.topic, score: `${state.quizCorrectCount}/${total}`, missed_concepts: state.quizMissed };
        if (state.offline) { state.pendingSync.push(payload); log(`Queued offline quiz score: ${payload.score}`); }
        else { await fetch("/api/v1/quiz/submit", { method:"POST", headers:{...authHeaders(),"Content-Type":"application/json"}, body: JSON.stringify(payload) }); log(`Submitted quiz score: ${payload.score}`); }
        state.orientation = "portrait"; await fetchScreen("home");
      }
    }
    if (idx === 2) { state.orientation = "portrait"; await fetchScreen("weak_spots"); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else if (state.screen === "ehle_atis") {
    if (idx === 0 && !state.offline) {
      const data = await (await fetch("/api/v1/ehle/atis?include_audio=true", { headers: authHeaders() })).json();
      await playPcmAudio(data.audio_id);
    }
    if (idx === 1 && !state.offline) { await fetch("/api/v1/ehle/atis?force_refresh=true", { headers: authHeaders() }); await fetchScreen("ehle_atis"); }
    if (idx === 2) { state.orientation = "landscape"; await fetchScreen("ehle_circuit"); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else if (state.screen === "ehle_circuit") {
    if (idx === 0) { state.orientation = "landscape"; await fetchScreen("cabri_limits"); }
    if (idx === 1) { state.orientation = "portrait"; await fetchScreen("cabri_flows"); }
    if (idx === 2) { state.orientation = "landscape"; await fetchScreen("ehle_atis"); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else if (state.screen === "cabri_limits") {
    if (idx === 0) { state.orientation = "landscape"; await fetchScreen("ehle_circuit"); }
    if (idx === 1) { state.orientation = "portrait"; await fetchScreen("cabri_flows"); }
    if (idx === 2) { state.orientation = "portrait"; await fetchScreen("weak_spots"); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else if (state.screen === "cabri_flows") {
    if (idx === 0) { state.orientation = "landscape"; await fetchScreen("ehle_circuit"); }
    if (idx === 1) { state.orientation = "landscape"; await fetchScreen("cabri_limits"); }
    if (idx === 2) { state.orientation = "portrait"; await fetchScreen("weak_spots"); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else if (state.screen === "ptt") {
    if (idx === 0) await playPcmAudio(state.audioId);
    if (idx === 1 && state.page + 1 < state.totalPages) { state.page++; await fetchScreen("ptt"); }
    if (idx === 2) { state.rtMode = !state.rtMode; log(`PTT Mode -> ${state.rtMode ? "EHLE RT Drill" : "Coach Q&A"}`); }
    if (idx === 3) { state.orientation = "portrait"; await fetchScreen("home"); }
  } else {
    state.orientation = "portrait";
    await fetchScreen("home");
  }
}

document.querySelectorAll(".btn[data-sk]").forEach(btn => {
  btn.addEventListener("click", () => handleSoftkey(parseInt(btn.dataset.sk, 10)));
});
document.getElementById("homeBtn").addEventListener("click", () => { state.orientation = "portrait"; state.page = 0; fetchScreen("home"); });
document.getElementById("flipBtn").addEventListener("click", () => { state.orientation = state.orientation === "portrait" ? "landscape" : "portrait"; fetchScreen(state.screen); });
document.getElementById("idleBtn").addEventListener("click", () => { state.orientation = "landscape"; fetchScreen("idle"); });
document.getElementById("syncOfflineBtn").addEventListener("click", syncOfflinePack);
document.getElementById("offlineToggle").addEventListener("change", (e) => { state.offline = e.target.checked; log(`Mode: ${state.offline ? "OFFLINE" : "ONLINE"}`); fetchScreen(state.screen); });
document.getElementById("encCW").addEventListener("click", () => { if (state.page + 1 < state.totalPages) { state.page++; fetchScreen(state.screen); } });
document.getElementById("encCCW").addEventListener("click", () => { if (state.page > 0) { state.page--; fetchScreen(state.screen); } });
document.getElementById("encPush").addEventListener("click", () => handleSoftkey(0));

// Real browser mic -> 16kHz WAV PTT upload
let mediaRec = null, chunks = [];
async function startPtt() {
  if (state.offline) { log("Wi-Fi required for live PTT coach."); return; }
  pttBtn.classList.add("recording");
  log("PTT keyed — listening...");
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    chunks = [];
    mediaRec = new MediaRecorder(stream);
    mediaRec.ondataavailable = (e) => chunks.push(e.data);
    mediaRec.start();
  } catch {
    log("Mic permission denied — will send demo PTT trigger on release.");
  }
}
async function stopPtt() {
  if (!pttBtn.classList.contains("recording")) return;
  pttBtn.classList.remove("recording");
  pttBtn.classList.add("thinking");
  let wavBytes = new Uint8Array([82,73,70,70,36,0,0,0,87,65,86,69,102,109,116,32,16,0,0,0,1,0,1,0,128,62,0,0,0,125,0,0,2,0,16,0,100,97,116,97,0,0,0,0]);
  if (mediaRec && mediaRec.state !== "inactive") {
    await new Promise((res) => { mediaRec.onstop = res; mediaRec.stop(); });
    mediaRec.stream.getTracks().forEach(t => t.stop());
    try {
      const rawBuf = await new Blob(chunks).arrayBuffer();
      const actx = new (window.AudioContext || window.webkitAudioContext)({ sampleRate: 16000 });
      const decoded = await actx.decodeAudioData(rawBuf);
      const mono = decoded.getChannelData(0);
      const pcmLen = mono.length * 2;
      const out = new ArrayBuffer(44 + pcmLen);
      const dv = new DataView(out);
      const ws = (o, s) => { for (let i = 0; i < s.length; i++) dv.setUint8(o + i, s.charCodeAt(i)); };
      ws(0, "RIFF"); dv.setUint32(4, 36 + pcmLen, true); ws(8, "WAVE");
      ws(12, "fmt "); dv.setUint32(16, 16, true); dv.setUint16(20, 1, true); dv.setUint16(22, 1, true);
      dv.setUint32(24, 16000, true); dv.setUint32(28, 32000, true); dv.setUint16(32, 2, true); dv.setUint16(34, 16, true);
      ws(36, "data"); dv.setUint32(40, pcmLen, true);
      for (let i = 0; i < mono.length; i++) {
        const s = Math.max(-1, Math.min(1, mono[i]));
        dv.setInt16(44 + i * 2, s < 0 ? s * 32768 : s * 32767, true);
      }
      wavBytes = new Uint8Array(out);
    } catch { log("Using fallback demo WAV payload."); }
  }
  const mode = state.rtMode ? "rt_drill" : "coach";
  const resp = await fetch(`/api/v1/voice/ptt?mode=${mode}`, {
    method: "POST",
    headers: { ...authHeaders(), "Content-Type": "audio/wav" },
    body: wavBytes,
  });
  const data = await resp.json();
  pttBtn.classList.remove("thinking");
  state.replyId = data.reply_id;
  state.audioId = data.audio_id;
  state.page = 0;
  state.orientation = "portrait";
  await fetchScreen("ptt");
  await playPcmAudio(data.audio_id);
}
pttBtn.addEventListener("mousedown", startPtt);
pttBtn.addEventListener("mouseup", stopPtt);
pttBtn.addEventListener("touchstart", (e) => { e.preventDefault(); startPtt(); });
pttBtn.addEventListener("touchend", (e) => { e.preventDefault(); stopPtt(); });

fetchScreen("home");
</script>
</body>
</html>
```

Write `server/Dockerfile`:
```dockerfile
FROM python:3.12-slim

RUN apt-get update && apt-get install -y --no-install-recommends \
    fonts-dejavu-core \
    && rm -rf /var/lib/apt/lists/*

WORKDIR /app
COPY pyproject.toml ./
COPY app ./app
RUN pip install --no-cache-dir .

ENV DATA_DIR=/data
ENV PORT=8742
EXPOSE 8742

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8742"]
```

Write `server/docker-compose.yml`:
```yaml
services:
  cabri-bridge:
    build: .
    container_name: cabri-bridge
    restart: unless-stopped
    ports:
      - "8742:8742"
    env_file:
      - .env
    volumes:
      - ./data:/data
```

- [ ] **Step 4: Run full test suite to verify everything passes**

Run (from `server/`): `uv run pytest -v`
Expected: PASS (all tests across all 6 test files green!)

- [ ] **Step 5: Commit**

```bash
git add server/app/main.py server/app/static/emulator.html server/Dockerfile server/docker-compose.yml server/tests/test_api_and_emulator.py
git commit -m "feat(server): add FastAPI bridge, Synology Docker setup, and hardware emulator"
```
