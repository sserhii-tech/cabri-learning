# Cabri G2 E-Ink Flight Coach Tablet — Design Specification

**Date:** 2026-11-29
**Status:** Hardware Locked — Ready for Implementation Plan
**Target Repo (Upstream PWA):** `yaroslawaalice-W/cabri-g2-coach`
**Workspace:** `c:\code\cabri-learning`

---

## 1. Purpose & Vision

Build a dedicated, gift-ready e-ink flight-training kneeboard and desk companion for a PPL(H) student training on the **Guimbal Cabri G2** at **Lelystad Airport (EHLE)**. The device integrates seamlessly with her existing [`cabri-g2-coach`](https://github.com/yaroslawaalice-W/cabri-g2-coach) PWA via two-way GitHub sync (`progress_log.json`), while adding tactile aviation controls, Push-to-Talk (PTT) voice coaching & EHLE radio-telephony drills, live EHLE METAR/ATIS readouts, and an always-available offline aviation kneeboard.

### Core Goals
- **Dual-context usability:** Long-battery cordless kneeboard (couch / flight bag / EHLE) **and** docked desk/MSFS sim-rig avionics display.
- **Dual orientation:** Supports both **Portrait (`480×800`)** for lessons/quizzes and **Landscape (`800×480`)** for EHLE circuit maps, limits tables, and live ATIS dashboard using a single short-edge avionics control bar.
- **Offline resilience:** Essential EHLE diagrams, Cabri G2 quick-reference cards, cached daily lesson, weak spots, and 2 pre-generated A/B/C/D quizzes work with zero Wi-Fi; completed offline quizzes queue and sync to GitHub upon reconnect.
- **Build pragmatism:** Off-the-shelf breakouts + single small bezel perfboard + Docker container on existing Synology NAS (keeping ESP32 firmware lean and hardware assembly achievable in 1–2 weekends).

---

## 2. System Architecture

```
┌──────────────────────────────────────┐   LAN HTTP (Bearer)   ┌──────────────────────────────────────┐
│  Cabri G2 E-Ink Tablet (ESP32-S3)    │◄─────────────────────►│  Synology Docker: cabri-bridge       │
│  FireBeetle 2 S3 (16MB / 8MB PSRAM)  │                       │  Python 3.12 + FastAPI + Pillow      │
├──────────────────────────────────────┤                       ├──────────────────────────────────────┤
│ • Waveshare 7.5" V2 B&W (800×480)    │                       │ • Upstream sync: yaroslawaalice-W/   │
│   0.4s partial / 1.5s fast / 4s full │                       │   cabri-g2-coach (data.js + progress)│
│ • Dual-orientation avionics bezel    │                       │ • Gemini API: Lessons, Quizzes,      │
│   (4× softkeys, EC11, RGB PTT, Home) │                       │   PTT audio Q&A, RT drills, TTS      │
│ • SPM1423 PDM Mic + MAX98357A Amp    │                       │ • GitHub API: safe pull-merge-push   │
│ • LittleFS Offline Pack + Sync Queue │                       │   of progress_log.json               │
│ • Deep sleep (<0.5s RTC button wake) │                       │ • Live EHLE METAR/TAF -> Active RWY, │
└──────────────────────────────────────┘                       │   wind calc, spoken ATIS synthesis   │
                                                               │ • Pre-packed 1-bit / 4-gray frames   │
                                                               └──────────────────────────────────────┘
```

### Responsibility Split
| Layer | Responsibilities | Deliberately Excluded |
| :--- | :--- | :--- |
| **Synology Docker (`server/`)** | Gemini API calls (text + audio + TTS), GitHub `progress_log.json` merge/sync, upstream `data.js` sync, live EHLE METAR/TAF + ATIS synthesis, Pillow bitmap rendering & diagrams, Offline Bundle packing. | No direct hardware GPIO, no heavy headless browser (Chromium) or native Cairo DLLs. |
| **ESP32-S3 Firmware (`firmware/`)** | SPI e-paper rendering (partial/fast/full + anti-ghosting), PCF8574 + EC11 input handling, I2S WAV recording into PSRAM, raw PCM playback, LittleFS offline bundle & quiz-result queue, deep sleep & battery protection, Wi-Fi captive portal. | No Gemini/GitHub secrets on device, no complex HTML/Markdown layout engine, no MP3 decoder (uses raw 16 kHz PCM). |
| **3D Enclosure & Dock (`enclosure/`)** | 2-piece protective clamshell (front bezel + back shell with Cabri G2 motif), keycaps (including red PTT), and weighted dual-orientation desk/MSFS dock with magnetic USB-C channel. | No fragile custom pogo-pin PCBs. |

---

## 3. Functional Modes & User Experience

| Mode | Default Orientation | Online Behavior | Offline Behavior |
| :--- | :--- | :--- | :--- |
| **Home Menu** | Portrait | Shows `next_day`, progress bar (`X / 37`), battery %, Wi-Fi/sync badge, and 4 softkey shortcuts. | Same, with `OFFLINE` badge and local cached counts. |
| **Today's Lesson** | Portrait | Generates/fetches structured lesson for `next_day` (Ground Study, Key Numbers & Flows, MSFS EHLE Exercise); paginated via EC11; `Complete Day` pushes to GitHub. | Displays cached lesson for `next_day`; `Complete Day` queues in `pending_sync.json`. |
| **A/B/C/D Quiz** | Portrait | Generates 10Q or 20Q quiz (70% syllabus / 30% weak spots); pressing physical `S1–S4` gives 0.4 s partial-refresh grading + explanation + optional spoken readout; pushes score & weak spots to GitHub. | Runs from 2 pre-cached offline quizzes (10Q each); scores & missed concepts queue in `pending_sync.json` and auto-sync when back online. |
| **PTT Coach & EHLE RT Drill** | Portrait + Audio | Hold `PTT` from any screen to record up to 30 s (16 kHz mono WAV). Supports **Flight Coach Q&A / MSFS Debrief** and **EHLE Radio Drill** (Delivery `123.680` / Tower `135.180` phraseology critique + spoken readback). | Displays crisp `"Wi-Fi required for live PTT coach"` toast (no hang). |
| **Live EHLE Weather & ATIS** | Landscape | Fetches official live EHLE METAR/TAF (10 min cache). Shows active runway (**RWY 05 LH** vs **RWY 23 RH**), wind vector, headwind/crosswind vs. Cabri 35 kt hover limit, QNH, temp/dewpoint, density altitude, and **`Play ATIS`** softkey for realistic synthesized ATIS broadcast. | Shows last cached EHLE METAR with age timestamp (`CACHED 4h AGO`). |
| **Aviation Kneeboard & Diagrams** | Landscape (flippable) | Synced automatically as part of the Offline Bundle. | **100% offline always:** (1) EHLE Airport & South-Side Helicopter Circuit Diagram (`120.730 / 123.680 / 135.180`, `-13 ft`), (2) Cabri G2 V-Speeds & NR Green Arc (`515–540 RPM`), (3) ETL / VRS / Hover / Autorotation / Hover-Engine-Failure flows, (4) Current `weak_spots_to_drill`. |
| **Desk Idle Screen** | Landscape | Rendered right before entering deep sleep: Next Day status, top 3 Weak Spots, latest EHLE METAR & Active Runway, battery %. | Renders latest locally cached status + EHLE quick frequencies. |
| **Settings & Profiles** | Portrait + Web Portal | E-ink Settings screen cycles active **Pilot Profile** (`alice` GitHub-synced vs. `sandbox`/custom local JSON profiles), toggles audio/TTS, displays Wi-Fi SSID & Bridge URL, and launches the **Web Settings Portal** (Bridge URL, Device Token, Wi-Fi SSID scanner/selector + password, Profile manager). | Allows local profile switching & viewing cached connection config; `Wi-Fi Setup AP` works offline directly on ESP32. |

---

## 4. Confirmed Hardware Bill of Materials (BOM)

Locked to the confirmed **TinyTronics NL** order (+ flat LiPo battery sourced separately from Kiwi Electronics NL).

| Category | Component | Confirmed Model / TinyTronics SKU | Device Qty (Ordered) | Notes |
| :--- | :--- | :--- | :---: | :--- |
| Display | 7.5" B&W E-Paper HAT | Waveshare 7.5" E-Ink E-Paper Display (`WS-13504`, SKU `002722`) | 1 (1) | 800×480 B&W V2 with Driver HAT + cable included. Set HAT resistor switch to `0.47`. |
| MCU | ESP32-S3 Dev Board | DFRobot **FireBeetle 2 ESP32-S3-U** (`DFR0975-U`, SKU `005099`) | 1 (2) | **16 MB Flash / 8 MB OPI PSRAM**, `ETA6003` LiPo charger + JST PH 2.0, external 2.4 GHz u.FL antenna included. Leave OV2640 camera unplugged. |
| Battery | Flat LiPo Pack | **`505573`** 3.7 V **2500 mAh** (9.25 Wh) flat pouch LiPo (`75 × 55 × 5.5 mm`, built-in PCM + JST-PH 2.0) | 1 | Verify red/black JST-PH polarity against FireBeetle V1.2 back `Li-ion +/-` silkscreen before plugging in. |
| Mic | Digital I2S MEMS Mic | **Adafruit `ICS-43434` I2S MEMS Breakout** (PID `6049`, `13 × 17 mm`, bottom-port) | 1 | 3-wire digital I2S (`SD/SCK/WS` on `GPIO 16/18/38`, `SEL=GND`, `3V3` only). Mount **back face** against front bezel acoustic pinhole. |
| Amp | I2S Class-D Amp | DFRobot **`DFR0954` (`MAX98357A`) I2S Amplifier Module** (`18 × 18 mm`) | 1 | Powered from FireBeetle `VCC` (3.7–5 V); `<1 µA` sleep via `SD` pin. |
| Speaker | Slim Speaker | **Speaker 8 Ω 1 W 40 mm**, SKU `007512` | 1 (2) | ~5 mm thin round speaker; mount behind rear/side acoustic slots. |
| PTT Switch | Illuminated I2C Button | DFRobot **Gravity RGB LED Push Button Module — I2C (`DFR0991`)**, SKU `005113` | 1 (2) | Shares I2C bus (no extra GPIO). Color status: dim green = ready, red = recording, pulsing cyan = Gemini thinking, off = sleep. |
| Softkeys | Tactile Switches | **Tactile Pushbutton Momentary 4-pin 6×6×5 mm (`TACT`)**, SKU `000140` | 5 (10) | `S1/A`, `S2/B`, `S3/C`, `S4/D`, `HOME/BACK` mounted on bezel perfboard with 3D-printed keycaps. |
| Expander | I2C GPIO Expander | **`PCF8574` I2C IO Expander**, SKU `001084` | 1 (1) | Reads the 5 tactile switches over I2C + `INT` pin for `<0.5 s` deep-sleep wake. |
| Encoder | Rotary Encoder | DFRobot **Fermion `EC11` Rotary Encoder Module**, SKU `006241` | 1 (3) | Scroll pages, menus, volume; push to select / wake from deep sleep. |
| Prototyping | Hardware & I/O | Panel-mount USB-C breakout (`11 × 14 mm` PCB, `20 × 7 mm` faceplate), `70 × 50 mm` perfboards, `2× 1 MΩ` resistors + `1× 100 nF` cap, M2 & M3 screws + brass heat-set inserts, 1–2 mm EVA foam pad | 1 set | Deep sleep (`<200 µA`) provides 1+ month standby without a slide switch; recessed rear pinhole accesses FireBeetle `RST`. |

---

## 5. Electrical & GPIO Pinout Invariants

### FireBeetle 2 ESP32-S3-U (`DFR0975-U`) Pin Allocation
All **20 used pins** avoid boot strapping pins (`GPIO 0, 3, 45, 46, 47`), internal OPI PSRAM pins (`GPIO 33–37`), and native USB-CDC pins (`GPIO 19, 20`), leaving `GPIO 38` and strapping pins completely free.

| Subsystem | Signal | ESP32-S3 GPIO | Direction / Notes |
| :--- | :--- | :---: | :--- |
| **I2C Bus (`PCF8574` + `DFR0991` RGB PTT)** | `SDA` | `GPIO 1` | Shared bus: `PCF8574` (`0x20`) + `DFR0991` (`0x2A`, verify DIP addr) |
| | `SCL` | `GPIO 2` | 100–400 kHz |
| | `INT` | `GPIO 7` | **RTC wake** (`ext1` active-LOW — pressing `S1–S4` or `HOME` wakes tablet) |
| **EC11 Rotary Encoder (Fermion)** | `A` | `GPIO 4` | Quadrature phase A |
| | `B` | `GPIO 5` | Quadrature phase B |
| | `SW` | `GPIO 6` | **RTC wake** (`ext1` active-LOW — knob press wakes tablet) |
| **Battery Monitor** | `VBAT_ADC` | `GPIO 8` | `ADC1_CH7` via `1 MΩ / 1 MΩ` divider + `100 nF` cap from Battery `+` (`TP9`/JST `+`); ~2 µA draw |
| **Waveshare 7.5" V2 (SPI)** | `CS` | `GPIO 10` | Output |
| | `DC` | `GPIO 11` | Output |
| | `RST` | `GPIO 12` | Output |
| | `BUSY` | `GPIO 13` | Input |
| | `PWR` | `GPIO 14` | Output (`HIGH` active, `LOW` cuts HAT power in sleep — Rev 2.3+ HAT) |
| | `MOSI` (`DIN`) | `GPIO 15` | SPI MOSI |
| | `CLK` | `GPIO 17` | SPI SCK |
| **`ICS-43434` I2S Mic (I2S0 STD RX)** | `SD` (`DOUT`) | `GPIO 16` | Powered from `3V3` (NOT `5V`), `SEL/L-R` tied to `GND` |
| | `SCK` (`BCLK`) | `GPIO 18` | I2S bit clock |
| | `WS` (`LRCLK`) | `GPIO 38` (`D3`) | I2S word select (free non-strapping pin on FireBeetle V1.2) |
| **`MAX98357A` I2S Amp (I2S1 TX)** | `DIN` | `GPIO 9` | Data out |
| | `SD_MODE` | `GPIO 21` | Output (`HIGH` active, `LOW` `<1 µA` shutdown; mirrors onboard LED for debug) |
| | `BCLK` | `GPIO 43` | Bit clock (free because logging uses USB-CDC) |
| | `LRC` | `GPIO 44` | Left/Right clock |

### `PCF8574` & `DFR0991` Button Mapping
- **`PCF8574` (`0x20`, Active-LOW, `INT` wired to `GPIO 7`):**
  - `P0`: `S1` (`A`)
  - `P1`: `S2` (`B`)
  - `P2`: `S3` (`C`)
  - `P3`: `S4` (`D`)
  - `P4`: `HOME / BACK` (short = Back, long ≥ 800 ms = Home, double-press = Flip Portrait ↔ Landscape)
  - `P5–P7`: Spare
- **`DFR0991` RGB Push Button (`0x2A`, polled on I2C while awake):**
  - `PTT` (hold ≥ 200 ms = record PDM audio, release = send). RGB LED turned completely OFF (`0,0,0`) before entering deep sleep.
  - *Note:* Deep-sleep wake is triggered by any `S1–S4`, `HOME`, or `EC11` knob press (`GPIO 6 | GPIO 7`).

### Power Management & Deep Sleep
- **Active Wi-Fi + Audio:** ~120–250 mA peak -> ~6–9 hours active study on 1350 mAh LiPo.
- **Deep Sleep:** `PWR (GPIO 14) = LOW`, `SD_MODE (GPIO 21) = LOW`, `DFR0991` LED OFF, `SPM1423` clock stopped, ESP32-S3 `ext1` wake on `GPIO 6 | GPIO 7` (LOW) -> target `<150–250 µA` standby -> **2+ weeks** of shelf/kneeboard standby (and charges automatically whenever docked).
- **Inactivity Timer:** Auto-sleeps after **3 minutes** idle (renders Desk Idle Screen before sleeping).
- **Battery Protection:** Shows `LOW BATT` banner at `<15%` (`3.50 V`), forces safe Desk Idle + indefinite sleep at `<5%` (`3.30 V`) until charged.

---

## 6. Mechanical Design & 3D-Printed Enclosure / Dock

### Dimensions & Dual-Orientation Ergonomics
- **Panel Envelope:** `170.2 × 111.2 × 1.2 mm` (active area `163.2 × 97.9 mm`).
- **Target Tablet Size:** **`218 × 128 × 18 mm`** (fits flat on **Ultimaker S3 `230 × 190 mm`** build plate; screw-free front face clamped by 6× rear M3 screws into brass heat-set inserts; CAD & STLs in `enclosure/`).
- **Orientation Mechanics:**
  - **Portrait (`480×800`):** Control bezel at **bottom** (`S1–S4` horizontal directly below on-screen `A/B/C/D` softkey boxes; `PTT`, `HOME`, `EC11` below them).
  - **Landscape (`800×480`, rotated 90° CCW):** Control bezel becomes **right-hand avionics column** (`S1–S4` stacked vertically alongside on-screen softkey boxes like a Cabri EPM / G1000; `EC11` & `PTT` under right thumb).

### Enclosure Details (`enclosure/`)
- **2-Piece Clamshell:** Front bezel + Rear shell joined from the rear with **6× M2.5 brass heat-set inserts** (clean screw-free front face).
- **Glass Protection:** 1.5 mm protective front lip around active area + 1 mm EVA foam backing behind the display glass; internal ribs keep the LiPo pouch separated from the fragile glass backplane.
- **Acoustics & I/O:** Front mic grille aligned with `SPM1423` PDM mic port; slotted side/rear speaker grille for the 40 mm 8 Ω speaker; recessed slide power switch and flush USB-C cutout on the control edge; internal pocket to stick the 2.4 GHz u.FL antenna away from the e-ink glass & LiPo pouch.
- **Aesthetics:** Matte dark charcoal/black PLA or PETG body, **translucent/cutout window for the glowing `DFR0991` RGB PTT button**, 3D-printed tactile keycaps for `S1–S4` & `HOME`, recessed elastic kneeboard-strap slots on back, and subtle embossed **Cabri G2 rotor silhouette + `"EHLE • G2"`**.
- **Weighted Dual-Orientation Dock:** 30° angled stand with a hollow base chamber (weighted with spare hardware/coins), stepped cradle supporting **both Landscape (low-profile under MSFS monitor) and Portrait (reading stand)**, and an integrated clip channel for a **magnetic USB-C cable**.

---

## 7. Software Specification & API Contract

### 7.1 Synology Docker Bridge (`server/`)

#### Configuration (`.env` — never stored on ESP32)
```ini
DEVICE_TOKEN=<random-32-byte-hex>
GEMINI_API_KEY=<AIza...>
GEMINI_MODEL=gemini-4-hydrogen
GEMINI_TTS_MODEL=gemini-2.5-flash-preview-tts   # configurable fallback if model name changes
GITHUB_REPO=yaroslawaalice-W/cabri-g2-coach
GITHUB_TOKEN=<github_pat_...>
EHLE_METAR_CACHE_SECONDS=600
PORT=8742
```

#### Core Modules (`server/app/`)
1. `upstream_sync.py` — Periodically fetches `data.js` from `GITHUB_REPO` (caching locally under `/data/cache/`), safely parsing `SKILL_INSTRUCTIONS` and `DEFAULT_PROGRESS` without executing JS.
2. `github_sync.py` — Reads & writes `progress_log.json` using GitHub Contents API with SHA concurrency control. On write, always pulls latest remote JSON and merges:
   - `completed_days`: sorted union of local + remote day integers.
   - `next_day`: `max(remote.next_day, max(completed_days) + 1)`.
   - `quiz_history`: append new entries deduplicated by `(topic, score, timestamp/order)`.
   - `weak_spots_to_drill`: updated from latest graded quiz while preserving un-drilled remote entries.
3. `gemini_service.py` — Constructs system prompt matching `cabri-g2-coach` (`SKILL_INSTRUCTIONS` + live `progress_log.json`).
   - Lesson generation -> structured sections paginated cleanly into `480×800` cards.
   - Quiz generation -> parses `<quiz_json>` strictly with JSON schema validation and 1 automatic retry on malformed output.
   - PTT audio handler -> sends recorded 16 kHz WAV directly to Gemini multimodal input (`coach` mode or `rt_drill` mode) -> returns concise e-ink text + optional TTS audio converted to raw **16 kHz, 16-bit signed mono PCM**.
4. `ehle_weather.py` — Queries official AviationWeather.gov METAR/TAF API (`station=EHLE`), caches 10 min, computes:
   - Active Runway: **RWY 05** (heading 052°, **Left-Hand** south-side circuit) vs **RWY 23** (heading 232°, **Right-Hand** south-side circuit) based on headwind component.
   - Headwind / Crosswind components + warning badge if gusts exceed **25 kt** or Cabri **35 kt** max hover wind.
   - Density Altitude from field elevation (`-13 ft`), QNH, and OAT.
   - Spoken ATIS script (realistic EASA/Dutch Lelystad format) synthesized on demand to 16 kHz PCM.
5. `renderer.py` — Renders all screens and diagrams using pure **Pillow** (zero native Cairo/Chromium deps, razor-sharp pixel-aligned e-ink lines on Windows & Synology Docker) to exact `800×480` (Landscape) or `480×800` (Portrait, rotated internally to panel's `800×480` buffer) packed bitmaps:
   - **1-bit packed (`48,000` bytes):** Fast/partial refresh for menus, lessons, quizzes, PTT replies.
   - **2-bit 4-gray packed (`96,000` bytes):** High-contrast static diagrams (EHLE circuit map, Desk Idle dashboard).
   - Every screen draws aligned softkey boxes along the hardware button edge matching the active orientation.
   - Includes a **preview endpoint (`/debug/preview/{screen}`)** returning standard PNGs **and an interactive Browser Hardware Emulator (`/emulator`)** that decodes the exact packed `.epd` binary frames, simulates `S1–S4`, `HOME` (including 90° Portrait ↔ Landscape flip), `EC11` rotation/press, glowing `DFR0991` RGB PTT button (with live PC mic WAV capture & speaker 16 kHz PCM playback), simulated e-ink refresh cadence, and an `Online / Offline` flight-bag toggle before physical hardware arrives.
6. `offline_packer.py` — Builds a versioned manifest (`/api/v1/offline/manifest`) containing SHA-256 hashes of:
   - Static SVG-rendered diagrams: `ehle_circuit.epd` (Landscape), `cabri_limits.epd` (Landscape), `cabri_flows.epd` (Portrait).
   - Dynamic study snapshots: `weak_spots.epd`, `lesson_pages[0..N].epd`, `idle_dashboard.epd`.
   - Pre-rendered Offline Quizzes (2 × 10Q): compact `quiz_{n}.json` metadata (`topic`, `correct` answer letter, `concept` tag) paired with pre-rendered `quiz_{n}_q{i}.epd` question frames and `quiz_{n}_e{i}.epd` explanation frames (~1.9 MB total in 8 MB LittleFS), eliminating any need for a C++ text-layout engine on the ESP32.

#### HTTP API Endpoints (Authenticated via `Authorization: Bearer <DEVICE_TOKEN>`)
| Method & Path | Request | Response |
| :--- | :--- | :--- |
| `GET /api/v1/health` | — | `{ ok, next_day, completed_count, ehle_rwy, offline_bundle_version }` |
| `GET /api/v1/screen/{id}` | `?orientation=portrait\|landscape&page=0` | `application/octet-stream` packed `.epd` frame + headers `X-Pixel-Format`, `X-Total-Pages`, `X-Orientation`, `X-Audio-Id` |
| `POST /api/v1/lesson/prepare` | `{ force_refresh?: bool }` | `{ day, pages, cached }` |
| `POST /api/v1/lesson/complete` | `{ day: int }` | `{ ok, next_day, synced_github: bool }` |
| `POST /api/v1/quiz/generate` | `{ count: 10\|20 }` | `{ quiz_id, topic, question_count }` |
| `POST /api/v1/quiz/submit` | `{ topic, score, missed_concepts: string[], offline_id?: string }` | `{ ok, synced_github: bool, weak_spots_count }` |
| `POST /api/v1/voice/ptt` | Raw `audio/wav` (16 kHz mono) + `?mode=coach\|rt_drill` | `{ reply_id, pages, transcript_summary, audio_id }` |
| `GET /api/v1/ehle/atis` | `?include_audio=bool` | `{ metar_raw, active_rwy, circuit_dir, wind_kt, crosswind_kt, qnh, da_ft, audio_id }` |
| `GET /api/v1/audio/{audio_id}` | — | `application/octet-stream` raw 16 kHz 16-bit signed mono PCM |
| `GET /api/v1/offline/manifest` | — | `{ version, assets: [{ name, sha256, bytes }] }` |
| `GET /api/v1/offline/asset/{name}` | — | Raw `.epd` or `.json` file for LittleFS caching |
| `GET /api/v1/profiles` | — | `{ active_profile_id, profiles: [{ id, display_name, sync_github, github_repo, github_path, next_day, completed_count, active }] }` |
| `POST /api/v1/profiles` | `{ id, display_name, sync_github, github_repo?, github_path? }` | Created/updated `ProfileConfig` |
| `POST /api/v1/profiles/{id}/select` | — | Switches active profile (all `/api/v1/*` routes also honor optional `X-Profile-Id` header) |
| `POST /api/v1/profiles/{id}/reset` | — | Resets profile local progress JSON to default syllabus start (safe sandbox testing) |

### 7.2 ESP32-S3 Firmware (`firmware/`)
Built with **PlatformIO** (`framework = arduino`, `board = dfrobot_firebeetle2_esp32s3` with `OPI PSRAM` enabled and **16 MB partition table**: 4 MB App0 / 4 MB App1 OTA / 8 MB LittleFS).

#### Firmware Modules
- `display_driver`: Wraps Waveshare 7.5" V2 SPI (`GxEPD2`). Tracks `partial_refresh_count`; triggers an automatic clean **4.0 s full refresh** every **8 partial updates** to eliminate ghosting. Controls `PWR (GPIO 14)`.
- `input_manager`: Reads `PCF8574` (`0x20`) over I2C on `INT` interrupt + polls `DFR0991` RGB PTT button (`0x2A`) + hardware-debounced `EC11` rotary encoder. Drives `DFR0991` RGB status color (green/red/cyan/off) and emits clean semantic events (`SOFTKEY_1..4`, `ENC_CW`, `ENC_CCW`, `ENC_PRESS`, `HOME_SHORT`, `HOME_LONG`, `HOME_DOUBLE`, `PTT_DOWN`, `PTT_UP`).
- `audio_engine`: Uses `I2S0` in **PDM RX mode** (`SPM1423` on `CLK=18`, `DAT=16`) to record up to 30 s (`~960 KB`, 16 kHz 16-bit mono) directly into PSRAM on `PTT_DOWN`, framing a 44-byte WAV header on `PTT_UP`. Uses `I2S1` (`MAX98357A`) to stream 16 kHz PCM chunks from HTTP (single-channel preemptive — starting new audio or PTT stops any active clip) and synthesize lightweight cockpit chimes (`tick` 1200 Hz, `select` 880 Hz, `correct` 660→990 Hz, `incorrect` 330→240 Hz, `ptt_on` 1050 Hz, `ptt_off` 780 Hz, `complete` 523→659→784 Hz; silenced when muted in Settings) while asserting `SD_MODE = HIGH`, pulling `LOW` immediately when playback ends.
- `storage_sync`: Manages LittleFS `/offline/` cache and `/queue/pending_sync.json` (queuing `quiz_submit` and `lesson_complete` events created offline). On Wi-Fi wake, flushes `pending_sync.json` first, then checks `/api/v1/offline/manifest` in the background to incrementally pull updated offline assets only when hashes change.
- `wifi_manager & setup_portal`: Stores up to **10 remembered 2.4 GHz Wi-Fi networks** (SSID + password list) plus Bridge URL, `DEVICE_TOKEN`, and active `profile_id` in NVS (`Preferences`). On wake, fast-connects to the last-used network (~1 s), otherwise runs a 2.4 GHz scan and auto-connects to the strongest saved network (~2–3 s), falling back cleanly to `OFFLINE` mode within ~4 s if none are in range. Triggering **Settings → `S3 (WiFi AP)`** (or holding `S1 + HOME` at boot) starts a temporary `Cabri-G2-Setup` AP with a DNS captive portal (`192.168.4.1`) and renders a scannable **Wi-Fi QR code** on e-ink so a phone can scan, pick a newly scanned 2.4 GHz SSID, manage saved networks, and save credentials with zero PC required. *(Note: for iPhone Personal Hotspot, enable iOS "Maximize Compatibility" once so 2.4 GHz is broadcast.)*
- `ui_controller`: Lean state machine managing Home, Lesson, Quiz (local 0.4 s partial-refresh selection highlight over `[A]/[B]/[C]/[D]` + pre-rendered explanation card), PTT Voice, EHLE ATIS, Offline Kneeboard, Settings (Profile switch / Sound / Wi-Fi AP), and Desk Idle states.

---

## 8. Error Handling & Edge Cases

| Failure Scenario | Expected Behavior |
| :--- | :--- |
| **Wi-Fi unavailable / away from home** | After 4 s connection timeout, switch cleanly to `OFFLINE` mode; all Kneeboard diagrams, cached Lesson, Weak Spots, last EHLE METAR, and 2 Offline Quizzes remain fully usable. |
| **Synology NAS down / unreachable** | Same graceful fallback to `OFFLINE` mode with small status footer (`BRIDGE OFFLINE`). |
| **GitHub sync conflict with iPhone PWA** | Pull-before-push merge strategy guarantees `completed_days` and `quiz_history` from both devices are preserved; if GitHub fails transiently, changes stay queued locally and retry on next sync. |
| **Gemini malformed quiz JSON / timeout** | `gemini_service.py` validates `<quiz_json>`, retries once with stricter schema instruction, and falls back to an informative rendered error card (never freezes ESP32). |
| **PTT held too briefly (<2.0 s) or too long (>30 s)** | `<2.0 s` discarded locally (zero network/Gemini traffic) with brief toast (`Hold PTT >= 2s to Speak`) and server-side `<2.0 s` WAV rejection (`400`); `>30 s` auto-stops recording and submits cleanly with chime. |
| **Low battery during Wi-Fi sync** | Below 15%, displays warning banner; below 5%, skips Wi-Fi sync, renders `PLEASE CHARGE` Desk Idle screen, powers down HAT & Amp, and enters deep sleep. |

---

## 9. Verification & Phased Delivery Plan

Because the project spans three clean subsystems, implementation proceeds in **3 independently verifiable phases**:

1. **Phase 1 — Synology Docker Bridge (`server/`)** *(No hardware required — start immediately)*
   - Automated `pytest` suite covering: EHLE METAR parsing & runway/crosswind math (`RWY 05` vs `23`), `progress_log.json` conflict-free merge logic, `<quiz_json>` extraction/validation, offline bundle hashing, and bitmap byte-size assertions (`48,000` / `96,000` bytes).
   - Visual verification via `/debug/preview/*` PNG gallery confirming crisp readability in both Portrait (`480×800`) and Landscape (`800×480`).
   - Deployed via `docker compose up -d` on Synology NAS and verified over LAN.

2. **Phase 2 — Bench Electronics & ESP32-S3 Firmware (`firmware/`)**
   - Incremental breadboard bring-up tests:
     1. Waveshare 7.5" V2 SPI test pattern + 0.4 s partial refresh + `PWR` cutoff verification.
     2. `PCF8574` 5-button + `DFR0991` RGB PTT + `EC11` + `ext1` deep-sleep wake test.
     3. `SPM1423` PDM mic 5 s loopback capture -> `MAX98357A` + 40 mm speaker playback test.
     4. Battery ADC calibration + multimeter deep-sleep current check (`<200 µA` target).
   - End-to-end LAN integration against Synology `cabri-bridge` (Lesson, Quiz, PTT Radio Drill, Live EHLE ATIS, Offline Flight-Bag Mode, and verified 2-way sync with her iPhone PWA).

3. **Phase 3 — 3D-Printed Enclosure & Dock (`enclosure/`)**
   - Parametric OpenSCAD models + tolerance test prints (screen pocket, button spacing, EC11 shaft clearance, heat-set insert bosses, magnetic USB-C dock channel).
   - Perfboard bezel soldering, final clamshell assembly, drop/bag flex check, and full gift-readiness walkthrough.


---

## 10. Phase 2 Addendum: MSFS 2024 Companion Integration

`cabri-bridge` integrates directly with the **`msfs-companion`** SimConnect telemetry recorder (`v1.0` contract) to turn real Cabri G2 simulator sorties into e-ink scorecards, weak-spot drills, and telemetry-grounded PTT coaching:

- **Flight Debrief Ingestion & Per-Profile Storage (`server/app/msfs_store.py`):**
  - `POST /api/v1/flights/debrief?merge_weak_spots=true` accepts `FlightDebriefPayload` (`schema_version = "1.0"`, parsed via `MsfsFlightDebrief` with `ConfigDict(extra="ignore")`), validates `session_id` (`^[A-Za-z0-9][A-Za-z0-9._-]{0,63}\Z`), writes atomically to `data/profiles/<profile_id>/msfs_flights/<session_id>.json` (retaining up to 50 newest flights by `started_at_utc`), and merges normalized `detected_weak_spots` into the target profile's `progress_log.json` (and GitHub when enabled).
  - Read routes: `GET /api/v1/flights?limit=20`, `GET /api/v1/flights/latest`, `GET /api/v1/flights/{session_id}`, plus additive `msfs_flight_count` and `latest_msfs_score` fields on `GET /api/v1/health`.
- **4-Gray E-Ink Flight Scorecard (`msfs_debrief`):**
  - `GET /api/v1/screen/msfs_debrief?orientation=landscape|portrait&page=0` renders a `4gray` (`96,000` byte) scorecard featuring an isotropic **EHLE RWY 05/23** centerline + ENU ground/airborne track plot, **NR / MAP / Torque / VRS / Wind / Touchdowns / Hover** summary metrics, weak spots, and softkeys `["Prev Flt", "Next Flt", "PTT Coach", "Home"]` (`X-Total-Pages = max(1, total_flights)`).
  - `/emulator` adds an **MSFS Debrief** toolbar button with `S1/S2` & `EC11` flight paging and `S3` / knob-push telemetry PTT debrief.
- **Telemetry-Aware PTT Coaching & Study Context (`server/app/gemini_service.py`):**
  - `POST /api/v1/voice/ptt` (as well as lesson/quiz generation) automatically injects the active profile's latest `MsfsFlightDebrief` (`coach_prompt_context`, NR/MAP/VRS/touchdown/hover metrics, and detected weak spots) into Gemini system prompts and telemetry-grounded mock coach responses.
