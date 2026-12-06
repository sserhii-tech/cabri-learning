# Cabri G2 E-Ink Tablet — ESP32-S3 Firmware (`firmware/`)

PlatformIO firmware for the **DFRobot FireBeetle 2 ESP32-S3-U V1.2** (`16 MB QIO Flash / 8 MB OPI PSRAM`).

See [../enclosure/WIRING.md](../enclosure/WIRING.md) for exact pin-to-pin wiring and pre-power-on multimeter checks.

---

## 1. Production Tablet Firmware (`cabri_tablet`, default)

Build and flash the full **Cabri G2 Flight Coach Tablet** firmware:

```powershell
Set-Location C:\code\cabri-learning\firmware
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -e cabri_tablet -t upload -t monitor
```

*(If PlatformIO doesn't auto-detect the USB-CDC COM port on a brand-new board, hold `BOOT`, tap `RST`, release `BOOT`, and run the upload command again.)*

### First-Time Setup & Wi-Fi OTA (`/ota`)
Because the panel-mount USB-C port is power-only once the enclosure is closed, all configuration and future firmware updates happen wirelessly via the built-in Captive Portal:
1. On first boot (or anytime by **holding `S1 + HOME` on boot**, or selecting **Settings → `S4` Wi-Fi AP**), the E-Ink screen displays a scannable **QR code** for Wi-Fi network **`Cabri-G2-Setup`** (password: `cabrig2g2`, URL `http://192.168.4.1`).
2. Scan with a phone to configure:
   - Up to **10 saved 2.4 GHz Wi-Fi networks** (home, flight school, phone hotspot)
   - **Cabri Bridge URL** (default `https://cabri.oliebol.synology.me`), **Bearer Token**, and **Pilot Profile** (`alice` / `sandbox`)
   - **MSFS Companion LAN URL** (e.g. `http://192.168.1.50:8765` when running `msfs-companion --lan`)
   - **Speaker Volume (`0–100%`)**
3. **Wireless Firmware Updates (`/ota`):** At the bottom of `http://192.168.4.1`, upload `.pio/build/cabri_tablet/firmware.bin` directly over Wi-Fi!

### 6-Category Menu & Controls
Turn the **`EC11` rotary knob** to scroll and **click `EC11`** to open, or use the `S1–S4` quick-jump softkeys:

1. **Lesson** — Daily PPL(H) syllabus lesson with paging & `Complete Day` GitHub sync (plus offline LittleFS cache).
2. **Quiz** — 10-question adaptive quiz with `A–D` softkeys, audio chimes, spoken explanation (`S3`), and weak-spot tracking (online + offline).
3. **Communications Trainer** — Live **EHLE ATIS** with synthesized audio playback (`S1`), **EHLE RT Drill** voice practice via `PTT`, and **EHLE South Circuit** reference.
4. **Simulator Practice**
   - **Live Coach (`:8765` LAN):** Connects directly to `msfs-companion --lan` on your PC! Pick any of the 8 training drills, fly with a real-time (~1 Hz partial-refresh) **4-Axis Avionics Director** (Collective, 2D Cyclic, Pedals, Primary Cue banner, live Targets, `DFR0991` RGB severity LED, and warning chimes), then view the 5-criterion debrief and sync straight to Cabri Bridge! *(Auto-sleep is disabled while a drill is active.)*
   - **Instructor Missions:** Browse & arm any of the 9 EHLE syllabus missions (`S3` Arm Mission).
   - **MSFS Flight Debriefs:** Review logged MSFS 2024 flights + EHLE track plots and request AI telemetry debrief (`S3`).
5. **Kneepad Mode (100% Offline-Ready)** — 8 interactive **Cabri G2 Checklists** (`EC11` tick/toggle + `S3` Reset), **EHLE Circuit Diagram**, **Cabri G2 Limitations**, **Emergency Memory Flows**, and **Weak Spots**.
6. **Settings** — `S1` Cycle Profile, **`S2` Volume step (`0–100%`) + `EC11` fine `±5%` volume control**, `S3` Sync Offline Flight-Bag Pack to LittleFS, `S4` Launch Wi-Fi Setup QR & OTA Portal.

### Global Hardware Shortcuts
| Input | Action |
| :--- | :--- |
| **`PTT` (Hold `>= 2.0 s`)** | Record voice question (`ICS-43434` → PSRAM) from any screen → AI Coach or EHLE RT Drill reply + spoken TTS on speaker (press any key to stop playback) |
| **`HOME` (Short press)** | Return to 6-category Home menu |
| **`HOME` (Double press)** | Toggle Portrait ↔ Landscape orientation (saved to NVS) |
| **`HOME` (Long press `>= 0.8 s`)** | Render Desk Dashboard & enter ultra-low-power deep sleep (wake on `HOME` or `EC11` click; auto-sleeps after 3 min idle) |
| **`S1 + HOME` (Hold on boot)** | Force launch `Cabri-G2-Setup` QR & `/ota` Portal |

---

## 2. Bench Bring-Up Firmware (`bringup`)

Flash this **before closing the 3D-printed clamshell** (or on a fresh replacement board) to verify every soldered wire and module independently:

```powershell
Set-Location C:\code\cabri-learning\firmware
& "$env:USERPROFILE\.platformio\penv\Scripts\pio.exe" run -e bringup -t upload -t monitor
```

### What `bringup` Verifies Automatically on Boot
1. **Flash & OPI PSRAM:** Confirms `16 MB Flash` + `8 MB OPI PSRAM` and allocates a 160 KB (5-second) recording buffer in PSRAM.
2. **2.4 GHz u.FL Wi-Fi Antenna:** Scans nearby 2.4 GHz networks and displays strongest SSID + RSSI.
3. **Battery Voltage (`A3/IO8`):** Reads the `470 kΩ / 470 kΩ + 100 nF` divider (`2.0×` ratio) and prints voltage + `%`.
4. **I2C Bus (`IO1/SDA`, `IO2/SCL`):** `0x20` (`HW-171 PCF8574` + `INT` on `IO7`) and `0x2A` (`DFR0991` RGB PTT).
5. **`DFR0954` + 40 mm Speaker (`I2S1 TX`):** Startup chime (`C5-E5-G5`) and clean DMA drain before `SD` (`IO21`) shutdown.
6. **Waveshare 7.5" V2 E-Ink Display (`GxEPD2_750_GDEY075T7`):** 2 ms HAT reset pulse, `800×480` border + softkeys + live checklist.
