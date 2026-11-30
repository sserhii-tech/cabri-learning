# Instructor Pilot & Mission Grading Mode Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add a complete Instructor Pilot & Mission Grading loop to `cabri-bridge` — 7 EHLE/Cabri G2 PPL(H) missions adapted to live runway (`RWY 05 LH` vs `RWY 23 RH`), deterministic ENU waypoint/speed/altitude/touchdown/hover/envelope grading, per-profile mission persistence, telemetry+grade Gemini CFI debriefs, a 4-gray `mission` briefing e-ink screen, graded gate overlays on `msfs_debrief`, and `/emulator` controls.

**Architecture:** Pure deterministic mission definitions (`missions.py`) and geometric/telemetry grading (`mission_grader.py`) run server-side inside `cabri-bridge` using the existing `v1.0` `MsfsFlightDebrief` payload from `msfs-companion`. Per-profile armed state and per-session `MissionEvaluation` results live in `data/profiles/<profile_id>/mission_state.json` (`mission_store.py`), keeping raw `msfs_flights/*.json` files untouched and `v1.0`-compatible.

**Tech Stack:** Python 3.12+, FastAPI, Pydantic v2, Pillow (pure-Pillow 4-gray e-ink renderer, zero browser/Cairo deps), `httpx`, `pytest` + `pytest-asyncio`, vanilla HTML/JS in `server/app/static/emulator.html`.

## Global Constraints

- Do **not** modify any files inside `c:\code\msfs-companion`.
- Pure Pillow only for e-ink rendering; `mission` and `msfs_debrief` must output exact **`4gray` (`96,000` bytes)** frames using gray `170` (not `230`/`240`) for light-gray fills.
- Every `/api/v1/*` and `/debug/preview/*` route requires Bearer token auth (`require_token`) and honors per-profile isolation (`X-Profile-Id` / `?profile=`).
- Preserve 100% backwards compatibility with existing Phase 2 `v1.0` contract and tests (especially `POST /api/v1/flights/debrief` exact response/weak-spot behavior when no mission is explicitly armed, and `msfs_debrief` softkeys `["Prev Flt", "Next Flt", "PTT Coach", "Home"]`).
- Run all test commands from `C:\code\cabri-learning\server` via `uv run --offline pytest -v`; never make real outbound HTTP requests in tests.
- Keep CRLF line endings consistent when editing existing CRLF files in `server/`.

---

## File Map

- Modify: `server/app/models.py` — Mission Pydantic schemas + optional summary fields on `MsfsFlightSummary`.
- Create: `server/app/missions.py` — EHLE runway-frame math, 7-mission catalog, live-runway instantiation, weak-spot + syllabus-day recommender.
- Create: `server/app/mission_grader.py` — Deterministic evaluator (`evaluate_mission`) for all 7 missions.
- Create: `server/app/mission_store.py` — Atomic per-profile `mission_state.json` persistence (`MissionStore`).
- Modify: `server/app/gemini_service.py` — Inject `MissionEvaluation` check-by-check breakdown into Gemini prompts and mock CFI replies.
- Modify: `server/app/main.py` — Mission API routes, armed-mission auto-grading in `POST /api/v1/flights/debrief`, `mission` screen route, `evaluation` wiring into `msfs_debrief` & `voice_ptt`.
- Modify: `server/app/renderer.py` — `render_mission_brief` + target gate overlay & check breakdown on `render_msfs_debrief`.
- Modify: `server/app/static/emulator.html` — `Instructor Brief` button, `mission` screen `S1–S4` & `EC11` controls, Offline Mode guard.
- Modify: `AGENTS.md` — Document Instructor Pilot Mode routes & screens.
- Create: `server/tests/test_missions.py` — Comprehensive unit, API, Gemini, and 4-gray renderer tests.

---

### Task 1: Mission Schemas, EHLE Runway-Frame Math & 7-Mission Catalog

**Files:**
- Modify: `server/app/models.py:230-246`
- Create: `server/app/missions.py`
- Create: `server/tests/test_missions.py`

**Interfaces:**
- Consumes: `ProgressLog` from `app.models`
- Produces:
  - In `app.models`: `MissionWaypoint`, `MissionBrief`, `MissionCheckResult`, `MissionEvaluation`, `MissionSelectRequest`, `MissionState`, `MissionCatalogItem`, plus optional `mission_id: str | None = None`, `mission_verdict: Literal["PASS", "NEEDS WORK"] | None = None`, `mission_score: int | None = None` on `MsfsFlightSummary`.
  - In `app.missions`:
    - `MISSION_IDS: tuple[str, ...]` (7 IDs in syllabus order)
    - `enu_to_rwy_frame(east_m: float, north_m: float) -> tuple[float, float]` (`(along_m, south_m)`)
    - `rwy_frame_to_enu(along_m: float, south_m: float) -> tuple[float, float]` (`(east_m, north_m)`)
    - `build_mission_brief(mission_id: str, rwy: Literal["05", "23"] = "23") -> MissionBrief`
    - `list_mission_briefs(rwy: Literal["05", "23"] = "23") -> list[MissionBrief]`
    - `recommend_mission_id(progress: ProgressLog) -> str`

- [ ] **Step 1: Write the failing unit tests in `server/tests/test_missions.py`**

```python
import math
import pytest
from app.missions import (
    MISSION_IDS,
    build_mission_brief,
    enu_to_rwy_frame,
    list_mission_briefs,
    recommend_mission_id,
    rwy_frame_to_enu,
)
from app.models import ProgressLog


def test_rwy_frame_transform_roundtrip_and_south_apron():
    # South apron helipad (-325, -550) must have positive south_m
    along, south = enu_to_rwy_frame(-325.0, -550.0)
    assert south > 150.0
    e, n = rwy_frame_to_enu(along, south)
    assert math.isclose(e, -325.0, abs_tol=1e-4)
    assert math.isclose(n, -550.0, abs_tol=1e-4)


def test_mission_catalog_instantiates_all_seven_for_both_runways():
    assert len(MISSION_IDS) == 7
    for rwy, expected_dir in (("23", "RH"), ("05", "LH")):
        briefs = list_mission_briefs(rwy)
        assert [b.id for b in briefs] == list(MISSION_IDS)
        circuit = build_mission_brief("ehle_circuit_3tng", rwy)
        assert circuit.rwy == rwy
        assert circuit.circuit_dir == expected_dir
        assert [w.code for w in circuit.waypoints] == ["DEP", "DW", "BASE", "FINAL"]
        for wp in circuit.waypoints:
            _, south = enu_to_rwy_frame(wp.east_m, wp.north_m)
            assert south > 0.0, f"Gate {wp.code} on RWY {rwy} must be on south side"

    with pytest.raises(KeyError):
        build_mission_brief("unknown_mission", "23")


def test_recommend_mission_prioritizes_weak_spots_then_syllabus_day():
    # Weak-spot match overrides syllabus day
    p_vrs = ProgressLog(next_day=3, weak_spots_to_drill=["Hover drift", "VRS risk on steep approach"])
    assert recommend_mission_id(p_vrs) == "steep_approach"

    p_td = ProgressLog(next_day=20, weak_spots_to_drill=["Zero-drift vertical set-down (touchdown)"])
    assert recommend_mission_id(p_td) == "precision_setdowns"

    # Syllabus day fallback when no weak spots match
    assert recommend_mission_id(ProgressLog(next_day=1)) == "hover_box"
    assert recommend_mission_id(ProgressLog(next_day=8)) == "precision_setdowns"
    assert recommend_mission_id(ProgressLog(next_day=13)) == "takeoff_vy_climb"
    assert recommend_mission_id(ProgressLog(next_day=18)) == "ehle_circuit_3tng"
    assert recommend_mission_id(ProgressLog(next_day=25)) == "steep_approach"
    assert recommend_mission_id(ProgressLog(next_day=30)) == "crosswind_hover_turns"
    assert recommend_mission_id(ProgressLog(next_day=36)) == "ppl_checkride_sortie"
```

- [ ] **Step 2: Run test to verify it fails**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -v`
Expected: `ModuleNotFoundError: No module named 'app.missions'`

- [ ] **Step 3: Add mission models to `server/app/models.py`**

Extend `MsfsFlightSummary` with optional `mission_id`, `mission_verdict`, `mission_score`, and append:
- `MissionWaypoint(code, label, east_m, north_m, radius_m=350.0, target_agl_ft=None, target_ias_kt=None)`
- `MissionBrief(id, title, short_title, rwy, circuit_dir, syllabus_days, summary, criteria_lines, waypoints)`
- `MissionCheckResult(id, category, label, status, critical=False, measured, target, weak_spot=None)`
- `MissionEvaluation(mission_id, mission_title, rwy, circuit_dir, session_id, evaluated_at_utc, score, verdict, checks, gates_hit, completed_laps, failed_weak_spots)`
- `MissionSelectRequest(mission_id, rwy_override=None)`
- `MissionState(armed_mission_id=None, rwy_override="auto", evaluations={})`
- `MissionCatalogItem(mission, is_armed=False, is_recommended=False, last_verdict=None, last_score=None, attempt_count=0)`

- [ ] **Step 4: Create `server/app/missions.py`**

Implement `EHLE_RWY_TRUE_DEG = 49.0`, `enu_to_rwy_frame`, `rwy_frame_to_enu`, `_south_circuit_waypoints(rwy)` (`DEP`, `DW`, `BASE`, `FINAL`), `_helipad_waypoint()` (`PAD` at `(-325, -550)` radius `250m`), all 7 mission builders (`hover_box`, `precision_setdowns`, `takeoff_vy_climb`, `ehle_circuit_3tng`, `steep_approach`, `crosswind_hover_turns`, `ppl_checkride_sortie`), `MISSION_IDS`, `build_mission_brief`, `list_mission_briefs`, and `recommend_mission_id`.

- [ ] **Step 5: Run tests to verify they pass**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -v`
Expected: 3 passed.

- [ ] **Step 6: Commit**

```bash
git add server/app/models.py server/app/missions.py server/tests/test_missions.py
git commit -m "feat(missions): add mission schemas, EHLE runway-frame math, and 7-mission catalog"
```

---

### Task 2: Deterministic Mission Grader (`server/app/mission_grader.py`)

**Files:**
- Create: `server/app/mission_grader.py`
- Modify: `server/tests/test_missions.py`

**Interfaces:**
- Consumes: `MsfsFlightDebrief`, `MissionBrief`, `MissionCheckResult`, `MissionEvaluation` from `app.models`; `build_mission_brief` from `app.missions`
- Produces: `evaluate_mission(debrief: MsfsFlightDebrief, mission: MissionBrief) -> MissionEvaluation`

- [ ] **Step 1: Write failing unit tests for all 7 missions in `server/tests/test_missions.py`**

Write synthetic ENU track builders (`_build_circuit_track(rwy, laps=3, south_side=True, agl_ft=500.0, ias_kt=70.0, skip_base=False)` and `_build_debrief(...)`) and test:
1. `test_grade_ehle_circuit_3tng_passes_on_clean_rwy23_and_rwy05`: 3 clean south-side laps + 3 smooth touchdowns → `verdict == "PASS"`, `score >= 85`, `completed_laps >= 1`, `len(gates_hit) == 4`, `failed_weak_spots == []`.
2. `test_grade_ehle_circuit_3tng_fails_on_north_side_skipped_gate_or_few_tngs`:
   - North-side track (`south_side_pct = 20.0`) → `NEEDS WORK` (critical fail on south-side ops).
   - Skipped `BASE` gate → `gates_hit` misses `"BASE"`, check fails.
   - Only 2 touchdowns instead of 3 → touch-and-go check fails + emits weak spot.
   - Drifting/hard touchdown (`-280 fpm`, `lat 3.2 kt`) → touchdown smoothness/drift fails.
   - VRS event (`vrs_risk_events = 1`) → critical fail → `NEEDS WORK` even if other checks pass.
3. `test_grade_hover_box_precision_setdowns_and_takeoff_vy`:
   - `hover_box`: 60s hover @ 3.2 ft / 1.2 m drift passes; 4.5 m drift fails.
   - `precision_setdowns`: 3 smooth low-drift touchdowns pass; 2 bounces or 3.0 kt lateral fails.
   - `takeoff_vy_climb`: ground→climb transition @ 50 KIAS & MAP 24.0 inHg passes; 75 KIAS climb or MAP 27.5 inHg fails.
4. `test_grade_steep_approach_pedal_turns_and_checkride`:
   - `steep_approach`: 2 approaches from 350 ft with 0 VRS pass; 1 VRS event causes critical `NEEDS WORK`.
   - `crosswind_hover_turns`: 70s hover with `heading_span_deg = 210` passes; `heading_span_deg = 40` fails.
   - `ppl_checkride_sortie`: hover + 4/4 south-side circuit + 2 smooth touchdowns + 99% NR green passes; NR 91% green fails.

- [ ] **Step 2: Run test to verify it fails**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -v`
Expected: `ModuleNotFoundError: No module named 'app.mission_grader'`

- [ ] **Step 3: Implement `server/app/mission_grader.py`**

Implement clean, modular check helpers:
- `_evaluate_ordered_gates(track, waypoints)` → `(gates_hit, completed_laps)` scanning airborne points chronologically.
- `_count_takeoffs(track)` → counts `ground -> airborne` transitions.
- `_count_touch_and_gos(debrief)` → counts touchdowns separated by airborne segments (falls back to `len(debrief.touchdowns)` when track is sparse).
- `_median(values)` helper for robust leg speed / AGL calculation.
- `_check_envelope(debrief, nr_min_pct, require_zero_nr_events, max_map_inhg)` → NR, VRS (critical), MAP checks.
- `_check_touchdowns(debrief, min_count, max_vsi_fpm, max_gs_kt, max_lat_kt, max_bounces)`.
- `_check_hover(debrief, min_duration_s, agl_range, max_drift_m, max_heading_span=None, min_heading_span=None)`.
- Per-mission dispatcher in `evaluate_mission(debrief, mission) -> MissionEvaluation` computing score (`round(mean([100/65/0]))`), `PASS` / `NEEDS WORK` verdict, and up to 3 deduplicated `failed_weak_spots`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -v`
Expected: All unit tests pass.

- [ ] **Step 5: Commit**

```bash
git add server/app/mission_grader.py server/tests/test_missions.py
git commit -m "feat(missions): implement deterministic Cabri G2 / EHLE mission grader"
```

---

### Task 3: Per-Profile `MissionStore` & Gemini CFI Debrief Injection

**Files:**
- Create: `server/app/mission_store.py`
- Modify: `server/app/gemini_service.py:102-353`
- Modify: `server/tests/test_missions.py`

**Interfaces:**
- Consumes: `MissionEvaluation`, `MissionState`, `MsfsFlightDebrief` from `app.models`
- Produces:
  - `MissionStore(profile_dir: Path)`: `load() -> MissionState`, `set_armed(mission_id: str | None, rwy_override: str | None = None) -> MissionState`, `save_evaluation(session_id: str, evaluation: MissionEvaluation, valid_session_ids: set[str] | None = None) -> MissionState`, `get_evaluation(session_id: str) -> MissionEvaluation | None`, `latest_for_mission(mission_id: str) -> tuple[MissionEvaluation | None, int]`
  - `GeminiCoachService`: optional `mission_eval: MissionEvaluation | None = None` on `_build_system_prompt`, `generate_lesson`, `generate_quiz`, `answer_voice_ptt`.

- [ ] **Step 1: Write failing tests for `MissionStore` and Gemini `mission_eval` injection in `server/tests/test_missions.py`**

Test:
1. `test_mission_store_atomic_persistence_isolation_pruning_and_corrupt_recovery`:
   - Arm mission, save 2 evaluations, reload from fresh `MissionStore`, prune stale session ID, verify no leftover `.tmp` files, verify corrupt `mission_state.json` recovers cleanly to empty default state.
2. `test_gemini_cfi_debrief_injects_mission_evaluation_mock_and_http`:
   - Mock `mode="debrief"` includes mission title, verdict (`PASS` / `NEEDS WORK`), score, and failed/passed check details.
   - Live HTTP `MockTransport` `mode="debrief"` sends text-only prompt (no `inlineData`) with `## Instructor Mission Grade` and check results in `systemInstruction`.

- [ ] **Step 2: Run tests to verify failure**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -k "mission_store or gemini_cfi" -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'app.mission_store'`).

- [ ] **Step 3: Implement `server/app/mission_store.py`**

Atomic write pattern matching `msfs_store.py` (`NamedTemporaryFile` + `os.fsync` + `os.replace` into `profile_dir / "mission_state.json"`), strict validation/fallback on corrupt JSON, and `latest_for_mission(mission_id)` returning `(most_recent_eval, attempt_count)`.

- [ ] **Step 4: Update `server/app/gemini_service.py`**

Add `_format_mission_evaluation(evaluation: MissionEvaluation) -> str`, accept optional `mission_eval: MissionEvaluation | None = None` in `_build_system_prompt`, `_mock_flight_coach_reply`, `generate_lesson`, `generate_quiz`, and `answer_voice_ptt` (all defaults `None` so existing callers remain 100% compatible).

- [ ] **Step 5: Run full test suite**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest -v`
Expected: All tests pass.

- [ ] **Step 6: Commit**

```bash
git add server/app/mission_store.py server/app/gemini_service.py server/tests/test_missions.py
git commit -m "feat(missions): add per-profile MissionStore and Gemini CFI grade injection"
```

---

### Task 4: FastAPI Mission Endpoints, Armed Auto-Grading & Voice Debrief Wiring

**Files:**
- Modify: `server/app/main.py`
- Modify: `server/tests/test_missions.py`

**Interfaces:**
- Consumes: `MissionStore`, `build_mission_brief`, `list_mission_briefs`, `recommend_mission_id`, `evaluate_mission`
- Produces:
  - `GET /api/v1/missions`
  - `GET /api/v1/missions/active`
  - `POST /api/v1/missions/select`
  - `POST /api/v1/flights/{session_id}/evaluate`
  - `GET /api/v1/flights/{session_id}/evaluation`
  - Armed-mission auto-grading in `POST /api/v1/flights/debrief` (preserving exact `v1.0` response & weak spots when un-armed)
  - Additive `active_mission_id` on `GET /api/v1/health` and `mission_id`/`mission_verdict`/`mission_score` on `GET /api/v1/flights`
  - Saved `MissionEvaluation` injection into `POST /api/v1/voice/ptt`, `POST /api/v1/lesson/prepare`, `POST /api/v1/quiz/generate`.

- [ ] **Step 1: Write failing API tests in `server/tests/test_missions.py`**

Test:
1. `test_api_missions_endpoints_auth_isolation_and_armed_auto_grading`:
   - 401 without token on `/api/v1/missions`, `/api/v1/missions/active`, `/api/v1/missions/select`, `/api/v1/flights/x/evaluate`, `/api/v1/flights/x/evaluation`.
   - `GET /api/v1/missions` returns 7 missions + recommended ID; `GET /api/v1/missions/active` returns `"selection_mode": "auto"`.
   - `POST /api/v1/missions/select` arms `ehle_circuit_3tng` for `alice` without affecting `sandbox`.
   - `POST /api/v1/flights/debrief` while `ehle_circuit_3tng` is armed auto-grades the flight, returns `"mission_evaluation"` summary, merges failed-check weak spots into `alice/progress_log.json`, and populates `mission_id`/`mission_verdict`/`mission_score` on `GET /api/v1/flights`.
   - `POST /api/v1/flights/{session_id}/evaluate?mission_id=hover_box` re-grades an existing flight and updates `GET /api/v1/flights/{session_id}/evaluation`.
   - `POST /api/v1/voice/ptt?mode=debrief&session_id=...` includes the mission grade in `transcript_summary`.
   - Resetting to `"auto"` via `POST /api/v1/missions/select` (`{"mission_id": "auto"}`) clears manual arming.

- [ ] **Step 2: Run test to verify failure**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -k "api_missions" -v`
Expected: FAIL (`404 Not Found`).

- [ ] **Step 3: Implement mission wiring & routes in `server/app/main.py`**

Add `_missions_for(prof)` helper and `_resolve_active_mission(prof, progress, wx, rwy_hint=None)` helper; add the 5 new routes; update `health`, `list_flights`, `ingest_flight_debrief`, `voice_ptt`, `lesson_prepare`, `quiz_generate`, and `offline_manifest`.

- [ ] **Step 4: Run full pytest suite (verify both new tests and all 63 existing tests pass)**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest -v`
Expected: All tests pass, including exact `v1.0` contract assertions in `tests/test_msfs_integration.py`.

- [ ] **Step 5: Commit**

```bash
git add server/app/main.py server/tests/test_missions.py
git commit -m "feat(missions): add mission API endpoints, armed auto-grading, and CFI voice wiring"
```

---

### Task 5: 4-Gray E-Ink `mission` Screen, Graded `msfs_debrief` Overlay, Emulator & Docs

**Files:**
- Modify: `server/app/renderer.py`
- Modify: `server/app/main.py` (`_render_screen_image`)
- Modify: `server/app/static/emulator.html`
- Modify: `AGENTS.md`
- Modify: `server/tests/test_missions.py`

**Interfaces:**
- Consumes: `MissionBrief`, `MissionEvaluation`, `EhleWeather`, `MsfsFlightDebrief`
- Produces:
  - `EinkRenderer.render_mission_brief(mission, index, total, wx, is_armed=False, is_recommended=False, last_eval=None, orientation="landscape", cursor=None) -> Image.Image`
  - `EinkRenderer.render_msfs_debrief(debrief, index=0, total=0, orientation="landscape", cursor=None, evaluation=None) -> Image.Image`
  - `GET /api/v1/screen/mission?orientation=landscape|portrait&page=0` (`4gray`, `96,000` B, `X-Total-Pages=7`)
  - `/emulator` **Instructor Brief** button + `mission` `S1–S4`/`EC11`/Offline wiring

- [ ] **Step 1: Write failing renderer, screen, and emulator tests in `server/tests/test_missions.py`**

Test:
1. `test_mission_brief_and_graded_msfs_debrief_4gray_screens_and_emulator`:
   - `render_mission_brief` in both `landscape` and `portrait` (for `ehle_circuit_3tng` and `hover_box`, armed and un-armed, with and without `last_eval`) encodes to exact `96,000` B `4gray` using all 4 gray levels `{0, 85, 170, 255}`.
   - `render_msfs_debrief(..., evaluation=eval_res)` encodes to exact `96,000` B `4gray` and differs from ungraded render.
   - `GET /api/v1/screen/mission?orientation=landscape&page=3` returns `200`, `X-Pixel-Format == "4gray"`, `X-Total-Pages == "7"`, `len == 96000`.
   - `GET /api/v1/screen/mission?orientation=portrait&page=0` returns `200`, `X-Orientation == "portrait"`, `len == 96000`.
   - `GET /debug/preview/mission?orientation=landscape&page=3` returns valid PNG.
   - `GET /emulator` includes `id="missionBriefBtn"`, `/api/v1/missions/select`, and `"mission"`.

- [ ] **Step 2: Run test to verify failure**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest tests/test_missions.py -k "4gray_screens" -v`
Expected: FAIL (`AttributeError: 'EinkRenderer' object has no attribute 'render_mission_brief'`).

- [ ] **Step 3: Implement `render_mission_brief` and upgrade `render_msfs_debrief` in `server/app/renderer.py`**

- Add `_draw_mission_map(draw, box, mission, wx)` drawing EHLE RWY 05/23 (`49°` true), south-side circuit loop connecting waypoints in dark gray (`85`), circular numbered gates (`1..4` / `H`) with white pills, North arrow, wind badge, and scale bar.
- Add `render_mission_brief(...)` with softkeys `["Prev Msn", "Next Msn", "Arm Msn", "Debrief"]`, black task card header with `[ARMED]` / `[AUTO]` badge, concise task summary, 4 criteria rows, and last attempt status line.
- Upgrade `_draw_msfs_track_map` to accept optional `evaluation_waypoints` + `gates_hit` so target gate rings render cleanly behind the ground/airborne track (dark solid ring for hit gates, light gray `170` ring for missed gates).
- Upgrade `_draw_msfs_metrics` to show `SCORE XX/100 | PASS` / `NEEDS WORK` when `evaluation` is present and render `MISSION CHECKS (k/n)` (`[X]` / `[!]` first, then `[OK]`) in the lower panel.

- [ ] **Step 4: Wire `screen_id == "mission"` and `evaluation` on `msfs_debrief` in `server/app/main.py`**

- [ ] **Step 5: Wire Instructor Brief controls in `server/app/static/emulator.html`**

- Add `<button id="missionBriefBtn">Instructor Brief</button>` next to `MSFS Debrief`.
- On click: fetch `/api/v1/missions`, set `state.missionIds` and `state.page` to the armed (or recommended) mission index, set `state.orientation = "landscape"`, call `fetchScreen("mission")`.
- Add `mission` branch to `handleSoftkey` (`S1` prev, `S2` next, `S3` arm via `POST /api/v1/missions/select` + `complete` chime + re-render, `S4` open `msfs_debrief`), `encoderMenuSize` (`0` for page-scroll), `encPush` (arms current mission via `handleSoftkey(2)`), and `renderOfflineScreen` (clean fallback to `idle`).

- [ ] **Step 6: Update `AGENTS.md` with Instructor Pilot Mode endpoints & screen summary**

- [ ] **Step 7: Run full test suite + render & visually inspect 4-gray preview PNGs**

Run: `Set-Location C:\code\cabri-learning\server; uv run --offline pytest -v`
Render landscape + portrait PNGs for `mission` (`ehle_circuit_3tng`) and graded `msfs_debrief` after `encode_frame(..., "4gray")` → `unpack_4gray(...)` and inspect visually with `read_file`.

- [ ] **Step 8: Commit**

```bash
git add server/app/renderer.py server/app/main.py server/app/static/emulator.html AGENTS.md server/tests/test_missions.py
git commit -m "feat(missions): add 4-gray mission briefing screen, graded debrief gate overlay, and emulator controls"
```
