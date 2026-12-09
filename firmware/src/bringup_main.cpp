// =============================================================================
// Cabri G2 E-Ink Flight Coach Tablet — Bench Hardware Bring-Up & Self-Test
// =============================================================================
// Flash this BEFORE closing the 3D-printed clamshell to verify every module:
//   1. ESP32-S3 Flash (16 MB) & OPI PSRAM (8 MB) allocation test
//   2. 2.4 GHz u.FL Wi-Fi antenna scan (strongest SSID + RSSI)
//   3. Battery ADC voltage divider on A3/IO8 (1 MOhm / 1 MOhm + 100 nF)
//   4. I2C bus scan (PCF8574 @ 0x20 + DFR0991 RGB PTT @ 0x2A)
//   5. Waveshare 7.5" V2 E-Ink display (full + fast partial refresh + PWR gate)
//   6. 5x tactile switches (S1-S4, HOME) + PCF8574 INT wake line (IO7)
//   7. Fermion EC11 rotary encoder quadrature + push switch (IO4/IO5/IO6)
//   8. DFR0954 (MAX98357A) I2S1 speaker chimes & volume control
//   9. Adafruit ICS-43434 I2S0 mic -> PSRAM -> speaker live loopback
//  10. Deep-sleep power cut & ext1 wake test (IO6 | IO7)
//
// Serial Monitor (115200 baud) supports incremental testing as you solder:
//   h = help | i = I2C scan | w = Wi-Fi scan | b = battery | t = speaker tone
//   m = 3s mic->speaker loopback | e = full E-Ink refresh | p = partial refresh
//   s = deep-sleep wake test
// =============================================================================

#include <Arduino.h>
#include <SPI.h>
#include <Wire.h>
#include <WiFi.h>
#include <esp_sleep.h>
#include <driver/gpio.h>
#include <driver/i2s_std.h>

#include <GxEPD2_BW.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSansBold9pt7b.h>
#include <Fonts/FreeMonoBold9pt7b.h>
#include <DFRobot_RGBButton.h>

#include "pins.h"

using namespace CabriPins;

// =============================================================================
// Display & Peripheral Globals
// =============================================================================
// Waveshare 7.5" V2 (800x480, UC8179 / GDEY075T7).
// Page buffer height = 120 px (~12 KB RAM) -> 4 fast pages per full frame.
using EpdPanel = GxEPD2_750_GDEY075T7;
GxEPD2_BW<EpdPanel, 120> display(EpdPanel(EPD_CS, EPD_DC, EPD_RST, EPD_BUSY));

static DFRobot_RGBButton* pttButton = nullptr;
static uint8_t discoveredPttAddr = 0;
static bool pcfPresent = false;
static bool pttPresent = false;
static bool epdReady = false;
static bool i2sMicReady = false;
static bool i2sAmpReady = false;

static i2s_chan_handle_t rxChan = nullptr;
static i2s_chan_handle_t txChan = nullptr;
static bool ampPinsSwapped = false;

// 5-second 16 kHz mono recording buffer in 8 MB OPI PSRAM
constexpr size_t MAX_REC_SECONDS = 5;
constexpr size_t MAX_REC_SAMPLES = AUDIO_SAMPLE_RATE_HZ * MAX_REC_SECONDS;
static int16_t* recBuffer = nullptr;

// Self-test status snapshot displayed on both Serial & E-Ink
struct DiagState {
  uint32_t flashMb = 0;
  uint32_t psramMb = 0;
  bool psramOk = false;
  int wifiCount = 0;
  String bestSsid = "(none)";
  int32_t bestRssi = -127;
  float vbatVolts = 0.0f;
  int vbatPct = -1;
  bool pcfOk = false;
  bool pcfIntSeenLow = false;
  bool pttOk = false;
  uint8_t pttAddr = 0;
  int32_t ec11Pos = 0;
  int volumePct = 60;
  int16_t lastMicPeak = 0;
  uint32_t partialCount = 0;
  String lastEvent = "Boot complete";
  String wakeReason = "Power-on / Reset";
};
static DiagState diag;

// Button & Encoder runtime state
static uint8_t lastPcfState = 0xFF;
static bool lastEc11Sw = true;
static uint32_t lastEc11SwMs = 0;
static volatile uint8_t ec11PrevAB = 0;
static volatile int32_t ec11QuarterAccum = 0;
static uint8_t ledColorIdx = 0;
static bool pttWasPressed = false;

static void IRAM_ATTR ec11Isr() {
  static constexpr int8_t QEM_TABLE[16] = {
     0, -1,  1,  0,
     1,  0,  0, -1,
    -1,  0,  0,  1,
     0,  1, -1,  0
  };
  uint8_t ab = (static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_A))) << 1) |
               static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_B)));
  ec11QuarterAccum += QEM_TABLE[(ec11PrevAB << 2) | ab];
  ec11PrevAB = ab;
}

// =============================================================================
// Helper: Wakeup Cause Decoder
// =============================================================================
static String describeWakeupCause() {
  esp_sleep_wakeup_cause_t cause = esp_sleep_get_wakeup_cause();
  if (cause == ESP_SLEEP_WAKEUP_EXT1) {
    uint64_t status = esp_sleep_get_ext1_wakeup_status();
    if (status & (1ULL << EC11_SW)) {
      return "Deep-Sleep Wake: EC11 Knob (IO6)";
    }
    if (status & (1ULL << PCF_INT)) {
      return "Deep-Sleep Wake: Softkey/HOME (IO7)";
    }
    return "Deep-Sleep Wake: EXT1";
  }
  if (cause == ESP_SLEEP_WAKEUP_TIMER) {
    return "Deep-Sleep Wake: Timer";
  }
  return "Power-on / Reset";
}

// =============================================================================
// Helper: Battery Voltage (A3/IO8 with 1M/1M divider + 100nF cap)
// =============================================================================
static void readBatteryVoltage() {
  analogReadResolution(12);
  (void)analogReadMilliVolts(VBAT_ADC); // Ensures ADC1 channel is attached before setting attenuation
  analogSetPinAttenuation(VBAT_ADC, ADC_11db);
  uint32_t sumMv = 0;
  constexpr int SAMPLES = 16;
  for (int i = 0; i < SAMPLES; ++i) {
    sumMv += analogReadMilliVolts(VBAT_ADC);
    delay(2);
  }
  float adcMv = static_cast<float>(sumMv) / SAMPLES;
  float vbat = (adcMv * VBAT_DIVIDER_RATIO) / 1000.0f;
  diag.vbatVolts = vbat;

  if (vbat < 1.0f) {
    diag.vbatPct = -1; // Divider not wired yet or battery unplugged
    Serial.printf("[BATT] ADC=%.0f mV -> VBAT=%.2f V (no divider / USB-only)\n", adcMv, vbat);
  } else {
    float pct = (vbat - 3.30f) / (4.20f - 3.30f) * 100.0f;
    diag.vbatPct = constrain(static_cast<int>(pct + 0.5f), 0, 100);
    Serial.printf("[BATT] ADC=%.0f mV -> VBAT=%.2f V (%d%%)\n", adcMv, vbat, diag.vbatPct);
  }
}

// =============================================================================
// Helper: DFR0991 RGB LED Control
// =============================================================================
static void setPttColor(uint8_t r, uint8_t g, uint8_t b) {
  if (pttPresent && pttButton != nullptr) {
    pttButton->setRGBColor(r, g, b);
  }
}

// =============================================================================
// Helper: PCF8574 Raw Read/Write (Zero extra dependencies)
// =============================================================================
static bool pcfWrite(uint8_t mask) {
  Wire.beginTransmission(I2C_ADDR_PCF8574);
  Wire.write(mask);
  return (Wire.endTransmission() == 0);
}

static bool pcfRead(uint8_t& out) {
  if (Wire.requestFrom(I2C_ADDR_PCF8574, static_cast<uint8_t>(1)) == 1) {
    out = Wire.read();
    return true;
  }
  return false;
}

// =============================================================================
// Helper: I2C Bus Scan (PCF8574 @ 0x20 + DFR0991 @ 0x2A or 0x23..0x2A)
// =============================================================================
static void scanI2C() {
  Serial.println("\n[I2C] Scanning bus (SDA=IO1, SCL=IO2)...");
  pcfPresent = false;
  pttPresent = false;
  discoveredPttAddr = 0;
  int found = 0;

  for (uint8_t addr = 0x08; addr <= 0x77; ++addr) {
    Wire.beginTransmission(addr);
    if (Wire.endTransmission() == 0) {
      ++found;
      Serial.printf("  -> Found I2C device at 0x%02X", addr);
      if (addr == I2C_ADDR_PCF8574) {
        Serial.print("  [HW-171 PCF8574 OK]");
        pcfPresent = true;
      } else if (addr == I2C_ADDR_DFR0991 || (addr >= 0x23 && addr <= 0x2A)) {
        Serial.print("  [DFR0991 RGB PTT]");
        discoveredPttAddr = addr;
      }
      Serial.println();
    }
  }

  if (found == 0) {
    Serial.println("  -> No I2C devices found! Check 3V3, GND, SDA(IO1), SCL(IO2).");
  }

  diag.pcfOk = pcfPresent;
  if (pcfPresent) {
    // Enable weak pull-ups on all 8 pins (quasi-bidirectional input mode)
    pcfWrite(0xFF);
    pcfRead(lastPcfState);
    Serial.printf("[PCF8574] Initial pin state = 0x%02X (INT/IO7=%d)\n",
                  lastPcfState, digitalRead(PCF_INT));
  }

  if (discoveredPttAddr != 0) {
    if (pttButton != nullptr) {
      delete pttButton;
      pttButton = nullptr;
    }
    pttButton = new DFRobot_RGBButton(&Wire, discoveredPttAddr);
    if (pttButton->begin()) {
      pttPresent = true;
      diag.pttOk = true;
      diag.pttAddr = discoveredPttAddr;
      Serial.printf("[DFR0991] Initialized at 0x%02X -> LED flash test (R->G->C->DimGreen)\n",
                    discoveredPttAddr);
      setPttColor(80, 0, 0);   delay(140);
      setPttColor(0, 80, 0);   delay(140);
      setPttColor(0, 80, 80);  delay(140);
      setPttColor(0, 20, 0);   // Dim green = ready
    } else {
      Serial.println("[DFR0991] begin() failed despite I2C ACK!");
      diag.pttOk = false;
    }
  } else {
    diag.pttOk = false;
    diag.pttAddr = 0;
  }
}

// =============================================================================
// Helper: 2.4 GHz Wi-Fi Antenna Verification Scan
// =============================================================================
static void scanWiFiAntenna() {
  Serial.println("\n[WIFI] Scanning 2.4 GHz band to verify u.FL antenna...");
  WiFi.mode(WIFI_STA);
  WiFi.disconnect(true, false);
  delay(80);
  int n = WiFi.scanNetworks(false, false, false, 180);
  diag.wifiCount = (n > 0) ? n : 0;
  diag.bestSsid = "(none)";
  diag.bestRssi = -127;

  if (n <= 0) {
    Serial.println("[WIFI] 0 networks found — check that u.FL antenna is snapped on!");
  } else {
    for (int i = 0; i < n; ++i) {
      int32_t rssi = WiFi.RSSI(i);
      if (rssi > diag.bestRssi) {
        diag.bestRssi = rssi;
        diag.bestSsid = WiFi.SSID(i);
      }
    }
    Serial.printf("[WIFI] Found %d networks. Strongest: \"%s\" (%d dBm)\n",
                  n, diag.bestSsid.c_str(), diag.bestRssi);
    if (diag.bestRssi < -82) {
      Serial.println("[WIFI] Warning: Weak signal (< -82 dBm) — double-check u.FL snap click!");
    }
  }
  WiFi.scanDelete();
  WiFi.mode(WIFI_OFF); // Keep RF quiet until needed
}

// =============================================================================
// Audio Subsystem: I2S0 RX (ICS-43434) & I2S1 TX (DFR0954 MAX98357A)
// =============================================================================
static bool initAmpTxChannel(bool swapBclkLrc) {
  if (txChan != nullptr) {
    i2s_channel_disable(txChan);
    i2s_del_channel(txChan);
    txChan = nullptr;
    i2sAmpReady = false;
  }

  int bclkPin = swapBclkLrc ? AMP_LRC : AMP_BCLK;
  int lrcPin  = swapBclkLrc ? AMP_BCLK : AMP_LRC;

  i2s_chan_config_t txCfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
  txCfg.auto_clear = true;
  if (i2s_new_channel(&txCfg, &txChan, nullptr) == ESP_OK) {
    i2s_std_config_t txStd = {
      .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE_HZ),
      .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
      .gpio_cfg = {
        .mclk = I2S_GPIO_UNUSED,
        .bclk = static_cast<gpio_num_t>(bclkPin),
        .ws   = static_cast<gpio_num_t>(lrcPin),
        .dout = static_cast<gpio_num_t>(AMP_DIN),
        .din  = I2S_GPIO_UNUSED,
        .invert_flags = { false, false, false },
      },
    };
    if (i2s_channel_init_std_mode(txChan, &txStd) == ESP_OK &&
        i2s_channel_enable(txChan) == ESP_OK) {
      i2sAmpReady = true;
      ampPinsSwapped = swapBclkLrc;
      Serial.printf("[AUDIO] I2S1 TX (DFR0954) OK [DIN=IO%d, BCLK=IO%d, LRC=IO%d%s]\n",
                    AMP_DIN, bclkPin, lrcPin, swapBclkLrc ? " (SWAPPED)" : "");
      return true;
    }
  }
  Serial.println("[AUDIO] ERROR: Failed to initialize I2S1 TX!");
  return false;
}

static void initAudioSubsystems() {
  pinMode(AMP_SD, OUTPUT);
  digitalWrite(AMP_SD, LOW); // Keep amp muted (<1 uA) until playing

  // --- I2S1 TX: DFR0954 (MAX98357A) 16-bit Stereo (mono duplicated L+R) ---
  initAmpTxChannel(false);

  // --- I2S0 RX: Adafruit ICS-43434 (24-bit in 32-bit Philips, Left slot, SEL=GND) ---
  i2s_chan_config_t rxCfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
  if (i2s_new_channel(&rxCfg, nullptr, &rxChan) == ESP_OK) {
    i2s_std_config_t rxStd = {
      .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE_HZ),
      .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
      .gpio_cfg = {
        .mclk = I2S_GPIO_UNUSED,
        .bclk = static_cast<gpio_num_t>(MIC_BCLK),
        .ws   = static_cast<gpio_num_t>(MIC_WS),
        .dout = I2S_GPIO_UNUSED,
        .din  = static_cast<gpio_num_t>(MIC_DOUT),
        .invert_flags = { false, false, false },
      },
    };
    rxStd.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;
    if (i2s_channel_init_std_mode(rxChan, &rxStd) == ESP_OK &&
        i2s_channel_enable(rxChan) == ESP_OK) {
      i2sMicReady = true;
      Serial.println("[AUDIO] I2S0 RX (Adafruit ICS-43434) initialized OK.");
    }
  }
  if (!i2sMicReady) {
    Serial.println("[AUDIO] ERROR: Failed to initialize I2S0 RX!");
  }
}

static void writeSilenceMs(uint32_t ms) {
  if (!i2sAmpReady || txChan == nullptr) return;
  int16_t zeros[256 * 2] = {0};
  size_t total = (AUDIO_SAMPLE_RATE_HZ * ms) / 1000;
  size_t sent = 0;
  while (sent < total) {
    size_t n = min(static_cast<size_t>(256), total - sent);
    size_t written = 0;
    i2s_channel_write(txChan, zeros, n * 4, &written, pdMS_TO_TICKS(200));
    sent += n;
  }
}

static void playTone(float freqHz, uint32_t durationMs, float gainScale = 0.25f) {
  if (!i2sAmpReady || txChan == nullptr) return;

  digitalWrite(AMP_SD, HIGH);
  writeSilenceMs(35); // Let MAX98357A wake and lock PLL cleanly before tone starts

  const size_t totalSamples = (AUDIO_SAMPLE_RATE_HZ * durationMs) / 1000;
  const float vol = (diag.volumePct / 100.0f) * gainScale;
  int16_t chunk[256 * 2]; // 256 stereo frames
  size_t produced = 0;

  while (produced < totalSamples) {
    size_t n = min(static_cast<size_t>(256), totalSamples - produced);
    for (size_t i = 0; i < n; ++i) {
      size_t idx = produced + i;
      // Smooth 8 ms fade-in / fade-out envelope to prevent clicks
      float env = 1.0f;
      if (idx < 128) env = static_cast<float>(idx) / 128.0f;
      else if (totalSamples - idx < 128) env = static_cast<float>(totalSamples - idx) / 128.0f;

      float s = sinf(2.0f * PI * freqHz * static_cast<float>(idx) / AUDIO_SAMPLE_RATE_HZ);
      int16_t sample = static_cast<int16_t>(s * 28000.0f * vol * env);
      chunk[2 * i]     = sample; // L
      chunk[2 * i + 1] = sample; // R
    }
    size_t written = 0;
    i2s_channel_write(txChan, chunk, n * 4, &written, pdMS_TO_TICKS(200));
    produced += n;
  }

  // Drain DMA ring buffer with silence BEFORE pulling AMP_SD LOW
  writeSilenceMs(110);
  digitalWrite(AMP_SD, LOW);
}

static void playStartupChime() {
  Serial.println("[AUDIO] Playing 3-note startup chime on DFR0954 speaker...");
  playTone(523.25f, 160, 0.22f); // C5
  playTone(659.25f, 160, 0.22f); // E5
  playTone(783.99f, 240, 0.24f); // G5
}

static void playSweepTest() {
  Serial.printf("[AUDIO] Playing clean 440/660/880 Hz tones (vol=%d%%, swapped=%s)...\n",
                diag.volumePct, ampPinsSwapped ? "YES" : "NO");
  playTone(440.0f, 300, 0.25f);
  playTone(660.0f, 300, 0.25f);
  playTone(880.0f, 400, 0.25f);
}

static void playRecordedBuffer(size_t sampleCount) {
  if (!i2sAmpReady || txChan == nullptr || recBuffer == nullptr || sampleCount == 0) return;

  Serial.printf("[AUDIO] Playing back %.2f s of recorded mic audio...\n",
                static_cast<float>(sampleCount) / AUDIO_SAMPLE_RATE_HZ);
  setPttColor(0, 90, 90); // Cyan = playback
  digitalWrite(AMP_SD, HIGH);
  delay(10);

  const float vol = diag.volumePct / 100.0f;
  int16_t stereoChunk[256 * 2];
  size_t idx = 0;
  while (idx < sampleCount) {
    size_t n = min(static_cast<size_t>(256), sampleCount - idx);
    for (size_t i = 0; i < n; ++i) {
      int32_t scaled = static_cast<int32_t>(recBuffer[idx + i] * vol);
      int16_t s = static_cast<int16_t>(constrain(scaled, -32767, 32767));
      stereoChunk[2 * i]     = s;
      stereoChunk[2 * i + 1] = s;
    }
    size_t written = 0;
    i2s_channel_write(txChan, stereoChunk, n * 4, &written, pdMS_TO_TICKS(200));
    idx += n;
  }

  memset(stereoChunk, 0, sizeof(stereoChunk));
  size_t written = 0;
  i2s_channel_write(txChan, stereoChunk, 128 * 4, &written, pdMS_TO_TICKS(100));
  digitalWrite(AMP_SD, LOW);
  setPttColor(0, 20, 0); // Back to dim green ready
}

// Records from ICS-43434 either while PTT is held (holdMode=true)
// or for fixedSeconds (holdMode=false, triggered via Serial 'm').
static void runMicLoopbackTest(bool holdMode, float fixedSeconds = 3.0f) {
  if (!i2sMicReady || rxChan == nullptr || recBuffer == nullptr) {
    Serial.println("[MIC] ERROR: I2S mic or PSRAM buffer unavailable!");
    return;
  }

  const size_t targetSamples = holdMode
    ? MAX_REC_SAMPLES
    : min(MAX_REC_SAMPLES, static_cast<size_t>(AUDIO_SAMPLE_RATE_HZ * fixedSeconds));

  setPttColor(120, 0, 0); // Bright Red = recording
  playTone(1050.0f, 55, 0.25f); // Short PTT-on pip

  Serial.println(holdMode
    ? "[MIC] Recording while PTT is held (speak into front bezel pinhole)..."
    : "[MIC] Recording 3.0 seconds from ICS-43434 (speak now!)...");

  int32_t rawBuf[256];
  size_t recorded = 0;
  int16_t peakAbs = 0;
  uint64_t sumSq = 0;
  float dcPrevX = 0.0f;
  float dcPrevY = 0.0f;
  bool nonZeroRaw = false;

  // Discard first ~60 ms while ICS-43434 wake-up settles
  for (int discard = 0; discard < 4; ++discard) {
    size_t bytesRead = 0;
    i2s_channel_read(rxChan, rawBuf, sizeof(rawBuf), &bytesRead, pdMS_TO_TICKS(100));
  }

  while (recorded < targetSamples) {
    if (holdMode && pttPresent && pttButton != nullptr && !pttButton->getButtonStatus()) {
      break;
    }
    size_t bytesRead = 0;
    esp_err_t err = i2s_channel_read(rxChan, rawBuf, sizeof(rawBuf), &bytesRead, pdMS_TO_TICKS(100));
    if (err != ESP_OK || bytesRead == 0) continue;

    size_t frames = bytesRead / sizeof(int32_t);
    for (size_t i = 0; i < frames && recorded < targetSamples; ++i) {
      if (rawBuf[i] != 0) nonZeroRaw = true;
      // ICS-43434 delivers 24-bit signed audio MSB-aligned in 32-bit slot
      float x = static_cast<float>(rawBuf[i] >> 14); // ~4x digital gain into 16-bit range
      // 1-pole DC blocker removes MEMS DC offset cleanly
      float y = x - dcPrevX + 0.995f * dcPrevY;
      dcPrevX = x;
      dcPrevY = y;

      int16_t sample = static_cast<int16_t>(constrain(static_cast<int32_t>(y), -32767, 32767));
      recBuffer[recorded++] = sample;

      int16_t a = abs(sample);
      if (a > peakAbs) peakAbs = a;
      sumSq += static_cast<uint64_t>(sample) * static_cast<uint64_t>(sample);
    }
  }

  playTone(780.0f, 55, 0.25f); // Short PTT-off pip

  float durSec = static_cast<float>(recorded) / AUDIO_SAMPLE_RATE_HZ;
  float rms = (recorded > 0) ? sqrtf(static_cast<float>(sumSq) / recorded) : 0.0f;
  diag.lastMicPeak = peakAbs;

  Serial.printf("[MIC] Captured %.2f s (%u samples) | Peak=%d / 32767 | RMS=%.1f\n",
                durSec, static_cast<unsigned>(recorded), peakAbs, rms);
  if (!nonZeroRaw) {
    Serial.println("[MIC] WARNING: All raw samples were ZERO! Check 3V3, GND, SEL->GND, DOUT(IO16), BCLK(IO18), LRCL(IO38).");
  } else if (peakAbs < 80) {
    Serial.println("[MIC] NOTE: Very low audio level — verify acoustic pinhole isn't blocked and SEL is tied to GND.");
  } else {
    Serial.println("[MIC] ICS-43434 capture looks HEALTHY!");
  }

  diag.lastEvent = "Mic peak " + String(peakAbs) + " (" + String(durSec, 1) + "s)";
  if (nonZeroRaw) {
    playRecordedBuffer(recorded);
  } else {
    Serial.println("[MIC] (Skipping silent playback — wire ICS-43434 to test voice loopback.)");
    // Cycle RGB color on release so DFR0991 button press still gives clear visual feedback!
    static constexpr uint8_t PTT_COLORS[4][3] = {
      {0, 80, 0}, {0, 80, 80}, {70, 0, 90}, {0, 20, 0}
    };
    ledColorIdx = (ledColorIdx + 1) % 4;
    setPttColor(PTT_COLORS[ledColorIdx][0], PTT_COLORS[ledColorIdx][1], PTT_COLORS[ledColorIdx][2]);
  }
}

// =============================================================================
// Waveshare 7.5" V2 E-Ink Dashboard Renderer
// =============================================================================
static void initDisplay(bool forceInit = true) {
  (void)forceInit;
  Serial.println("\n[EPD] Powering Waveshare HAT Rev2.3 (IO14=HIGH) & initializing 7.5\" V2...");
  pinMode(EPD_PWR, OUTPUT);
  digitalWrite(EPD_PWR, HIGH);
  delay(80); // Generous settle for HAT Rev2.3 RT9193-33 LDO & TXS0108E on battery power

  // Explicit SPI pins: pass -1 for MISO so IO16 remains exclusively for ICS-43434 DOUT!
  SPI.begin(EPD_SCK, -1, EPD_MOSI, EPD_CS);
  // 2 ms reset pulse is REQUIRED by Waveshare HAT clever reset circuit (10 ms cuts HAT power!)
  display.init(115200, true, 2, false);
  display.setRotation(0); // Native landscape 800x480 (control bezel on RIGHT edge)
  epdReady = true;
  Serial.println("[EPD] Display init call finished.");
}

static void drawStatusLine(int x, int y, const char* label, const String& value, bool ok) {
  display.setFont(&FreeMonoBold9pt7b);
  display.setCursor(x, y);
  display.print(ok ? "[OK] " : "[!!] ");
  display.print(label);
  display.print(": ");
  display.print(value);
}

static void renderBringupScreen() {
  if (!epdReady) return;
  Serial.println("[EPD] Rendering full 800x480 Cabri G2 Bench Self-Test screen...");

  display.setFullWindow();
  display.firstPage();
  do {
    display.fillScreen(GxEPD_WHITE);
    display.setTextColor(GxEPD_BLACK);

    // Outer calibration border (verify full 800x480 active glass alignment inside bezel!)
    display.drawRect(2, 2, 796, 476, GxEPD_BLACK);

    // Top Header Bar
    display.fillRect(2, 2, 686, 48, GxEPD_BLACK);
    display.setTextColor(GxEPD_WHITE);
    display.setFont(&FreeSansBold12pt7b);
    display.setCursor(18, 34);
    display.print("CABRI G2 E-INK  //  BENCH SELF-TEST");
    display.setTextColor(GxEPD_BLACK);

    // Right-Edge Hardware Softkey Alignment Column (matches S1-S4 physical buttons!)
    const char* skLabels[4] = { "S1 TONE", "S2 SCAN", "S3 PART", "S4 SLEP" };
    for (int i = 0; i < 4; ++i) {
      int by = 14 + i * 116;
      display.drawRoundRect(696, by, 96, 102, 8, GxEPD_BLACK);
      display.drawRoundRect(697, by + 1, 94, 100, 7, GxEPD_BLACK);
      display.setFont(&FreeSansBold9pt7b);
      display.setCursor(706, by + 57);
      display.print(skLabels[i]);
    }

    // Wakeup Banner
    display.setFont(&FreeSansBold9pt7b);
    display.setCursor(20, 78);
    display.print("Boot: ");
    display.print(diag.wakeReason);
    display.drawFastHLine(16, 90, 662, GxEPD_BLACK);

    // Hardware Checklist
    int y = 122;
    const int dy = 34;

    drawStatusLine(20, y, "MCU / MEM",
                   String(diag.flashMb) + "MB Flash / " + String(diag.psramMb) + "MB OPI PSRAM",
                   diag.psramOk);
    y += dy;

    String wifiStr = (diag.wifiCount > 0)
      ? String(diag.wifiCount) + " APs (" + diag.bestSsid.substring(0, 14) + " " + String(diag.bestRssi) + " dBm)"
      : "0 APs — check u.FL antenna!";
    drawStatusLine(20, y, "WIFI u.FL", wifiStr, diag.wifiCount > 0 && diag.bestRssi > -85);
    y += dy;

    String battStr = (diag.vbatPct >= 0)
      ? String(diag.vbatVolts, 2) + " V (" + String(diag.vbatPct) + "%)"
      : String(diag.vbatVolts, 2) + " V (USB-only / no divider)";
    drawStatusLine(20, y, "VBAT IO8 ", battStr, diag.vbatPct >= 0);
    y += dy;

    String pcfStr = diag.pcfOk
      ? String("0x20 Found") + (diag.pcfIntSeenLow ? " + INT(IO7) OK" : " (press S1-S4/HOME)")
      : "NOT FOUND at 0x20!";
    drawStatusLine(20, y, "PCF8574  ", pcfStr, diag.pcfOk);
    y += dy;

    String pttStr = diag.pttOk
      ? String("0x") + String(diag.pttAddr, HEX) + " RGB PTT Found (hold to test Mic!)"
      : "NOT FOUND (expected 0x2A)";
    drawStatusLine(20, y, "DFR0991  ", pttStr, diag.pttOk);
    y += dy;

    String audioStr = String(i2sAmpReady ? "Amp OK" : "Amp ERR")
      + " | " + String(i2sMicReady ? "Mic OK" : "Mic ERR")
      + " | Peak=" + String(diag.lastMicPeak);
    drawStatusLine(20, y, "I2S AUDIO", audioStr, i2sAmpReady && i2sMicReady);
    y += dy;

    String ecStr = "Pos=" + String(diag.ec11Pos) + " | Vol=" + String(diag.volumePct) + "% (turn/click knob)";
    drawStatusLine(20, y, "EC11 KNOB", ecStr, true);

    // Partial-refresh test box at bottom-left
    display.drawRect(18, 368, 660, 44, GxEPD_BLACK);
    display.setFont(&FreeMonoBold9pt7b);
    display.setCursor(30, 396);
    display.print("Event: ");
    display.print(diag.lastEvent);
    display.print("  |  Partial #");
    display.print(diag.partialCount);

    // Footer Help
    display.setFont(&FreeSansBold9pt7b);
    display.setCursor(20, 448);
    display.print("Hold PTT = 5s Mic->Speaker Loopback   |   HOME = Cycle RGB   |   Click EC11 = Redraw");
  } while (display.nextPage());
}

static void renderPartialEventBanner() {
  if (!epdReady) return;
  ++diag.partialCount;
  // Coordinates aligned to multiples of 8 px for crisp UC8179 partial window
  display.setPartialWindow(16, 368, 664, 48);
  display.firstPage();
  do {
    display.fillRect(16, 368, 664, 48, GxEPD_WHITE);
    display.drawRect(18, 368, 660, 44, GxEPD_BLACK);
    display.setTextColor(GxEPD_BLACK);
    display.setFont(&FreeMonoBold9pt7b);
    display.setCursor(30, 396);
    display.print("Event: ");
    display.print(diag.lastEvent.substring(0, 34));
    display.print(" | P#");
    display.print(diag.partialCount);
  } while (display.nextPage());
}

// =============================================================================
// Deep-Sleep Wake Verification Test (S4 or Serial 's')
// =============================================================================
static void enterDeepSleepTest() {
  Serial.println("\n[SLEEP] Preparing low-power deep sleep...");
  Serial.println("[SLEEP] Turning off DFR0991 LED, AMP_SD=LOW, EPD_PWR=LOW.");
  Serial.println("[SLEEP] Press S1-S4, HOME, or EC11 knob to wake immediately!");
  diag.lastEvent = "SLEEPING — Press any key/EC11 to wake";
  renderPartialEventBanner();

  setPttColor(0, 0, 0);
  digitalWrite(AMP_SD, LOW);
  if (epdReady) {
    display.hibernate();
  }
  digitalWrite(EPD_PWR, LOW);

  // Arm RTC ext1 wake on EC11_SW (IO6) or PCF_INT (IO7), active-LOW
  esp_sleep_enable_ext1_wakeup(WAKE_EXT1_PIN_MASK, ESP_EXT1_WAKEUP_ANY_LOW);
  Serial.flush();
  delay(150);
  esp_deep_sleep_start();
}

// =============================================================================
// Input Polling: EC11 Rotary Encoder, PCF8574 Keys, DFR0991 PTT, Serial Menu
// =============================================================================
static void pollEc11() {
  noInterrupts();
  int32_t q = ec11QuarterAccum;
  int32_t steps = 0;
  // Fermion EC11 emits 4 quadrature edges per physical detent -> exact 1 step per click!
  if (q >= 4 || q <= -4) {
    steps = q / 4;
    ec11QuarterAccum = q % 4;
  }
  interrupts();

  if (steps > 0) {
    diag.ec11Pos += steps;
    diag.volumePct = min(100, diag.volumePct + static_cast<int>(steps * 5));
    Serial.printf("[EC11] CW  -> pos=%ld | vol=%d%% (A=%d B=%d C=%d)\n",
                  static_cast<long>(diag.ec11Pos), diag.volumePct,
                  digitalRead(EC11_A), digitalRead(EC11_B), digitalRead(EC11_SW));
    playTone(1250.0f, 45, 0.28f);
  } else if (steps < 0) {
    diag.ec11Pos += steps;
    diag.volumePct = max(10, diag.volumePct + static_cast<int>(steps * 5));
    Serial.printf("[EC11] CCW -> pos=%ld | vol=%d%% (A=%d B=%d C=%d)\n",
                  static_cast<long>(diag.ec11Pos), diag.volumePct,
                  digitalRead(EC11_A), digitalRead(EC11_B), digitalRead(EC11_SW));
    playTone(920.0f, 45, 0.28f);
  }

  bool swNow = digitalRead(EC11_SW);
  if (swNow != lastEc11Sw && (millis() - lastEc11SwMs) > 35) {
    lastEc11SwMs = millis();
    lastEc11Sw = swNow;
    if (!swNow) {
      Serial.println("[EC11] CLICK (IO6=LOW)!");
      diag.lastEvent = "EC11 Click (vol " + String(diag.volumePct) + "%)";
      playTone(880.0f, 80, 0.32f);
      readBatteryVoltage();
      if (epdReady) {
        renderBringupScreen();
      }
    } else {
      Serial.println("[EC11] RELEASE (IO6=HIGH)");
    }
  }
}

static void pollPcfKeys() {
  if (!pcfPresent) return;

  bool intLow = (digitalRead(PCF_INT) == LOW);
  uint8_t state = 0xFF;
  if (!pcfRead(state)) return;

  uint8_t newlyPressed = lastPcfState & (~state);
  lastPcfState = state;

  if (newlyPressed == 0) return;

  if (intLow) {
    diag.pcfIntSeenLow = true;
  }

  auto checkBit = [&](uint8_t bit, const char* name) -> bool {
    if (newlyPressed & (1U << bit)) {
      Serial.printf("[KEY] %s (P%u) PRESSED | PCF_INT(IO7)=%s\n",
                    name, bit, intLow ? "LOW (Wake OK!)" : "HIGH (check INT wire!)");
      playTone(1100.0f, 25, 0.22f);
      return true;
    }
    return false;
  };

  // Bring-up dashboard renders in Landscape (top-to-bottom on right bezel: P3=S1 .. P0=S4)
  if (checkBit(PCF_BIT_S4, "S1")) {
    diag.lastEvent = "S1 pressed -> Speaker sweep";
    playSweepTest();
    renderPartialEventBanner();
  } else if (checkBit(PCF_BIT_S3, "S2")) {
    diag.lastEvent = "S2 pressed -> Re-scan";
    scanI2C();
    scanWiFiAntenna();
    readBatteryVoltage();
    renderBringupScreen();
  } else if (checkBit(PCF_BIT_S2, "S3")) {
    diag.lastEvent = "S3 Partial Refresh OK";
    renderPartialEventBanner();
  } else if (checkBit(PCF_BIT_S1, "S4")) {
    enterDeepSleepTest();
  } else if (checkBit(PCF_BIT_HOME, "HOME")) {
    static constexpr uint8_t COLORS[6][3] = {
      {100, 0, 0}, {0, 100, 0}, {0, 0, 100}, {0, 90, 90}, {90, 70, 0}, {0, 20, 0}
    };
    ledColorIdx = (ledColorIdx + 1) % 6;
    setPttColor(COLORS[ledColorIdx][0], COLORS[ledColorIdx][1], COLORS[ledColorIdx][2]);
    diag.lastEvent = "HOME pressed -> RGB color #" + String(ledColorIdx);
    renderPartialEventBanner();
  }
}

static void pollPttButton() {
  if (!pttPresent || pttButton == nullptr) return;
  static uint32_t lastPollMs = 0;
  if (millis() - lastPollMs < 25) return;
  lastPollMs = millis();

  bool pressed = pttButton->getButtonStatus();
  if (pressed && !pttWasPressed) {
    pttWasPressed = true;
    Serial.println("[PTT] DFR0991 PRESSED -> Starting live Mic->Speaker loopback!");
    runMicLoopbackTest(true);
    renderPartialEventBanner();
  } else if (!pressed) {
    pttWasPressed = false;
  }
}

static void printSerialHelp() {
  Serial.println("\n=== CABRI G2 BENCH SELF-TEST COMMANDS ===");
  Serial.println("  h : Print this help menu");
  Serial.println("  i : Scan I2C bus (PCF8574 @ 0x20 & DFR0991 @ 0x2A)");
  Serial.println("  w : Scan 2.4 GHz Wi-Fi (verify u.FL antenna)");
  Serial.println("  b : Read Battery ADC voltage (A3/IO8)");
  Serial.println("  t : Play speaker sweep on DFR0954 + 40 mm speaker");
  Serial.println("  x : Swap BCLK/LRC (IO43<->IO44) live & replay speaker sweep");
  Serial.println("  m : Record 3 s from ICS-43434 mic & play back on speaker");
  Serial.println("  e : Full 800x480 E-Ink dashboard refresh");
  Serial.println("  p : Fast partial E-Ink refresh test");
  Serial.println("  g : Print raw GPIO states (EC11 A/B/C & PCF_INT)");
  Serial.println("  s : Enter Deep Sleep wake test (wake via S1-S4, HOME, or EC11)");
  Serial.println("=========================================\n");
}

static void pollSerialCommands() {
  while (Serial.available()) {
    char c = static_cast<char>(tolower(Serial.read()));
    if (c == '\r' || c == '\n' || c == ' ') continue;
    switch (c) {
      case 'h': printSerialHelp(); break;
      case 'i': scanI2C(); break;
      case 'w': scanWiFiAntenna(); break;
      case 'b': readBatteryVoltage(); break;
      case 't': playSweepTest(); break;
      case 'x':
        initAmpTxChannel(!ampPinsSwapped);
        playSweepTest();
        break;
      case 'm': runMicLoopbackTest(false, 3.0f); break;
      case 'e':
        if (!epdReady) initDisplay(true);
        renderBringupScreen();
        break;
      case 'p':
        diag.lastEvent = "Serial partial refresh";
        renderPartialEventBanner();
        break;
      case 'g':
        Serial.printf("[GPIO] EC11 A(IO4)=%d | B(IO5)=%d | C(IO6)=%d | PCF_INT(IO7)=%d | accum=%ld\n",
                      digitalRead(EC11_A), digitalRead(EC11_B), digitalRead(EC11_SW),
                      digitalRead(PCF_INT), static_cast<long>(ec11QuarterAccum));
        break;
      case 's': enterDeepSleepTest(); break;
      default:
        Serial.printf("[CMD] Unknown '%c' (send 'h' for help)\n", c);
        break;
    }
  }
}

// =============================================================================
// Arduino Entry Points
// =============================================================================
void setup() {
  Serial.begin(115200);
  // CRITICAL for ESP32-S3 USB-CDC: never block loop()/GxEPD2 waiting for a PC terminal to drain TX!
  Serial.setTxTimeoutMs(0);
  delay(250);

  Serial.println("\n\n=======================================================");
  Serial.println("  CABRI G2 E-INK FLIGHT COACH — HARDWARE BRING-UP v1.0");
  Serial.println("=======================================================");

  diag.wakeReason = describeWakeupCause();
  Serial.printf("[BOOT] %s\n", diag.wakeReason.c_str());

  // 1. Flash & 8 MB OPI PSRAM Check
  diag.flashMb = ESP.getFlashChipSize() / (1024 * 1024);
  diag.psramMb = ESP.getPsramSize() / (1024 * 1024);
  recBuffer = static_cast<int16_t*>(ps_malloc(MAX_REC_SAMPLES * sizeof(int16_t)));
  diag.psramOk = (psramFound() && diag.psramMb >= 4 && recBuffer != nullptr);
  Serial.printf("[MEM]  Flash=%u MB | PSRAM=%u MB | Buffer=%s\n",
                diag.flashMb, diag.psramMb, diag.psramOk ? "OK (160 KB in PSRAM)" : "FAILED!");

  // 2. Configure Encoder & PCF INT Pins (interrupt-driven EC11 quadrature!)
  pinMode(EC11_A, INPUT_PULLUP);
  pinMode(EC11_B, INPUT_PULLUP);
  pinMode(EC11_SW, INPUT_PULLUP);
  pinMode(PCF_INT, INPUT_PULLUP);
  ec11PrevAB = (static_cast<uint8_t>(digitalRead(EC11_A)) << 1) |
               static_cast<uint8_t>(digitalRead(EC11_B));
  attachInterrupt(digitalPinToInterrupt(EC11_A), ec11Isr, CHANGE);
  attachInterrupt(digitalPinToInterrupt(EC11_B), ec11Isr, CHANGE);
  Serial.printf("[EC11] Initial GPIO: A(IO4)=%d, B(IO5)=%d, C(IO6)=%d\n",
                digitalRead(EC11_A), digitalRead(EC11_B), digitalRead(EC11_SW));

  // 3. Battery ADC Read
  readBatteryVoltage();

  // 4. I2C Bus Scan (PCF8574 + DFR0991)
  Wire.begin(I2C_SDA, I2C_SCL, 100000);
  scanI2C();

  // 5. Wi-Fi 2.4 GHz u.FL Antenna Scan
  scanWiFiAntenna();

  // 6. Waveshare 7.5" V2 E-Ink init FIRST (so SPI releases IO16 before I2S0 mic binds it!)
  initDisplay();

  // 7. Audio I2S0 Mic (IO16) + I2S1 Amp + Startup Chime
  initAudioSubsystems();
  playStartupChime();

  // 8. Render E-Ink Bench Self-Test Dashboard
  renderBringupScreen();

  printSerialHelp();
}

void loop() {
  pollEc11();
  pollPcfKeys();
  pollPttButton();
  pollSerialCommands();
  delay(2);
}
