# Instructor Pilot & Mission Grading Mode — Design Spec (`cabri-bridge`)

**Date:** 2026-11-30  
**Status:** Ready for review  
**Scope:** `cabri-learning` (`server/` FastAPI bridge, Pillow 4-gray e-ink renderer, and `/emulator`). Requires zero changes in `msfs-companion` (consumes existing `v1.0` `FlightDebriefPayload` / `MsfsFlightDebrief` and exposes `GET /api/v1/missions/active` for optional future pull).

---

## 1. Goal & User Loop

Turn the MSFS 2024 integration from a passive post-flight viewer into an actionable **PPL(H) Flight Instructor** loop tailored to the **Guimbal Cabri G2** at **Lelystad Airport (EHLE)**:

1. **Brief & Arm:** The E-Ink tablet (or `/emulator`) recommends today's sortie based on the active profile's syllabus day, `weak_spots_to_drill`, and live EHLE METAR runway (**RWY 05 LH** vs **RWY 23 RH**, south-side ops). The student browses all 7 missions with the EC11 rotary knob / `S1–S2` and arms a mission with `S3` / knob push.
2. **Fly & Sync:** The student flies the Cabri G2 in MSFS 2024 with `msfs-companion` running and syncs the flight as usual (`POST /api/v1/flights/debrief`).
3. **Deterministic Grade:** `cabri-bridge` evaluates the synced `MsfsFlightDebrief` against the armed mission's runway-relative EHLE waypoint gates, speed/altitude bands, takeoff profile, touchdown smoothness/drift, hover box tolerances, and safety envelope (`NR`, `MAP`, `VRS`, bounces, south-side compliance).
4. **Actionable Debrief:** When a mission is armed and `merge_weak_spots=true`, failed check weak spots merge into `progress_log.json` without auto-mutating `completed_days` or `next_day`. The `msfs_debrief` e-ink screen overlays target gates vs actual ground track plus `PASS / NEEDS WORK` check results, and `S3 (PTT Coach)` delivers a spoken + e-ink Gemini CFI debrief grounded in every passed/failed check.

---

## 2. Architecture & Module Boundaries

| Module | Responsibility |
| :--- | :--- |
| `server/app/models.py` | Additive Pydantic models: `MissionWaypoint`, `MissionBrief`, `MissionCheckResult`, `MissionEvaluation`, `MissionSelectRequest`, `MissionState`, plus additive summary fields on `MsfsFlightSummary`. |
| `server/app/missions.py` | Curated catalog of 7 Cabri G2 / EHLE missions, live-runway instantiation (`05` vs `23`), and deterministic weak-spot + syllabus-day recommender. |
| `server/app/mission_grader.py` | Pure deterministic evaluator: ENU ↔ runway-frame transform (`049°` true), ordered circuit gate progression, lap/touch-and-go counting, takeoff/downwind speed & altitude checks, hover/touchdown/envelope checks, weighted score (`0–100`), `PASS` / `NEEDS WORK` verdict, and weak-spot emission. |
| `server/app/mission_store.py` | Per-profile atomic JSON persistence (`data/profiles/<profile_id>/mission_state.json`) for `armed_mission_id`, `rwy_override`, and `evaluations` keyed by `session_id`. |
| `server/app/main.py` | Bearer-authed, profile-isolated mission routes (`/api/v1/missions*`, `/api/v1/flights/{session_id}/evaluate`, `/api/v1/flights/{session_id}/evaluation`), auto-grading hook in `POST /api/v1/flights/debrief`, new `/api/v1/screen/mission`, and passing `MissionEvaluation` into `msfs_debrief` and `voice_ptt`. |
| `server/app/gemini_service.py` | Injects `MissionEvaluation` check-by-check breakdown into Gemini system prompts and mock CFI debrief replies. |
| `server/app/renderer.py` | Pure-Pillow 4-gray `render_mission_brief` screen + upgraded `render_msfs_debrief` with target gate overlays and `[OK]`/`[!]`/`[X]` check results. |
| `server/app/static/emulator.html` | Adds **Instructor Brief** toolbar button, `mission` screen softkey + EC11 handlers, and Offline Mode guard. |

---

## 3. Runway-Relative EHLE Geometry & Coordinate Math

EHLE Runway 05/23 lies along true heading `049°` (`229°` reciprocal) centered at ENU `(0, 0)`:

- Unit vector along RWY 05 → 23: `u_rwy = (sin 49°, cos 49°) ≈ (+0.7547, +0.6561)`
- Unit vector perpendicular toward the EHLE south side (`139°` true / SE): `u_south = (+0.6561, -0.7547)`
- Runway-frame transform for any `MsfsTrackPointENU (east_m, north_m)`:
  - `along_m = east_m * u_rwy_e + north_m * u_rwy_n` (positive toward NE / RWY 23 threshold)
  - `south_m = east_m * u_south_e + north_m * u_south_n` (positive on the south side of RWY 05/23; EHLE south apron/helipad `(-325, -550)` maps to `along_m ≈ -606 m, south_m ≈ +202 m`)
- Departure-direction sign: `dep_sign = +1.0` for **RWY 05** (departing NE) and `dep_sign = -1.0` for **RWY 23** (departing SW).
- All 4 south-side circuit gates are defined in `(dep_along_m, south_m)` and converted to EHLE ENU via `along_m = dep_sign * dep_along_m`, `east_m = along_m * u_rwy_e + south_m * u_south_e`, `north_m = along_m * u_rwy_n + south_m * u_south_n`:
  1. **`DEP` (Departure / Crosswind Entry):** `dep_along_m = +900 m, south_m = +200 m, radius = 350 m`
  2. **`DW` (South Downwind Mid):** `dep_along_m = 0 m, south_m = +680 m, radius = 350 m`
  3. **`BASE` (South Base):** `dep_along_m = -750 m, south_m = +520 m, radius = 350 m`
  4. **`FINAL` (Final Approach):** `dep_along_m = -700 m, south_m = +90 m, radius = 320 m`
- South-apron helipad reference (`PAD`): `east_m = -325 m, north_m = -550 m, radius = 250 m`.
- Runway circuit display labels follow `ehle_weather.py` (`RWY 05 LH` vs `RWY 23 RH`, south-side circuit).

---

## 4. Curated 7-Mission Catalog (`server/app/missions.py`)

Each mission instantiates a `MissionBrief` for `rwy in ("05", "23")` (defaulting to live `wx.active_rwy`):

| # | `mission_id` | Title | Syllabus Days | Weak-Spot Keywords | Core Pass Criteria |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 1 | `hover_box` | 3 ft Spot Hover Box | 1–5 | `hover`, `box`, `drift` | Total hover ≥45 s; mean hover AGL `2.0–5.0 ft`; mean drift ≤2.0 m; heading span ≤20°; NR ≥95% green; 0 VRS. |
| 2 | `precision_setdowns` | 3× Zero-Drift Set-Downs | 6–10 | `set-down`, `touchdown`, `landing`, `bounce` | ≥3 touchdowns; max `|VSI|` ≤150 fpm (warn ≤220); max GS ≤3.5 kt; max lateral ≤1.5 kt; skid bounces ≤1; NR ≥95% green. |
| 3 | `takeoff_vy_climb` | Normal Takeoff & VY Climb | 11–15 | `nr`, `rotor`, `map`, `power`, `takeoff`, `climb` | ≥1 takeoff transition (`ground → hover/climb`); climb phase median IAS `40–60 KIAS` (target VY 50 KIAS); peak MAP ≤26.0 inHg; NR ≥95% green; 0 NR low/high events. |
| 4 | `ehle_circuit_3tng` | EHLE Circuit + 3× Touch & Go | 16–22 | `circuit`, `downwind`, `south`, `pattern`, `touch` | South-side ops ≥90%; ordered south-side circuit gates hit (`DEP → DW → BASE → FINAL`); downwind/cruise AGL `350–700 ft` & IAS `55–82 KIAS`; ≥3 touch-and-gos (touchdowns separated by airborne segments); max `|VSI|` ≤180 fpm & lateral ≤2.0 kt; NR ≥95% green; 0 VRS. |
| 5 | `steep_approach` | Steep Approach to Helipad | 23–27 | `steep`, `approach`, `vrs`, `etl` | ≥2 approaches/touchdowns reaching ≥250 ft AGL before descent; **0 VRS risk events** (critical); ≤1 bounce; max `|VSI|` ≤160 fpm; max lateral ≤1.8 kt; NR ≥95% green. |
| 6 | `crosswind_hover_turns` | Hovering & Pedal Turns | 28–32 | `pedal`, `crosswind`, `heading`, `yaw`, `turn` | ≥60 s hover; max hover `heading_span_deg` ≥180° (pedal turns); mean drift ≤2.5 m; mean AGL `2.0–6.0 ft`; NR ≥95% green; 0 VRS. |
| 7 | `ppl_checkride_sortie` | EHLE PPL(H) Checkride Sortie | 33–37 | `checkride`, `exam`, `solo` | Hover segment ≥30 s with drift ≤2.0 m + full south-side circuit (4/4 ordered gates, south-side ≥95%) + ≥2 smooth touchdowns (`|VSI|` ≤150 fpm, lateral ≤1.5 kt) + strict safety envelope (NR ≥97% green, 0 NR low/high, 0 VRS, peak MAP ≤26.0 inHg). |

### Auto-Recommendation Priority
1. Inspect `progress.weak_spots_to_drill` (most recent first): if any spot matches a mission's keywords (case-insensitive substring), recommend that mission.
2. Otherwise map `progress.next_day` into the syllabus day band above (clamping `<1` to `hover_box` and `>37` to `ppl_checkride_sortie`).

---

## 5. Deterministic Grader (`server/app/mission_grader.py`)

### Check Structure (`MissionCheckResult`)
```python
class MissionCheckResult(BaseModel):
    id: str
    category: Literal["waypoints", "speed_alt", "takeoff", "touchdown", "hover", "envelope"]
    label: str
    status: Literal["pass", "warn", "fail"]
    critical: bool = False
    measured: str
    target: str
    weak_spot: str | None = None
```

### Scoring & Verdict Rules
- Each check scores `pass = 100`, `warn = 65`, `fail = 0`; mission `score: int` (`0–100`) is the rounded mean across checks.
- **Verdict:** `PASS` if `score >= 75` **and** zero `critical` checks have `status == "fail"`; otherwise `NEEDS WORK`.
- **Critical checks:** Safety envelope violations (`vrs_risk_events > 0`, `nr_low_events > 0`, `nr_in_green_pct < 90%`, `ehle.south_side_pct < 75%` on EHLE circuit missions) and missing primary mission objective (e.g., `0` touchdowns on a touch-and-go mission, `0` hover segments on a hover mission).
- **Ordered Waypoint Gate Evaluation:**
  - Scans chronological airborne `track_enu_m` points (`phase != "ground"` or `skid_agl_ft >= 5.0`).
  - Advances through the ordered gate list (`DEP → DW → BASE → FINAL`) whenever `hypot(east_m - g.east_m, north_m - g.north_m) <= g.radius_m`, tracking both per-gate hit flags (`gates_hit: list[str]`) and completed ordered laps (`completed_laps: int`).
- **Weak-Spot Emission:** Failed checks with a non-empty `weak_spot` populate `evaluation.failed_weak_spots` (deduplicated, max 3 per flight so `progress_log.json`'s 12-item cap is never flooded).

---

## 6. Per-Profile Persistence & API Contract

### Storage (`server/app/mission_store.py`)
- File: `data/profiles/<profile_id>/mission_state.json`
- Atomic write (`NamedTemporaryFile` + `os.fsync` + `os.replace`); corrupt JSON falls back cleanly to empty default state (`armed_mission_id=None`, `rwy_override="auto"`, `evaluations={}`).
- `save_evaluation(session_id, evaluation, valid_session_ids=...)` prunes stale evaluations once a flight rotates past the 50-flight retention cap.

### API Endpoints (All Bearer-Authenticated & Profile-Isolated)
1. **`GET /api/v1/missions`**
   - Returns `{ profile_id, active_rwy, circuit_dir, recommended_mission_id, armed_mission_id, rwy_override, missions: list[MissionCatalogItem] }` with instantiated `MissionBrief`, `is_armed`, `is_recommended`, `last_verdict`, `last_score`, and `attempt_count`.
2. **`GET /api/v1/missions/active`**
   - Returns `{ profile_id, active_rwy, circuit_dir, selection_mode: "auto"|"manual", mission: MissionBrief, last_evaluation: MissionEvaluation | None }`. Clean contract for optional `msfs-companion` pull later.
3. **`POST /api/v1/missions/select`**
   - Body: `{ "mission_id": str, "rwy_override": "auto" | "05" | "23" | None }` (`"auto"` clears manual pin; unknown ID returns `404`).
   - Returns updated active mission summary.
4. **`POST /api/v1/flights/{session_id}/evaluate?mission_id=...`**
   - Evaluates stored flight `session_id` (`400` invalid ID, `404` missing flight/mission) against `mission_id` (or active mission), persists evaluation, and returns `MissionEvaluation`.
5. **`GET /api/v1/flights/{session_id}/evaluation`**
   - Returns saved `MissionEvaluation` for `session_id` (`400` invalid ID, `404` if missing).
6. **Backwards-Compatible Upgrades to Existing Endpoints (`v1.0` contract preserved):**
   - **`POST /api/v1/flights/debrief?merge_weak_spots=true`**:
     - When the profile has an **explicitly armed mission** (`armed_mission_id` is set): automatically grades `saved` (using `debrief.ehle.inferred_rwy` if `"05"`/`"23"`, else live `wx.active_rwy`), saves the `MissionEvaluation`, merges `evaluation.failed_weak_spots` with `saved.detected_weak_spots` when `merge_weak_spots=true`, and includes `"mission_evaluation": { mission_id, mission_title, verdict, score, passed_checks, total_checks }` in the response.
     - When no mission is explicitly armed (`armed_mission_id is None`): preserves the exact `v1.0` response payload and weak-spot behavior with zero noise on casual free flights (the user can still grade any flight on demand via `/api/v1/flights/{session_id}/evaluate`).
   - **`GET /api/v1/flights`**: Adds optional `mission_id`, `mission_verdict`, `mission_score` fields on each `MsfsFlightSummary`.
   - **`GET /api/v1/health`**: Adds `active_mission_id`.
   - **`POST /api/v1/voice/ptt`**: Injects the selected flight's saved `MissionEvaluation` (if any) into `GeminiCoachService.answer_voice_ptt` so `mode=debrief`, `coach`, and `rt_drill` cite exact gate/speed/touchdown grades.

---

## 7. E-Ink Screens & Emulator Integration

### New `mission` Screen (`GET /api/v1/screen/mission?orientation=landscape|portrait&page=0`)
- Format: **`4gray` (`96,000` bytes)**, `X-Total-Pages = 7` (catalog length). `page` selects the catalog index (`0..6`, clamped).
- Layout:
  - Header: `INSTRUCTOR BRIEF • RWY 23 RH` | right badge `M 4/7`.
  - Left (landscape) / Top (portrait) 4-gray EHLE map card: RWY 05/23 (`49°` true), south-side target circuit legs in dark gray (`85`), numbered circular waypoint gates (`1`–`4`, `H`), North arrow, scale bar.
  - Right (landscape) / Bottom (portrait) task card: black header with mission title + `[ARMED]` / `[AUTO]` badge, 1–2 line task instruction, 4 compact pass-criteria rows (`GATES`, `TASK`, `SPD/ALT`, `SAFETY`), and last-attempt status footer (`LAST: PASS 88/100` or `NOT FLOWN YET`).
- Softkeys: `["Prev Msn", "Next Msn", "Arm Msn", "Debrief"]`.
- Encoder (`EC11`): CW/CCW flips missions (`page`); Push triggers `S3 (Arm Msn)` (`POST /api/v1/missions/select` + `complete` chime + re-render).

### Upgraded `msfs_debrief` Screen (`4gray`, `96,000` bytes)
- Keeps softkeys `["Prev Flt", "Next Flt", "PTT Coach", "Home"]` unchanged for full Phase 2 contract compatibility.
- When a `MissionEvaluation` exists for the viewed flight:
  - Map overlays the mission's target waypoint gates behind the track (dark ring + solid dot = hit, light gray ring = missed).
  - Right card black header reads `SCORE 84/100 | PASS` (or `NEEDS WORK`) with the mission tag.
  - Bottom section displays `MISSION CHECKS (5/6)` listing `[X]` / `[!]` checks first followed by `[OK]` checks (falling back to `WEAK SPOTS TO DRILL` when ungraded).

### Emulator (`/emulator`)
- Adds **Instructor Brief** toolbar button next to **MSFS Debrief** (fetches `/api/v1/missions`, opens `mission` in `landscape` at the active/recommended mission's index).
- Wires `S1–S4` and `EC11` for `mission`.
- Offline Mode guard for `mission` matches `msfs_debrief` (cleanly switches `state.screen = "idle"` with a log message).

---

## 8. Verification & Test Plan

1. **Unit tests (`server/tests/test_missions.py`):**
   - Runway-frame math & gate generation for both **RWY 23 RH** and **RWY 05 LH** (all south-side gates satisfy `south_m > 0`).
   - Grader pass/fail matrix across all 7 missions using synthetic ENU tracks (clean 3× T&G circuit passes; north-side intrusion fails; skipped gate fails; 2/3 T&Gs fails; drifting/hard landing fails; VRS/NR violations fail; hover drift & pedal-turn checks pass/fail).
   - Auto-recommender priority (weak-spot override vs syllabus-day fallback).
   - `MissionStore` atomic writes, per-profile isolation, and corrupt JSON recovery.
2. **API & Gemini integration tests:**
   - Auth + profile isolation across `/api/v1/missions`, `/api/v1/missions/active`, `/api/v1/missions/select`, `/api/v1/flights/{id}/evaluate`, and `/api/v1/flights/{id}/evaluation`.
   - `POST /api/v1/flights/debrief` auto-grades when a mission is armed (merging failed-check weak spots and returning `mission_evaluation`) while preserving exact `v1.0` behavior when no mission is armed.
   - `MockTransport` test verifying `POST /api/v1/voice/ptt?mode=debrief` injects `MissionEvaluation` checks into Gemini's `systemInstruction`.
3. **Renderer & visual verification:**
   - Assert exact `96,000`-byte `4gray` frames with all 4 gray levels for `mission` and graded `msfs_debrief` in both `landscape` and `portrait`.
   - Render preview PNGs after `encode_frame` → `unpack_4gray` and visually inspect for readability and zero clipping.
