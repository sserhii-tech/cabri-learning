#include "input_manager.h"

#include <Wire.h>
#include <driver/gpio.h>
#include <esp_sleep.h>

#include "pins.h"

using namespace CabriPins;

namespace {
volatile uint8_t s_ec11PrevAB = 0;
volatile int32_t s_ec11Accum = 0;

void IRAM_ATTR ec11IsrHandler() {
  static constexpr int8_t QEM_TABLE[16] = {
     0, -1,  1,  0,
     1,  0,  0, -1,
    -1,  0,  0,  1,
     0,  1, -1,  0
  };
  uint8_t ab = (static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_A))) << 1) |
               static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_B)));
  s_ec11Accum += QEM_TABLE[(s_ec11PrevAB << 2) | ab];
  s_ec11PrevAB = ab;
}
} // namespace

bool InputManager::begin() {
  pinMode(EC11_A, INPUT_PULLUP);
  pinMode(EC11_B, INPUT_PULLUP);
  pinMode(EC11_SW, INPUT_PULLUP);
  pinMode(PCF_INT, INPUT_PULLUP);

  s_ec11PrevAB = (static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_A))) << 1) |
                 static_cast<uint8_t>(gpio_get_level(static_cast<gpio_num_t>(EC11_B)));
  s_ec11Accum = 0;
  attachInterrupt(digitalPinToInterrupt(EC11_A), ec11IsrHandler, CHANGE);
  attachInterrupt(digitalPinToInterrupt(EC11_B), ec11IsrHandler, CHANGE);

  Wire.begin(I2C_SDA, I2C_SCL, 100000);
  Wire.setTimeOut(50);

  // Check PCF8574 @ 0x20
  Wire.beginTransmission(I2C_ADDR_PCF8574);
  if (Wire.endTransmission() == 0) {
    pcfOk_ = true;
    pcfWrite(0xFF);
    pcfRead(lastPcf_);
  }

  // Check DFR0991 @ 0x2A (fallback scan 0x23..0x2A if DIP changed)
  uint8_t pttAddr = 0;
  Wire.beginTransmission(I2C_ADDR_DFR0991);
  if (Wire.endTransmission() == 0) {
    pttAddr = I2C_ADDR_DFR0991;
  } else {
    for (uint8_t a = 0x23; a <= 0x2A; ++a) {
      if (a == I2C_ADDR_PCF8574) continue;
      Wire.beginTransmission(a);
      if (Wire.endTransmission() == 0) {
        pttAddr = a;
        break;
      }
    }
  }
  if (pttAddr != 0) {
    pttButton_ = new DFRobot_RGBButton(&Wire, pttAddr);
    if (pttButton_->begin()) {
      pttOk_ = true;
      setPttLed(PttLedState::READY_DIM_GREEN);
    }
  }
  return pcfOk_ || pttOk_;
}

bool InputManager::pcfWrite(uint8_t mask) {
  Wire.beginTransmission(I2C_ADDR_PCF8574);
  Wire.write(mask);
  return (Wire.endTransmission() == 0);
}

bool InputManager::pcfRead(uint8_t& out) {
  if (Wire.requestFrom(I2C_ADDR_PCF8574, static_cast<uint8_t>(1)) == 1) {
    out = Wire.read();
    return true;
  }
  return false;
}

void InputManager::pushEvent(InputEventType type, int value) {
  size_t next = (qTail_ + 1) % QUEUE_CAP;
  if (next == qHead_) return; // drop oldest overflow safely
  queue_[qTail_] = {type, value};
  qTail_ = next;
}

bool InputManager::popEvent(InputEvent& out) {
  if (qHead_ == qTail_) return false;
  out = queue_[qHead_];
  qHead_ = (qHead_ + 1) % QUEUE_CAP;
  return true;
}

void InputManager::setPttRgb(uint8_t r, uint8_t g, uint8_t b) {
  if (pttOk_ && pttButton_ != nullptr) {
    pttButton_->setRGBColor(r, g, b);
  }
}

void InputManager::setPttLed(PttLedState state) {
  ledState_ = state;
  blinkPhase_ = true;
  lastBlinkMs_ = millis();
  switch (state) {
    case PttLedState::OFF:                  setPttRgb(0, 0, 0); break;
    case PttLedState::READY_DIM_GREEN:      setPttRgb(0, 18, 0); break;
    case PttLedState::RECORDING_RED:        setPttRgb(140, 0, 0); break;
    case PttLedState::THINKING_CYAN:        setPttRgb(0, 85, 95); break;
    case PttLedState::COACH_OK_GREEN:       setPttRgb(0, 65, 0); break;
    case PttLedState::COACH_ADVISORY_CYAN:  setPttRgb(0, 75, 95); break;
    case PttLedState::COACH_CAUTION_YELLOW: setPttRgb(110, 75, 0); break;
    case PttLedState::COACH_WARNING_RED:    setPttRgb(160, 0, 0); break;
  }
}

bool InputManager::isS1AndHomeHeld() const {
  if (!pcfOk_) return false;
  uint8_t s = 0xFF;
  if (Wire.requestFrom(I2C_ADDR_PCF8574, static_cast<uint8_t>(1)) == 1) {
    s = Wire.read();
  }
  bool s1 = (s & (1U << PCF_BIT_S1)) == 0;
  bool hm = (s & (1U << PCF_BIT_HOME)) == 0;
  return s1 && hm;
}

float InputManager::readBatteryVolts() const {
  analogReadResolution(12);
  (void)analogReadMilliVolts(VBAT_ADC);
  analogSetPinAttenuation(VBAT_ADC, ADC_11db);
  uint32_t sumMv = 0;
  constexpr int SAMPLES = 12;
  for (int i = 0; i < SAMPLES; ++i) {
    sumMv += analogReadMilliVolts(VBAT_ADC);
    delay(1);
  }
  float adcMv = static_cast<float>(sumMv) / SAMPLES;
  return (adcMv * VBAT_DIVIDER_RATIO) / 1000.0f;
}

int InputManager::readBatteryPercent() const {
  float v = readBatteryVolts();
  if (v < 1.2f) return 100; // USB-only with battery unplugged
  float pct = (v - 3.30f) / (4.20f - 3.30f) * 100.0f;
  return constrain(static_cast<int>(pct + 0.5f), 0, 100);
}

void InputManager::prepareForDeepSleep() {
  setPttLed(PttLedState::OFF);
  if (pcfOk_) {
    // Clear any latched PCF8574 interrupt before arming ext1 wake
    uint8_t dummy = 0xFF;
    pcfWrite(0xFF);
    pcfRead(dummy);
  }
  esp_sleep_enable_ext1_wakeup(WAKE_EXT1_PIN_MASK, ESP_EXT1_WAKEUP_ANY_LOW);
}

void InputManager::poll() {
  uint32_t now = millis();

  // 1. EC11 rotary encoder (4 quadrature edges = 1 physical detent)
  noInterrupts();
  int32_t q = s_ec11Accum;
  int32_t steps = 0;
  if (q >= 4 || q <= -4) {
    steps = q / 4;
    s_ec11Accum = q % 4;
  }
  interrupts();
  if (steps > 0) {
    pushEvent(InputEventType::ENC_CW, steps);
  } else if (steps < 0) {
    pushEvent(InputEventType::ENC_CCW, -steps);
  }

  // 2. EC11 push switch
  bool swNow = digitalRead(EC11_SW);
  if (swNow != lastEc11Sw_ && (now - lastEc11SwMs_) > 35) {
    lastEc11SwMs_ = now;
    lastEc11Sw_ = swNow;
    if (!swNow) {
      pushEvent(InputEventType::ENC_PRESS);
    }
  }

  // 3. PCF8574 tactile switches (S1..S4 + HOME short/long/double)
  static uint32_t lastPcfPollMs = 0;
  if (pcfOk_ && (now - lastPcfPollMs >= 18)) {
    lastPcfPollMs = now;
    uint8_t state = 0xFF;
    if (pcfRead(state)) {
      uint8_t pressed = lastPcf_ & (~state);
      lastPcf_ = state;

      if (pressed & (1U << PCF_BIT_S1)) pushEvent(InputEventType::SOFTKEY_1);
      if (pressed & (1U << PCF_BIT_S2)) pushEvent(InputEventType::SOFTKEY_2);
      if (pressed & (1U << PCF_BIT_S3)) pushEvent(InputEventType::SOFTKEY_3);
      if (pressed & (1U << PCF_BIT_S4)) pushEvent(InputEventType::SOFTKEY_4);

      bool homeNow = (state & (1U << PCF_BIT_HOME)) == 0;
      if (homeNow && !homeDown_) {
        homeDown_ = true;
        homeDownMs_ = now;
        homeLongFired_ = false;
      } else if (homeNow && homeDown_ && !homeLongFired_ && (now - homeDownMs_ >= 800)) {
        homeLongFired_ = true;
        homePendingSingle_ = false;
        pushEvent(InputEventType::HOME_LONG);
      } else if (!homeNow && homeDown_) {
        homeDown_ = false;
        if (!homeLongFired_) {
          if (homePendingSingle_ && (now - homeFirstReleaseMs_ <= 360)) {
            homePendingSingle_ = false;
            pushEvent(InputEventType::HOME_DOUBLE);
          } else {
            homePendingSingle_ = true;
            homeFirstReleaseMs_ = now;
          }
        }
      }
    }
  }

  // Flush pending single HOME click once double-click window expires
  if (homePendingSingle_ && !homeDown_ && (now - homeFirstReleaseMs_ > 360)) {
    homePendingSingle_ = false;
    pushEvent(InputEventType::HOME_SHORT);
  }

  // 4. DFR0991 RGB PTT button poll (25 ms) + warning blink
  if (pttOk_ && pttButton_ != nullptr && (now - lastPttPollMs_ >= 25)) {
    lastPttPollMs_ = now;
    bool down = pttButton_->getButtonStatus();
    if (down && !pttHeld_) {
      pttHeld_ = true;
      pushEvent(InputEventType::PTT_DOWN);
    } else if (!down && pttHeld_) {
      pttHeld_ = false;
      pushEvent(InputEventType::PTT_UP);
    }

    if (ledState_ == PttLedState::COACH_WARNING_RED && (now - lastBlinkMs_ >= 260)) {
      lastBlinkMs_ = now;
      blinkPhase_ = !blinkPhase_;
      setPttRgb(blinkPhase_ ? 160 : 0, 0, 0);
    } else if (ledState_ == PttLedState::THINKING_CYAN && (now - lastBlinkMs_ >= 400)) {
      lastBlinkMs_ = now;
      blinkPhase_ = !blinkPhase_;
      setPttRgb(0, blinkPhase_ ? 90 : 25, blinkPhase_ ? 105 : 30);
    }
  }
}
