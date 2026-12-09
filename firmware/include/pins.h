#pragma once

#include <Arduino.h>

// =============================================================================
// Cabri G2 E-Ink Flight Coach Tablet — Master GPIO & Bus Pinout
// Board: DFRobot FireBeetle 2 ESP32-S3-U V1.2 (16 MB Flash / 8 MB OPI PSRAM)
// Reference: enclosure/WIRING.md & docs/superpowers/specs/2026-11-29-cabri-g2-eink-tablet-design.md
//
// Invariant: Zero boot-strapping (0, 3, 45, 46, 47), OPI PSRAM (33-37),
//            or native USB-CDC (19, 20) conflicts.
// =============================================================================

namespace CabriPins {

// --- I2C Bus (HW-171 PCF8574 @ 0x20 + DFR0991 RGB PTT @ 0x2A) ---
constexpr int I2C_SDA = 1;       // FireBeetle silkscreen: IO1/SDA
constexpr int I2C_SCL = 2;       // FireBeetle silkscreen: IO2/SCL
constexpr int PCF_INT = 7;       // FireBeetle silkscreen: IO7/D5 (RTC ext1 wake, active-LOW)

constexpr uint8_t I2C_ADDR_PCF8574 = 0x20; // All 3 yellow jumpers on '-'
constexpr uint8_t I2C_ADDR_DFR0991 = 0x2A; // Default DFR0991 address

// --- PCF8574 Bit Assignments (Active-LOW tactile switches to GND) ---
// Physical bezel wiring: P0 is closest to EC11 knob, P3 is closest to PTT button.
// In Portrait (controls on bottom, EC11 on left):  P0=S1, P1=S2, P2=S3, P3=S4 (left-to-right).
// In Landscape (controls on right, PTT on top):    P3=S1, P2=S2, P1=S3, P0=S4 (top-to-bottom).
// TabletApp flips softkeys automatically whenever a Landscape frame is displayed!
constexpr uint8_t PCF_BIT_S1   = 0; // P0: EC11-side (Portrait S1 / Landscape S4)
constexpr uint8_t PCF_BIT_S2   = 1; // P1: 2nd from EC11 (Portrait S2 / Landscape S3)
constexpr uint8_t PCF_BIT_S3   = 2; // P2: 3rd from EC11 (Portrait S3 / Landscape S2)
constexpr uint8_t PCF_BIT_S4   = 3; // P3: PTT-side (Portrait S4 / Landscape S1)
constexpr uint8_t PCF_BIT_HOME = 4; // P4: HOME / BACK / Rotate

// --- Fermion EC11 Rotary Encoder ---
constexpr int EC11_A  = 4;       // FireBeetle silkscreen: A0/IO4
constexpr int EC11_B  = 5;       // FireBeetle silkscreen: A1/IO5
constexpr int EC11_SW = 6;       // FireBeetle silkscreen: A2/IO6 (RTC ext1 wake, active-LOW)

// --- Battery Voltage Monitor (1 MOhm / 1 MOhm divider + 100 nF cap) ---
constexpr int VBAT_ADC = 8;      // FireBeetle silkscreen: A3/IO8 (ADC1_CH7)
constexpr float VBAT_DIVIDER_RATIO = 2.0f;

// --- Waveshare 7.5" V2 E-Paper Driver HAT Rev2.3 (SPI, B=0.47R, 0=4-line) ---
// NOTE: MISO is intentionally unassigned (-1) so SPI never touches IO16 (I2S Mic DOUT).
constexpr int EPD_CS   = 10;     // FireBeetle silkscreen: A4/IO10
constexpr int EPD_DC   = 11;     // FireBeetle silkscreen: A5/IO11
constexpr int EPD_RST  = 12;     // FireBeetle silkscreen: D12/IO12
constexpr int EPD_BUSY = 13;     // FireBeetle silkscreen: D11/IO13
constexpr int EPD_PWR  = 14;     // FireBeetle silkscreen: D10/IO14 (HIGH=on, LOW=cut HAT power)
constexpr int EPD_MOSI = 15;     // FireBeetle silkscreen: IO15/MOSI (HAT DIN)
constexpr int EPD_SCK  = 17;     // FireBeetle silkscreen: IO17/SCK  (HAT CLK)

// --- Adafruit ICS-43434 Digital I2S MEMS Mic (I2S0 Standard RX, 3.3V ONLY, SEL=GND) ---
constexpr int MIC_DOUT = 16;     // FireBeetle silkscreen: IO16/MISO
constexpr int MIC_BCLK = 18;     // FireBeetle silkscreen: IO18/D6
constexpr int MIC_WS   = 38;     // FireBeetle silkscreen: IO38/D3 (LRCL)

// --- DFRobot DFR0954 (MAX98357A) I2S Class-D Amp (I2S1 Standard TX, powered from VCC) ---
constexpr int AMP_DIN  = 9;      // FireBeetle silkscreen: IO9/D7
constexpr int AMP_SD   = 21;     // FireBeetle silkscreen: D13/IO21 (HIGH=on, LOW=<1uA shutdown)
constexpr int AMP_BCLK = 43;     // FireBeetle silkscreen: IO43/TXD
constexpr int AMP_LRC  = 44;     // FireBeetle silkscreen: IO44/RXD

// --- Audio & Deep-Sleep Masks ---
constexpr uint32_t AUDIO_SAMPLE_RATE_HZ = 16000;
constexpr uint64_t WAKE_EXT1_PIN_MASK   = (1ULL << EC11_SW) | (1ULL << PCF_INT);

} // namespace CabriPins
