#pragma once

#include <Arduino.h>
#include <DFRobot_RGBButton.h>

enum class InputEventType {
  NONE,
  SOFTKEY_1,
  SOFTKEY_2,
  SOFTKEY_3,
  SOFTKEY_4,
  HOME_SHORT,
  HOME_LONG,
  HOME_DOUBLE,
  ENC_CW,
  ENC_CCW,
  ENC_PRESS,
  PTT_DOWN,
  PTT_UP,
  SECRET_BIRTHDAY,
};

struct InputEvent {
  InputEventType type = InputEventType::NONE;
  int value = 0; // For ENC_CW / ENC_CCW step delta
};

enum class PttLedState {
  OFF,
  READY_DIM_GREEN,
  RECORDING_RED,
  THINKING_CYAN,
  COACH_OK_GREEN,
  COACH_ADVISORY_CYAN,
  COACH_CAUTION_YELLOW,
  COACH_WARNING_RED,
};

class InputManager {
 public:
  bool begin();
  void poll();
  bool popEvent(InputEvent& out);

  void setPttLed(PttLedState state);
  void setPttRgb(uint8_t r, uint8_t g, uint8_t b);
  bool isPttHeld() const { return pttHeld_; }
  bool isS1AndHomeHeld() const;

  // Battery reading via A3/IO8 (470k/470k divider + 100nF cap)
  float readBatteryVolts() const;
  int readBatteryPercent() const;

  void prepareForDeepSleep();

 private:
  void pushEvent(InputEventType type, int value = 0);
  bool pcfRead(uint8_t& out);
  bool pcfWrite(uint8_t mask);

  static constexpr size_t QUEUE_CAP = 24;
  InputEvent queue_[QUEUE_CAP];
  size_t qHead_ = 0;
  size_t qTail_ = 0;

  DFRobot_RGBButton* pttButton_ = nullptr;
  bool pcfOk_ = false;
  bool pttOk_ = false;
  uint8_t lastPcf_ = 0xFF;

  // HOME short / long (>=800ms) / double-click (<=360ms) state machine
  bool homeDown_ = false;
  uint32_t homeDownMs_ = 0;
  bool homeLongFired_ = false;
  bool homePendingSingle_ = false;
  uint32_t homeFirstReleaseMs_ = 0;

  // Secret Birthday Combo (hold S2 + S3 together >= 600 ms)
  bool secretDown_ = false;
  uint32_t secretDownMs_ = 0;
  bool secretFired_ = false;

  // EC11 push button debounce
  bool lastEc11Sw_ = true;
  uint32_t lastEc11SwMs_ = 0;

  // PTT poll & LED blink state
  bool pttHeld_ = false;
  uint32_t lastPttPollMs_ = 0;
  PttLedState ledState_ = PttLedState::OFF;
  uint32_t lastBlinkMs_ = 0;
  bool blinkPhase_ = false;
};
