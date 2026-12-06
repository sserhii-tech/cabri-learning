# Cabri G2 E-Ink Tablet — Soldering & Wiring Guide

Complete bench wiring guide tailored to your exact delivered boards (`FireBeetle 2 ESP32-S3 V1.2`, `Waveshare 7.5" V2 + Driver HAT Rev2.3`, `Adafruit ICS-43434`, `DFRobot DFR0954`, `DFRobot DFR0991`, `DFRobot Fermion EC11`, `HW-171 PCF8574`, `505573` 2500 mAh LiPo, `40 mm 8 Ω 1 W` speaker, 5× `6×6×5 mm` tactile switches, and `11×14 mm` panel-mount USB-C breakout).

---

## 1. Critical Safety Checks (Do These BEFORE Plugging Anything In)

> [!CAUTION]
> **1. Verify LiPo JST-PH Polarity Before Plugging In!**
> Third-party LiPo packs (`505573`) frequently have red (`+`) and black (`-`) **reversed** relative to DFRobot FireBeetle boards. Look at the back of your FireBeetle 2 ESP32-S3 V1.2 next to the white JST-PH socket (`Li-ion +` is toward the center of the board, `-` is toward the USB-C edge). Hold the battery plug next to the socket before inserting:
> - **Red wire MUST line up with `+`**, **Black wire MUST line up with `-`**.
> - If reversed, gently lift the two tiny white plastic retaining tabs on the JST plug with a needle/tweezers, slide both metal crimps out, swap them, and click them back in until they lock. Never let the bare red and black pins touch!

> [!WARNING]
> **2. Keep the Three Power Rails Strictly Separate**
> | FireBeetle Rail | Voltage | Connect ONLY These Modules |
> | :--- | :---: | :--- |
> | **`3V3`** | Regulated `3.3 V` | `Waveshare HAT (VCC)`, `Adafruit ICS-43434 (3V)`, `HW-171 PCF8574 (VCC)`, `DFR0991 PTT (VCC)`, `Fermion EC11 (VCC)` |
> | **`VCC`** | `3.7–5.0 V` (Battery or USB) | **`DFR0954` Audio Amp (`VCC`) ONLY** — never connect `ICS-43434` here (it is 3.3 V max and will fry!). |
> | **`VUSB`** | `5.0 V` USB input | **Panel-mount USB-C breakout (`V`) ONLY** — feeds the onboard `ETA6003` LiPo charger. |

> [!IMPORTANT]
> **3. Set Hardware Switches & Jumpers Now (Before Mounting)**
> - **Waveshare e-Paper Driver HAT Rev2.3:**
>   - **Display Config switch** → **`B`** (`0.47 Ω` resistor — required for 7.5" V2)
>   - **Interface Config switch** → **`0`** (`4-line SPI`)
> - **`HW-171` `PCF8574` I2C Expander:**
>   - All **3 yellow jumpers (`A0`, `A1`, `A2`)** seated on the **`-`** side (closest to the black `J5` socket — matches your photo!) → I2C address **`0x20`**.
> - **`DFR0991` RGB PTT Button:**
>   - Leave at default I2C address **`0x2A`** (no collision with `0x20`).
> - **FireBeetle OV2640 Camera:** Leave unplugged.

---

## 2. System Power & Bus Architecture

```mermaid
flowchart LR
  USB["USB-C Panel Breakout<br/>(V, D-, D+, G)"] -->|VUSB, D-, D+, GND| FB["FireBeetle 2 ESP32-S3 V1.2<br/>(16MB Flash / 8MB PSRAM)"]
  LIPO["505573 2500mAh LiPo<br/>(JST-PH — CHECK +/-!)"] -->|JST-PH| FB
  LIPO -.->|"Optional: 1M / 1M + 100nF"| ADC["A3/IO8 (VBAT)"]
  ADC -.-> FB

  FB -->|"3V3 + GND Bus Strip"| PWR3["3V3 / GND Distribution<br/>(snipped perfboard center rails)"]
  FB -->|"SPI (IO15,17,10,11,12,13,14)"| HAT["Waveshare HAT Rev2.3<br/>(B=0.47R, 0=4-line SPI)"]
  PWR3 -->|3V3, GND| HAT

  FB -->|"I2S0 RX (IO16,18,38)"| MIC["Adafruit ICS-43434 Mic<br/>(3.3V ONLY, SEL=GND)"]
  PWR3 -->|3V3, GND| MIC

  FB -->|"I2S1 TX (IO9,43,44,21) + VCC"| AMP["DFR0954 MAX98357A Amp<br/>(Powered from VCC!)"]
  AMP -->|"SPK+ / SPK-"| SPK["40mm 8Ω 1W Speaker"]

  FB -->|"I2C (IO1/SDA, IO2/SCL) + INT(IO7)"| PCF["HW-171 PCF8574 (0x20)<br/>J3 In -> J5 Pass-Through"]
  PWR3 -->|3V3, GND| PCF
  PCF -->|"P0..P4 + Common GND"| KEYS["5× 6×6 Tactile Switches<br/>(S1–S4, HOME in Carrier)"]
  PCF -->|"J5 Pass-Through (VCC,GND,SDA,SCL)"| PTT["DFR0991 RGB PTT (0x2A)"]

  FB -->|"Quadrature + Wake (IO4,5,6)"| EC11["Fermion EC11 Encoder<br/>(A, B, C)"]
  PWR3 -->|3V3, GND| EC11
```

---

## 3. Master Pin-to-Pin Wiring Tables

Every pin name in the **FireBeetle Silkscreen** column matches the exact text printed on the back of your **FireBeetle 2 ESP32-S3 V1.2**. Zero boot-strapping (`IO0, IO3, IO45–47`), PSRAM (`IO33–37`), or USB (`IO19–20`) conflicts.

### A. Waveshare 7.5" V2 Driver HAT Rev2.3 (9-Wire SPI Harness)
*Cut the included 8/9-pin PH2.0 cable to ~10–12 cm (or use thin 28 AWG silicone wire) and solder directly to the FireBeetle pads.*

| HAT Silkscreen (Left → Right) | FireBeetle 2 S3 Silkscreen | Notes |
| :--- | :--- | :--- |
| `VCC` | `3V3` (via `3V3` bus strip) | Do NOT use `5V`/`VCC` |
| `GND` | `GND` (via `GND` bus strip) | Common ground |
| `DIN` | `IO15/MOSI` | SPI MOSI |
| `CLK` | `IO17/SCK` | SPI SCK |
| `CS` | `A4/IO10` | Chip Select |
| `DC` | `A5/IO11` | Data / Command |
| `RST` | `D12/IO12` | Reset |
| `BUSY` | `D11/IO13` | Busy input |
| `PWR` | `D10/IO14` | Cuts HAT power in deep sleep (`LOW` = off) |

---

### B. Adafruit `ICS-43434` Digital I2S Microphone (Front Bezel)
> [!WARNING]
> **Mount back-face down against the front bezel pinhole!** Solder wires **flat onto the front/component side** (or trim protruding leads completely flush on the back) so the gold acoustic ring on the back sits flush against the front bezel mic hole with zero air gap.

| `ICS-43434` Pin | FireBeetle 2 S3 Silkscreen | Notes |
| :--- | :--- | :--- |
| `3V` | `3V3` (via `3V3` bus strip) | **3.3 V ONLY — never 5 V!** |
| `GND` | `GND` (via `GND` bus strip) | Common ground |
| `SEL` | **Bridge directly to `ICS-43434` `GND`** | Selects Left channel with a short jumper wire on the mic board |
| `DOUT` | `IO16/MISO` | I2S0 Data In |
| `BCLK` | `IO18/D6` | I2S0 Bit Clock |
| `LRCL` | `IO38/D3` | I2S0 Word Select (`LRCLK`) |

---

### C. DFRobot `DFR0954` (`MAX98357A`) Amp + 40 mm Speaker (Rear Shell)

| `DFR0954` Pin | Connects To | Notes |
| :--- | :--- | :--- |
| `VCC` | FireBeetle **`VCC`** | Battery/USB rail (`3.7–5.0 V`) for loud, clean audio |
| `GND` | FireBeetle `GND` (via `GND` bus strip) | Common ground |
| `GAIN` | *(Leave unconnected)* | Default `9 dB` gain (tie to `GND` later if you want louder `12 dB`) |
| `DIN` | FireBeetle `IO9/D7` | I2S1 Audio Data Out |
| `BCLK` | FireBeetle `IO43/TXD` | I2S1 Bit Clock (serial logging uses USB-CDC) |
| `LRC` | FireBeetle `IO44/RXD` | I2S1 Left/Right Clock |
| `SD` | FireBeetle `D13/IO21` | Shutdown control (`LOW` = `<1 µA` sleep) |
| `SPK+` | 40 mm Speaker **`+`** tab | Twist `+`/`-` pair together (~5–6 cm) to reduce noise |
| `SPK-` | 40 mm Speaker **`-`** tab | Matches `-` marking on the speaker magnet |

---

### D. Shared I2C Bus: `HW-171` `PCF8574` (`0x20`) + `DFR0991` RGB PTT (`0x2A`)
*Take advantage of the `HW-171`'s built-in I2C pass-through: feed I2C from the FireBeetle into `J3` (male pins) and daisy-chain the `DFR0991` directly out of `J5` (black female header)!*

| Source Pin | Destination Pin | Notes |
| :--- | :--- | :--- |
| `PCF8574` (`J3`) `VCC` | `3V3` bus strip | `3.3 V` logic |
| `PCF8574` (`J3`) `GND` | `GND` bus strip | Common ground |
| `PCF8574` (`J3`) `SDA` | FireBeetle `IO1/SDA` | Shared I2C data |
| `PCF8574` (`J3`) `SCL` | FireBeetle `IO2/SCL` | Shared I2C clock |
| `PCF8574` (`J1`) **`INT`** | FireBeetle `IO7/D5` | **RTC deep-sleep wake** (check silkscreen on underside of `HW-171` to identify which end pin is `INT`) |
| `PCF8574` (`J5`) `VCC, GND, SDA, SCL` | `DFR0991` `VCC, GND, SDA, SCL` | 4-wire daisy-chain to front bezel (~10–12 cm slack so clamshell opens like a book) |
| `DFR0991` `INT` *(if present)* | *(Leave unconnected)* | Polled over I2C while awake |

---

### E. 5× `6×6×5 mm` Tactile Switches (`S1–S4`, `HOME` inside `cabri_tact_carrier.stl`)
*Verify which two legs of a `6×6` tactile switch are shorted internally vs. switched using your multimeter in continuity/beep mode before soldering!*
- One side of **all 5 switches** ties together into a single daisy-chained **`GND` wire** → `GND` bus strip.
- The switched leg of each button connects to `HW-171` `J1` (yellow pins — check silkscreen `P0–P7` on the underside of the blue PCB):

| Tactile Switch (Landscape Top → Bottom) | `PCF8574` (`J1`) Pin | Function |
| :--- | :--- | :--- |
| **`S1`** (Top softkey) | `P0` | Softkey 1 / Quiz `A` |
| **`S2`** | `P1` | Softkey 2 / Quiz `B` |
| **`S3`** | `P2` | Softkey 3 / Quiz `C` |
| **`S4`** (Bottom softkey) | `P3` | Softkey 4 / Quiz `D` |
| **`HOME`** (Below mic, above PTT) | `P4` | Short = Back · Long = Home · Double = Rotate 90° |
| `P5`, `P6`, `P7` | *(Leave unconnected)* | Spare |

---

### F. DFRobot Fermion `EC11` Rotary Encoder (Front Bezel)
> [!TIP]
> **Do NOT solder pin headers onto the `EC11`!** Solder 5 thin flexible wires (28–30 AWG silicone) directly into the 5 holes (`VCC`, `GND`, `A`, `B`, `C`) and route them flat along the front bezel so the clamshell closes with generous clearance.

| `EC11` Silkscreen Pad | FireBeetle 2 S3 Silkscreen | Notes |
| :--- | :--- | :--- |
| `VCC` | `3V3` (via `3V3` bus strip) | Powers onboard pull-ups |
| `GND` | `GND` (via `GND` bus strip) | Common ground |
| `A` | `A0/IO4` | Quadrature phase A |
| `B` | `A1/IO5` | Quadrature phase B |
| `C` | `A2/IO6` | Push-button switch (**RTC deep-sleep wake**) |

---

### G. Panel-Mount USB-C Breakout (Bottom Edge of Rear Shell)

| USB-C Breakout Pad | FireBeetle 2 S3 Silkscreen | Notes |
| :--- | :--- | :--- |
| `V` | **`VUSB`** (back pad) | 5 V charging + power input (use 24–26 AWG) |
| `D-` | **`USB_D-`** | Twist `D-` and `D+` together tightly, keep short (~4–5 cm) |
| `D+` | **`USB_D+`** | Enables USB-CDC flashing & serial monitor through the case! |
| `G` | **`GND`** (back pad) | Use 24–26 AWG |

> [!NOTE]
> **USB-C Cable Note:** Simple 4-pin (`V/D-/D+/G`) breakouts sometimes omit the `5.1 kΩ` `CC1`/`CC2` pulldown resistors. They always work with a **USB-A → USB-C cable**; test with a **USB-C → USB-C** PD charger on the bench before closing the case so you know which cable charges it.

---

### H. Optional: Battery Percentage Voltage Divider (Recommended!)
*The FireBeetle 2 ESP32-S3 V1.2 has **no** built-in battery voltage divider. Adding these 3 tiny parts draws only ~2 µA and gives accurate battery % + safe `<5%` auto-shutdown.*

- Solder **`1 MΩ` resistor #1** from FireBeetle back pad **`Li-ion +`** to a midpoint node.
- Solder **`1 MΩ` resistor #2** from that midpoint node to **`GND`**.
- Solder a **`100 nF` ceramic capacitor** from the midpoint node to **`GND`** (stabilizes ADC readings across high impedance).
- Run one thin wire from the midpoint node to FireBeetle **`A3/IO8`**.
- *(Tip: You can build this neatly right on the same snipped perfboard piece as your `3V3`/`GND` bus strip and cover it with Kapton tape or heat-shrink.)*

---

## 4. Recommended Soldering & Assembly Order

Follow this sequence so you never paint yourself into a corner with cramped wires:

1. **Snip a mini power bus from your `70 × 50 mm` perfboard:**
   Your RadioShack-style perfboard has **two continuous copper rails running right down the center**! Score and snap a tiny strip (~18 × 12 mm) across those two center rails. Label one rail **`3V3`** and the other **`GND`** — instant solder-ready distribution bar (plus room on the adjacent pads for the `1 MΩ / 1 MΩ / 100 nF` battery divider). Wrap the underside in Kapton/electrical tape when done.
2. **Pre-wire the Front-Bezel sub-assembly** (leave ~12–14 cm flexible silicone wire pigtails so the front and rear halves can hinge open like a book during bench testing!):
   - Snap the 5× `6×6×5 mm` tactile switches into `cabri_tact_carrier.stl`, test leg pairs with multimeter continuity, daisy-chain common `GND`, and solder 5 signal wires (`S1–S4`, `HOME`).
   - Solder 5 wires flat to the **front side** of `ICS-43434` + short jumper from `SEL` → `GND`. Double-check the back face is completely flat!
   - Solder 5 wires directly into `EC11` pads (`VCC, GND, A, B, C`) — no pin headers.
   - Prepare the 4-wire cable for `DFR0991` (`VCC, GND, SDA, SCL` — plug or solder into `HW-171` `J5`).
3. **Pre-wire the Rear-Shell sub-assembly:**
   - Solder twisted speaker pair (`DFR0954` `SPK+`/`SPK-` → 40 mm speaker `+`/`-`).
   - Solder `DFR0954` control + power wires (`VCC` → FireBeetle `VCC`, `GND`, `DIN`, `BCLK`, `LRC`, `SD`).
   - Solder short 4-wire harness from Panel-Mount USB-C (`V, D-, D+, G` → `VUSB, USB_D-, USB_D+, GND`), twisting `D-`/`D+`.
   - Solder the 9-wire Waveshare HAT SPI harness to the FireBeetle.
   - Connect `HW-171` `J3` (`VCC, GND, SDA, SCL`) + `INT (IO7/D5)` to the FireBeetle & power bus.
4. **Join Front Harness to Rear Shell:**
   - Land `S1–S4` & `HOME` onto `HW-171` `P0–P4` + `GND` bus.
   - Plug/solder `DFR0991` onto `HW-171` `J5`.
   - Land `ICS-43434` (`3V, GND, DOUT, BCLK, LRCL`) and `EC11` (`VCC, GND, A, B, C`) onto the FireBeetle & power bus.
5. **Snap on the 2.4 GHz u.FL Wi-Fi antenna:**
   - Align the tiny brass u.FL plug squarely over the FireBeetle socket and press **straight down** gently until it clicks (never twist or pry at an angle).

---

## 5. Pre-Power-On Multimeter Smoke Test

Before connecting USB or the battery, spend 60 seconds checking with your multimeter:

- [ ] **No short on `3V3`:** Continuity/ohms between `3V3` and `GND` (should NOT beep; typically >1 kΩ after cap charge).
- [ ] **No short on `VCC` / `VUSB`:** Continuity/ohms between `VCC`–`GND` and `VUSB`–`GND` (no dead short).
- [ ] **No 5 V on mic:** Continuity from `ICS-43434` `3V` to FireBeetle `3V3` = **beep**, to `VCC` = **open**.
- [ ] **HAT switches:** `B (0.47R)` and `0 (4-line SPI)`.
- [ ] **`PCF8574` jumpers:** All 3 yellow jumpers on `-` (`0x20`).
- [ ] **LiPo polarity:** Red = `Li-ion +`, Black = `-` confirmed visually against FireBeetle back silkscreen.
- [ ] **First power-on (USB only, battery UNPLUGGED):** Plug USB-C into your PC → measure `~3.3 V` on the `3V3` bus strip, verify ESP32-S3 enumerates as a USB COM port, and check nothing gets warm.
- [ ] **Bench-test firmware BEFORE sealing the clamshell:** Flash the bring-up sketch to verify E-Ink display, I2C scan (`0x20` + `0x2A`), all 5 softkeys, `EC11` rotation/click, RGB PTT color, and mic-to-speaker loopback. Once green, plug in the LiPo and close the 6× M3 clamshell screws!
