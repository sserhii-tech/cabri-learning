# Cabri G2 E-Ink Tablet — 3D-Printable Enclosure (`Ultimaker S3`)

Parametric, watertight CAD enclosure (`218 × 128 × 18 mm`) engineered specifically for the **Ultimaker S3 (`230 × 190 × 200 mm`)** and your exact measured hardware components.

---

## STL Files Ready for Ultimaker Cura (`enclosure/stl/`)

| # | File | Print Size (`X × Y × Z`) | Print Orientation | Est. Time (AA 0.4, 0.2 mm) | Notes |
| :---: | :--- | :---: | :--- | :---: | :--- |
| **0** | [`cabri_fit_test_coupon.stl`](stl/cabri_fit_test_coupon.stl) | `68 × 38 × 9 mm` | Flat on bed | **~15 min** | **PRINT THIS FIRST!** Verify `DFR0991` cap cutout, `EC11` bore, `6×6` tact socket, M2/M3 heat-set inserts, and USB-C faceplate before printing the full shells. |
| **1** | [`cabri_keycaps_set.stl`](stl/cabri_keycaps_set.stl) | `108 × 16.5 × 9.5 mm` | Flat (flanges down) | ~20 min | 4× `S1–S4` caps, 1× `HOME` pill cap, 1× low-profile knurled `EC11` D-shaft knob. |
| **2** | [`cabri_tact_carrier.stl`](stl/cabri_tact_carrier.stl) | `31.8 × 107 × 4.6 mm` | Flat (plate down) | ~18 min | Snap-in internal carrier holding all 5× `6×6×5 mm` tactile switches at exact keycap alignment (no perfboard cutting required). |
| **3** | [`cabri_front_bezel.stl`](stl/cabri_front_bezel.stl) | `218 × 128 × 8.2 mm` | **Face-down** (pre-flipped) | ~2.5 h | Screw-free front face, Waveshare 7.5" V2 glass pocket, keycap chimneys, glowing PTT window, `ICS-43434` mic pinhole, 6× M3 + 2× M2 insert bosses. |
| **4** | [`cabri_rear_shell.stl`](stl/cabri_rear_shell.stl) | `218 × 128 × 11.0 mm` | **Back-down** | ~4 h | Dedicated bays for `505573` 2500 mAh LiPo, 40 mm speaker + grille slots, `DFR0954` amp, Waveshare HAT Rev2.3, FireBeetle 2 ESP32-S3, `PCF8574`, `DFR0991` PTT, `EC11`, u.FL antenna pocket, flush USB-C port, and kneeboard strap slots. |
| **5** | [`cabri_desk_dock.stl`](stl/cabri_desk_dock.stl) | `112 × 88 × 64.5 mm` | Base-down (or on side) | ~3.5 h | Weighted 28° dual-orientation stand (Landscape under MSFS monitor + Portrait reading) with underside USB-C cable channel & coin-weight pocket. |

### Recommended Ultimaker S3 / Cura Settings
- **Material:** Matte Black **PLA** or **PETG** (PETG recommended if left in a sunlit cockpit/flight bag!).
- **Print Core:** `AA 0.4` (nozzle `0.4 mm`), Layer height **`0.20 mm`** (`0.15 mm` for `cabri_keycaps_set.stl` for super crisp knurling).
- **Walls / Infill:** `3` wall lines (`1.2 mm`), `4` top/bottom layers, `20%` gyroid infill.
- **Supports:** **None required** for `cabri_front_bezel`, `cabri_rear_shell`, `cabri_tact_carrier`, `cabri_keycaps_set`, or `cabri_fit_test_coupon`! (For `cabri_desk_dock`, print on its side OR enable touching-buildplate supports only under the bottom cable slot.)
- **Adhesion:** `Skirt` (or `5 mm Brim` on `cabri_front_bezel` / `cabri_rear_shell` to guarantee zero corner warp on glass!).

---

## Fastener & Brass Heat-Set Insert Map

| Location | Qty | Hardware | Notes |
| :--- | :---: | :--- | :--- |
| Front bezel perimeter bosses (6×) | 6 | **M3** brass heat-set inserts + **M3 × 10 mm** SHCS/BHCS | Screws enter from rear counterbores → screw-free front face! |
| Front bezel tact carrier bosses (2×) | 2 | **M2** brass heat-set inserts + **M2 × 6 mm** | Secures `cabri_tact_carrier.stl` behind `S1–S4` & `HOME`. |
| `DFR0991` RGB PTT standoffs (rear shell) | 4 | **M3** short heat-set inserts + **M3 × 6 mm** | Standoff height `2.0 mm` positions glowing cap `~3 mm` proud of front bezel. |
| `EC11` rotary encoder ears (rear shell) | 2 | **M3** short heat-set inserts + **M3 × 6 mm** | `25 mm` center-to-center pitch; solder flexible wires directly to PCB pads (skip pin headers!). |
| FireBeetle 2 ESP32-S3 & HAT Rev2.3 (rear shell) | 8 | **M2 × 4–5 mm** (self-tapping into Ø 2.0 mm pilots) | Or secure with a dab of hot glue / M2 nylon washers. |
| Adafruit `ICS-43434` mic (front bezel inside) | 2 | **M2 × 4 mm** | **CRITICAL:** `ICS-43434` is **bottom-port** — mount the **back face** (gold acoustic ring) flush against the front bezel `Ø 2.2 mm` pinhole! |
| Panel-mount USB-C faceplate (bottom wall) | 2 | **M2 × 6 mm** | Wire `V / D- / D+ / G` to FireBeetle `VUSB / USB_D- / USB_D+ / GND`. |

---

## Assembly Order & Key Tips

1. **Test-fit first:** Print `cabri_fit_test_coupon.stl` (~15 min). Test-press M3 & M2 inserts, slide in the `DFR0991` cap, snap a `6×6` tactile switch, check `EC11` shaft bore and USB-C faceplate. If any dimension needs ±0.2 mm tuning for your filament, edit the constants at the top of [`generate_enclosure.py`](generate_enclosure.py) and re-run:
   ```powershell
   uv run --with manifold3d --with trimesh --with numpy --with pillow python enclosure/generate_enclosure.py
   ```
2. **Pre-wire & bench-test BEFORE closing the clamshell:**
   - **Verify LiPo JST-PH polarity** against FireBeetle 2 ESP32-S3's back silkscreen (`Li-ion +` on center side, `-` toward USB-C) before plugging in!
   - Set Waveshare Driver HAT Rev2.3 switches: **Display Config = `B (0.47R)`**, **Interface Config = `0 (4-line SPI)`**.
   - **Adafruit `ICS-43434` I2S Mic wiring (`3.3 V` only!):** `SD → GPIO 16`, `SCK → GPIO 18`, `WS → GPIO 38 (D3)`, `SEL/L-R → GND`, `3V → 3V3`, `GND → GND`.
3. **Protect the E-Ink glass:** Lay the Waveshare 7.5" V2 panel face-down into `cabri_front_bezel`, route its amber FPC ribbon cleanly through the bottom notch, and place a **1–2 mm EVA foam pad** across the back of the glass before closing `cabri_rear_shell` so zero hard edges press against the glass backplane.
4. **Stick the 2.4 GHz u.FL antenna** into the top interior channel of `cabri_rear_shell` (well clear of the LiPo aluminum pouch!).
5. **Drop in the keycaps** (`S1–S4`, `HOME`) into `cabri_front_bezel` face-down, screw in the pre-wired `cabri_tact_carrier` (`2× M2`), close `cabri_rear_shell` over `cabri_front_bezel`, tighten the **6× M3** rear screws, and press the `EC11` knob onto the protruding D-shaft!
