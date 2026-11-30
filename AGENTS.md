# AGENTS.md — Cabri G2 E-Ink Flight Coach (`cabri-learning`)

## Overview & Repository Role

`cabri-learning` implements the **Synology Docker Bridge (`cabri-bridge`)**, Pillow E-Ink bitmap renderer, interactive browser Hardware Emulator (`/emulator`), and design specifications for the **Guimbal Cabri G2 E-Ink Flight Coach Tablet** tailored to PPL(H) training at **Lelystad Airport (EHLE)**.

- **Hardware / Software Split:**
  - **Synology Docker Bridge (`server/`, implemented):** Python 3.12 + FastAPI + Pillow + `httpx` (`PORT=8742`, `DATA_DIR=/data`). Handles all Gemini API calls (lessons, quizzes, PTT multimodal audio coaching, TTS->16 kHz mono PCM), GitHub `progress_log.json` pull-merge-push (`yaroslawaalice-W/cabri-g2-coach`), upstream `data.js` sync, live EHLE METAR/TAF parsing (`RWY 05 LH` vs `RWY 23 RH` south-side circuit, wind/DA math), offline bundle packing, MSFS 2024 flight debrief storage, and 1-bit / 4-gray `.epd` frame packing.
  - **ESP32-S3 Firmware & Enclosure (`firmware/`, `enclosure/`, specified in `docs/superpowers/specs/` — Phase 2/3 hardware):** DFRobot FireBeetle 2 ESP32-S3-U (`16 MB Flash / 8 MB OPI PSRAM`), Waveshare 7.5" V2 800×480 E-Paper HAT, `PCF8574` 5-button bezel (`S1–S4`, `HOME`), `EC11` rotary encoder, `DFR0991` RGB PTT button, `SPM1423` PDM mic, `MAX98357A` I2S amp. No Gemini/GitHub secrets or layout engine live on the ESP32; it consumes pre-packed `.epd` frames and raw 16 kHz PCM over LAN HTTP.

## Directory Layout

```text
C:\code\cabri-learning\
├── AGENTS.md
├── .github\workflows\publish-docker.yml        # Runs pytest then publishes multi-arch (amd64/arm64) GHCR image on master
├── docs\superpowers\
│   ├── specs\2026-11-29-cabri-g2-eink-tablet-design.md
│   └── plans\2026-11-29-phase1-bridge-and-emulator.md
└── server\
    ├── pyproject.toml                           # uv / setuptools package `cabri-bridge`
    ├── Dockerfile                               # python:3.12-slim + fonts-dejavu-core
    ├── docker-compose.yml                       # Local Docker Compose (`./data:/data`, port 8742)
    ├── docker-compose.synology.yml              # Synology Container Manager GHCR Compose
    ├── .env.example                             # Template env vars (never commit real `.env`)
    ├── app\
    │   ├── main.py                              # FastAPI app factory `create_app`, auth, profiles, routes
    │   ├── config.py                            # Pydantic Settings (`DEVICE_TOKEN`, `GEMINI_*`, `GITHUB_*`, `DATA_DIR`)
    │   ├── models.py                            # Domain & MSFS Phase 2 Pydantic schemas
    │   ├── profiles.py                          # `ProfileStore`: isolated per-profile JSON directories
    │   ├── msfs_store.py                        # `MsfsFlightStore`: per-profile MSFS 2024 debrief store
    │   ├── checklists.py                        # 8 Cabri G2 checklists + per-profile `ChecklistStore`
    │   ├── github_sync.py                       # Safe pull-merge-push of `progress_log.json` (weak spots capped at 12)
    │   ├── upstream_sync.py                     # Fetches/caches `data.js` (`DEFAULT_PROGRESS`, `SKILL_INSTRUCTIONS`)
    │   ├── ehle_weather.py                      # AviationWeather.gov EHLE METAR parser + 10 min cache + ATIS script
    │   ├── gemini_service.py                    # Gemini lessons, `<quiz_json>` retry, PTT audio coaching + telemetry ctx
    │   ├── epd_pack.py                          # 800×480 panel rotation, 1-bit (48,000 B) & 4-gray (96,000 B) packing
    │   ├── renderer.py                          # Pure-Pillow e-ink screen & EHLE track renderer (`EinkRenderer`)
    │   ├── offline_packer.py                    # SHA-256 versioned offline `.epd` + `.json` bundle builder
    │   └── static\emulator.html                 # Browser hardware emulator (canvas decoder, softkeys, EC11, PTT mic)
    └── tests\                                   # Pytest suite (`test_*.py`)
```

## Development, Run & Test Commands (Windows PowerShell)

```powershell
# Run full test suite (always run from server/)
Set-Location C:\code\cabri-learning\server; uv run pytest -v

# Run a single test file
Set-Location C:\code\cabri-learning\server; uv run pytest tests/test_msfs_integration.py -v

# Run bridge locally (mock AI enabled when GEMINI_API_KEY is empty and ALLOW_MOCK_AI=true)
Set-Location C:\code\cabri-learning\server; uv run uvicorn app.main:app --host 0.0.0.0 --port 8742 --reload
```

- **Test Network Isolation Invariant:** Tests monkeypatch `httpx.AsyncClient.send` (`_block_outbound_async_http`) to prevent real outbound HTTP calls. When testing `GeminiCoachService` or `GithubSyncService` with `httpx.MockTransport`, pass an injected `httpx.AsyncClient(transport=httpx.MockTransport(...))` and allow `isinstance(self._transport, httpx.MockTransport)` if overriding `AsyncClient.send`.

## Authentication & Per-Profile Isolation Invariants

- **Bearer Auth:** Every `/api/v1/*` and `/debug/preview/*` route requires `Authorization: Bearer <DEVICE_TOKEN>` checked via constant-time `hmac.compare_digest`. Only `/` and `/emulator` are unauthenticated.
- **Profile Targeting:** Optional `X-Profile-Id: <profile_id>` header or `?profile=<profile_id>` query parameter targets a specific pilot profile (`alice` GitHub-synced by default, `sandbox` local JSON only, or custom profiles matching `^[a-z0-9][a-z0-9_-]{0,31}\Z`). When omitted, `cabri-bridge` uses `ProfileStore.active_profile_id`.
- **Per-Profile Directory Isolation (`data/profiles/<profile_id>/`):**
  - `progress_log.json` — isolated syllabus progress, quiz history, and `weak_spots_to_drill`
  - `checklists_state.json` — ticked checklist state
  - `offline_bundle/` — SHA-256 versioned `.epd` & `.json` offline assets
  - `msfs_flights/` — synced MSFS 2024 flight debrief JSONs (`<session_id>.json`)
  - **Never** cross-contaminate state across profiles (e.g., `sandbox` flights or checklists must never mutate `alice`).

## Pillow E-Ink Renderer & EPD Packing Invariants

- **Pure Pillow Only:** No headless Chromium, Cairo, or native SVG libraries (`Dockerfile` installs only `fonts-dejavu-core` on Linux; Windows falls back to Segoe UI / Arial / Consolas).
- **Physical Panel vs Logical Orientation:**
  - Physical panel is **`800×480`** (`landscape`).
  - Logical `portrait` canvas is **`480×800`**; `epd_pack.to_panel_image` rotates portrait **90° CCW (`ROTATE_90`)** so the bottom bezel (`S1–S4`, `PTT`, `HOME`, `EC11`) maps to the physical right-hand bezel.
  - `EinkRenderer._draw_softkeys` aligns the 4 softkey boxes along the short-edge bezel (bottom bar in portrait, right column in landscape).
- **Exact Byte Sizes & Formats:**
  - **`1bit` (`48,000` bytes):** `(800 * 480) // 8`, MSB-first, `1 = white`, `0 = black` (threshold `>= 128`). Used for interactive screens (`home`, `lesson`, `quiz_q`, `quiz_e`, `ptt`, `ehle_atis`, `cabri_limits`, `cabri_flows`, `weak_spots`, `settings`, `checklist`).
  - **`4gray` (`96,000` bytes):** `(800 * 480) // 4`, 2-bit MSB-first, quantized via thresholds `<43 -> 0`, `<128 -> 1 (85)`, `<213 -> 2 (170)`, `>=213 -> 3 (255)`. Used for `ehle_circuit`, `idle` (forced landscape), and `msfs_debrief`. **Important:** use gray `170` (not `230`/`240`) for light-gray fills on `4gray` screens because `>=213` quantizes to white (`255`).
- **Response Headers:** `/api/v1/screen/{screen_id}` returns raw packed bytes with `X-Pixel-Format`, `X-Orientation`, `X-Total-Pages`, and `X-Audio-Id` (all exposed in CORS `expose_headers`).

---

## Phase 2 Integration Contract: `msfs-companion` (`c:\code\msfs-companion`)

This repository is the server/e-ink side of the Phase 2 integration (`v1.0` contract shared with `c:\code\msfs-companion` — see `c:\code\msfs-companion\docs\superpowers\plans\2026-11-30-phase2-cabri-bridge-integration.md`). Do **not** modify files inside `c:\code\msfs-companion` when working in `C:\code\cabri-learning`.

### Endpoints & Schemas
- **`POST /api/v1/flights/debrief?merge_weak_spots=true`**
  - Accepts `MsfsFlightDebrief` (`ConfigDict(extra="ignore")`, matching `FlightDebriefPayload` `schema_version = "1.0"` from `msfs-companion`).
  - Validates `session_id` with `^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z`, saves atomically to `data/profiles/<profile_id>/msfs_flights/<session_id>.json`, retains max **50** newest flights by `started_at_utc` (idempotent overwrite on re-sync).
  - When `merge_weak_spots=true`, normalizes and deduplicates `detected_weak_spots` (case-insensitive whitespace-normalized) against `progress.weak_spots_to_drill`, pushes updated `ProgressLog` via `GithubSyncService.push_progress` only when new weak spots are added, and returns:
    `{ ok, session_id, profile_id, overall_score, weak_spots_added, synced_github, total_flights }`.
- **`GET /api/v1/flights?limit=20`** -> `{ "profile_id": str, "flights": list[MsfsFlightSummary] }` (newest-first by `started_at_utc`).
- **`GET /api/v1/flights/latest`** -> `MsfsFlightDebrief` (`404` if none).
- **`GET /api/v1/flights/{session_id}`** -> `MsfsFlightDebrief` (`400` on invalid ID, `404` if missing).
- **`GET /api/v1/health`** -> includes additive backwards-compatible fields `msfs_flight_count: int` and `latest_msfs_score: int | None`.
- **`GET /api/v1/screen/msfs_debrief?orientation=landscape|portrait&page=0`** -> `4gray` (`96,000` bytes) scorecard with EHLE RWY 05/23 centerline (`49°` true around `(0, 0)` ENU) + `track_enu_m` ground/airborne plot, NR/MAP/VRS/Touchdown/Hover metrics, weak spots, softkeys `["Prev Flt", "Next Flt", "PTT Coach", "Home"]`, and `X-Total-Pages = max(1, total_flights)` (`page=0` = newest).
- **`POST /api/v1/voice/ptt?mode=coach|rt_drill`** (plus lesson/quiz generation) -> injects the target profile's latest `MsfsFlightDebrief` into `GeminiCoachService` system prompt (and mock coach debrief replies) so PTT coaching uses real MSFS 2024 telemetry.
- **Hardware Emulator (`/emulator`):** Includes `MSFS Debrief` and `Instructor Brief` toolbar buttons, `S1/S2` + `EC11` paging, `S3` / knob-push telemetry-aware PTT coaching (`>=2.0s` WAV safeguard honored) or mission arming.

### Instructor Pilot & Mission Grading Mode
- **Modules:** `missions.py` (EHLE RWY `05`/`23` runway-frame transforms, 9-mission catalog including gusty hover & crosswind landing drills, live-vs-custom MSFS weather prescriptions with carb-ice/DA/gust advisories, and weak-spot + weather + syllabus-day recommender), `mission_grader.py` (deterministic wind-aware check evaluation & `PASS` / `NEEDS WORK` verdict), and `mission_store.py` (per-profile `mission_state.json` persistence).
- **Mission & Grading Endpoints:**
  - `GET /api/v1/missions` -> catalog of 9 missions with `sim_weather` prescription, `is_armed`, `is_recommended`, and latest evaluation summary for active/overridden EHLE runway.
  - `GET /api/v1/missions/active` -> active mission (`manual` armed or `auto` recommended) plus `last_evaluation`.
  - `POST /api/v1/missions/select` -> arms `mission_id` (or `"auto"`) and optional `rwy_override` (`"auto" | "05" | "23"`).
  - `POST /api/v1/flights/{session_id}/evaluate?mission_id=...` and `GET /api/v1/flights/{session_id}/evaluation` -> grades or retrieves a stored `MissionEvaluation` for a flight.
  - `GET /api/v1/screen/mission?orientation=landscape|portrait&page=0` -> `4gray` (`96,000` bytes) Instructor Mission Briefing screen with EHLE waypoint map, `LIVE WX` / `SET MSFS` weather prescription bar, pass criteria, softkeys `["Prev Msn", "Next Msn", "Arm Msn", "Debrief"]`, and `X-Total-Pages = 9`; graded flights also overlay waypoint hit/miss rings and mission checks onto `GET /api/v1/screen/msfs_debrief`.
