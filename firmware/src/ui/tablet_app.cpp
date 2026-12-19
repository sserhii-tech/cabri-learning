#include "ui/tablet_app.h"
#include "birthday_frame.h"

#include <ArduinoJson.h>
#include <Fonts/FreeSans12pt7b.h>
#include <Fonts/FreeSans9pt7b.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSansBold18pt7b.h>
#include <Fonts/FreeSansBold24pt7b.h>
#include <Fonts/FreeSansBold9pt7b.h>
#include <WiFi.h>
#include <esp_sleep.h>

namespace {

const char* kChecklistIds[8] = {
    "preflight",   "engine_start", "runup_clutch", "hover_taxi",
    "takeoff",     "landing",      "shutdown",     "emergency",
};

const char* kMissionIds[9] = {
    "hover_box",           "precision_setdowns",   "takeoff_vy_climb",
    "ehle_circuit_3tng",   "steep_approach",       "gusty_wind_hover",
    "crosswind_landings",  "crosswind_hover_turns","ppl_checkride_sortie",
};

const char* kRtDrillIds[11] = {
    "rt_basics",            "radio_check_startup", "hover_taxi_departure",
    "downwind_report",      "final_landing_readback", "leaving_circuit_info",
    "inbound_join_atis",    "go_around_final",     "say_again_traffic",
    "pan_pan_urgency",      "mayday_engine_failure",
};

const char* kRtFreqIds[5] = {"atis", "del", "twr", "info", "guard"};
const int kRtDefaultFreqIdx[11] = {1, 1, 2, 2, 2, 3, 2, 2, 2, 2, 2};

String truncateText(const String& s, size_t maxLen) {
  if (s.length() <= maxLen) return s;
  if (maxLen <= 3) return s.substring(0, maxLen);
  return s.substring(0, maxLen - 3) + "...";
}

// Draw a right-column softkey bar (for landscape 800x480 native screens)
void drawLandscapeSoftkeys(DisplayDriver::DisplayType& d, const char* k1, const char* k2,
                           const char* k3, const char* k4) {
  const int rx = 682;
  const int rw = 112;
  const int rh = 104;
  const int gap = 12;
  const char* labels[4] = {k1, k2, k3, k4};
  const char* tags[4] = {"S1", "S2", "S3", "S4"};

  d.drawFastVLine(rx - 6, 8, 464, GxEPD_BLACK);
  for (int i = 0; i < 4; ++i) {
    int y = 14 + i * (rh + gap);
    d.drawRoundRect(rx, y, rw, rh, 6, GxEPD_BLACK);
    d.fillRect(rx + 1, y + 1, rw - 2, 24, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(rx + 8, y + 18);
    d.print(tags[i]);

    d.setTextColor(GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    // Word wrap on space into up to 2 lines
    String lbl = labels[i];
    int sp = lbl.indexOf(' ');
    if (sp > 0 && lbl.length() > 9) {
      d.setCursor(rx + 8, y + 54);
      d.print(lbl.substring(0, sp));
      d.setCursor(rx + 8, y + 78);
      d.print(truncateText(lbl.substring(sp + 1), 10));
    } else {
      d.setCursor(rx + 8, y + 66);
      d.print(truncateText(lbl, 10));
    }
  }
}

void drawFilledArrowUp(DisplayDriver::DisplayType& d, int cx, int cy, int size) {
  d.fillTriangle(cx, cy - size, cx - size, cy + size / 2, cx + size, cy + size / 2, GxEPD_BLACK);
  d.fillRect(cx - size / 3, cy + size / 2, (size * 2) / 3, size / 2, GxEPD_BLACK);
}

void drawFilledArrowDown(DisplayDriver::DisplayType& d, int cx, int cy, int size) {
  d.fillTriangle(cx, cy + size, cx - size, cy - size / 2, cx + size, cy - size / 2, GxEPD_BLACK);
  d.fillRect(cx - size / 3, cy - size, (size * 2) / 3, size / 2, GxEPD_BLACK);
}

void drawFilledArrowLeft(DisplayDriver::DisplayType& d, int cx, int cy, int size) {
  d.fillTriangle(cx - size, cy, cx + size / 2, cy - size, cx + size / 2, cy + size, GxEPD_BLACK);
  d.fillRect(cx + size / 2, cy - size / 3, size / 2, (size * 2) / 3, GxEPD_BLACK);
}

void drawFilledArrowRight(DisplayDriver::DisplayType& d, int cx, int cy, int size) {
  d.fillTriangle(cx + size, cy, cx - size / 2, cy - size, cx - size / 2, cy + size, GxEPD_BLACK);
  d.fillRect(cx - size, cy - size / 3, size / 2, (size * 2) / 3, GxEPD_BLACK);
}

}  // namespace

void TabletApp::begin() {
  DebugLog::init();
  DebugLog::logf("=== CABRI G2 FLIGHT COACH TABLET ===");

  store_.load(cfg_);
  DebugLog::logf("[CFG] Bridge=%s LanBridge=%s Profile=%s MSFS=%s Vol=%d%% WiFiNets=%u",
                 cfg_.bridgeUrl.c_str(),
                 cfg_.bridgeLanUrl.isEmpty() ? "(none)" : cfg_.bridgeLanUrl.c_str(),
                 cfg_.profileId.c_str(), cfg_.msfsUrl.c_str(),
                 cfg_.volumePct, static_cast<unsigned>(cfg_.wifiNets.size()));

  // CRITICAL HARDWARE ORDER:
  // 1. DisplayDriver MUST init BEFORE AudioEngine so IO16 is subsequently owned by I2S0 RX!
  display_.begin();
  input_.begin();
  audio_.begin(cfg_.volumePct, cfg_.soundEnabled);
  bridge_.begin();

  lastActivityMs_ = millis();

  // Critical low battery protection at boot
  float battV = input_.readBatteryVolts();
  int battPct = input_.readBatteryPercent();
  Serial.printf("[PWR] Battery=%.2fV (%d%%)\n", battV, battPct);
  if (battV > 1.5f && battV < 3.30f) {
    display_.drawStatusCard("BATTERY CRITICAL",
                            "Please plug in USB-C charger.",
                            "Voltage: " + String(battV, 2) + "V (safe shutdown)",
                            "Cabri G2 Flight Coach");
    delay(2500);
    enterDeepSleep("critical_battery");
    return;
  }

  // Boot recovery combo: hold S1 + HOME -> launch Wi-Fi QR & OTA Setup Portal immediately!
  if (input_.isS1AndHomeHeld()) {
    Serial.println("[BOOT] S1+HOME held -> Setup Portal");
    audio_.playChime(ChimeKind::SELECT);
    enterSetupPortal();
    return;
  }

  // First boot with no Wi-Fi networks saved -> Setup Portal
  if (cfg_.wifiNets.empty() || cfg_.deviceToken.isEmpty()) {
    Serial.println("[BOOT] First-time setup (missing Wi-Fi or token) -> Setup Portal");
    audio_.playChime(ChimeKind::STARTUP);
    enterSetupPortal();
    return;
  }

  // Secret Birthday Present Wake Mode: if armed before gift-wrapping, wake straight into
  // Yasha's Birthday Card + Happy Birthday melody + rainbow LED (100% offline-safe!),
  // then clear the one-shot flag so subsequent daily boots go straight to Home!
  if (cfg_.giftModeArmed) {
    DebugLog::logf("[GIFT] Armed Birthday Gift Mode wake! Celebrating for Yasha...");
    cfg_.giftModeArmed = false;
    store_.save(cfg_);
    showBirthdaySurprise(true);
    // Connect Wi-Fi quietly in background-ready state only after she dismisses the card,
    // or connect right now so Home loads immediately when she presses a key:
    online_ = wifi_.connectSaved(cfg_, store_, 4500);
    if (online_) {
      bridge_.probeFastEndpoint(cfg_);
      startDebugServer();
      bridge_.flushOfflineQueue(cfg_);
    }
    return;
  }

  // Connect to saved 2.4 GHz Wi-Fi
  display_.drawStatusCard("CABRI G2 FLIGHT COACH",
                          "Connecting to Wi-Fi...",
                          "Profile: " + cfg_.profileId + "  |  Batt: " + String(battPct) + "%",
                          "Hold S1+HOME on boot for Setup / OTA");
  online_ = wifi_.connectSaved(cfg_, store_, 5000);
  if (online_) {
    DebugLog::logf("[NET] Connected: %s (%s, RSSI %d dBm)",
                   wifi_.connectedSsid().c_str(), wifi_.localIp().c_str(), WiFi.RSSI());
    bridge_.probeFastEndpoint(cfg_);
    startDebugServer();
    int flushed = bridge_.flushOfflineQueue(cfg_);
    if (flushed > 0) {
      DebugLog::logf("[SYNC] Flushed %d queued offline actions", flushed);
    }
    input_.setPttLed(PttLedState::READY_DIM_GREEN);
  } else {
    DebugLog::logf("[NET] Offline Flight-Bag mode");
    input_.setPttLed(PttLedState::OFF);
  }

  audio_.playChime(ChimeKind::STARTUP);

  if (battPct < 15 && battV > 1.5f) {
    display_.drawToast("LOW BATTERY (" + String(battPct) + "%) - Charge Soon");
    delay(900);
  }

  navigateTo(AppScreen::HOME, true);
}

void TabletApp::loop() {
  input_.poll();

  if (screen_ == AppScreen::PORTAL) {
    wifi_.handlePortalClient();
    if (wifi_.consumeConfigSavedFlag()) {
      audio_.setVolume(cfg_.volumePct, cfg_.soundEnabled);
      audio_.playChime(ChimeKind::COMPLETE);
      exitSetupPortal();
      return;
    }
  } else {
    debugServer_.handleClient();
    if (pendingArmGiftSleep_) {
      pendingArmGiftSleep_ = false;
      delay(150);
      armBirthdayGiftAndSleep();
      return;
    }
  }

  liveRadio_.loop();

  InputEvent ev;
  while (input_.popEvent(ev)) {
    lastActivityMs_ = millis();
    handleEvent(ev);
  }

  // Pre-warm Live Radio WebSocket silently after user pauses 1.5s on an RT Drill stage
  if (online_ && screen_ == AppScreen::RT_DRILL && !liveRadio_.isReady() &&
      (millis() - lastActivityMs_) >= 1500 &&
      (lastLiveWarmAttemptMs_ == 0 || (millis() - lastLiveWarmAttemptMs_) >= 15000)) {
    lastLiveWarmAttemptMs_ = millis();
    String drillId = String(kRtDrillIds[constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)]);
    String freqId = String(kRtFreqIds[constrain(rtFreqIdx_, 0, NUM_RT_FREQS - 1)]);
    liveRadio_.ensureConnected(cfg_, "rt_drill", drillId, 5500, freqId,
                               bridge_.activeBaseUrl(cfg_));
  }

  // Periodic Live Coach polling when active
  if (screen_ == AppScreen::LIVE_COACH_ACTIVE) {
    uint32_t now = millis();
    if (now - lastCoachPollMs_ >= LIVE_COACH_POLL_MS) {
      lastCoachPollMs_ = now;
      pollLiveCoachActive(false);
    }
  }

  // Auto-sleep after 3 minutes of inactivity (disabled during Portal and active Live Coach flight)
  if (screen_ != AppScreen::PORTAL && screen_ != AppScreen::LIVE_COACH_ACTIVE) {
    if (millis() - lastActivityMs_ >= IDLE_SLEEP_TIMEOUT_MS) {
      enterDeepSleep("inactivity_timeout");
      return;
    }
  }

  // Periodic Wi-Fi failover & multi-AP roaming check every 15s (skipped during Portal, PTT, or active Live Radio)
  static uint32_t lastWifiCheckMs = 0;
  if (screen_ != AppScreen::PORTAL && !cfg_.wifiNets.empty() && !input_.isPttHeld() &&
      !liveRadio_.isReady() && (millis() - lastWifiCheckMs) >= 15000) {
    lastWifiCheckMs = millis();
    bool wasOnline = online_;
    if (wifi_.checkAndRoam(cfg_, store_)) {
      online_ = wifi_.isConnected();
      if (online_) {
        DebugLog::logf("[NET] Switched AP -> %s (%s, RSSI %d dBm)",
                       wifi_.connectedSsid().c_str(), wifi_.localIp().c_str(), WiFi.RSSI());
        bridge_.probeFastEndpoint(cfg_);
        input_.setPttLed(PttLedState::READY_DIM_GREEN);
        if (!wasOnline) {
          startDebugServer();
          bridge_.flushOfflineQueue(cfg_);
          renderCurrentScreen(false);
        }
      }
    } else {
      online_ = wifi_.isConnected();
      if (wasOnline && !online_) {
        DebugLog::logf("[NET] Offline (no saved AP reachable)");
        bridge_.resetConnection();
        input_.setPttLed(PttLedState::OFF);
      }
    }
  }

  // Periodic battery watchdog every 30s
  static uint32_t lastBattCheckMs = 0;
  if (millis() - lastBattCheckMs > 30000) {
    lastBattCheckMs = millis();
    float v = input_.readBatteryVolts();
    if (v > 1.5f && v < 3.30f) {
      display_.drawToast("BATTERY CRITICAL - Sleeping...");
      delay(1200);
      enterDeepSleep("critical_battery");
      return;
    }
  }

  delay(8);
}

void TabletApp::handleEvent(const InputEvent& rawEv) {
  // Auto-align physical S1..S4 buttons to the active display orientation!
  // Physical P0..P3 run EC11-side -> PTT-side (left->right in Portrait, bottom->top in Landscape).
  InputEvent ev = rawEv;
  if (currentFrameIsLandscape_) {
    if (ev.type == InputEventType::SOFTKEY_1) ev.type = InputEventType::SOFTKEY_4;
    else if (ev.type == InputEventType::SOFTKEY_2) ev.type = InputEventType::SOFTKEY_3;
    else if (ev.type == InputEventType::SOFTKEY_3) ev.type = InputEventType::SOFTKEY_2;
    else if (ev.type == InputEventType::SOFTKEY_4) ev.type = InputEventType::SOFTKEY_1;
  }

  // Global Secret Birthday Combo: Hold S2 + S3 together (>= 0.6 s) from ANY screen!
  if (ev.type == InputEventType::SECRET_BIRTHDAY) {
    DebugLog::logf("[GIFT] Secret S2+S3 combo -> Birthday Surprise Mode!");
    showBirthdaySurprise(true);
    return;
  }

  // Special Birthday Card screen controls:
  //   Hold HOME -> Arm Gift Mode & sleep keeping the Birthday picture on screen!
  //   PTT / EC11 Click -> Replay Happy Birthday melody + rainbow LED
  //   HOME / S1..S4 -> Exit to normal Home menu
  if (screen_ == AppScreen::BIRTHDAY) {
    if (ev.type == InputEventType::HOME_LONG) {
      armBirthdayGiftAndSleep();
      return;
    }
    if (ev.type == InputEventType::PTT_DOWN || ev.type == InputEventType::ENC_PRESS) {
      playBirthdayCelebration();
      return;
    }
    if (ev.type == InputEventType::HOME_SHORT || ev.type == InputEventType::SOFTKEY_1 ||
        ev.type == InputEventType::SOFTKEY_2 || ev.type == InputEventType::SOFTKEY_3 ||
        ev.type == InputEventType::SOFTKEY_4) {
      audio_.playChime(ChimeKind::SELECT);
      input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
      navigateTo(AppScreen::HOME, true);
    }
    return;
  }

  // Global HOME events:
  //   Long-press HOME on HOME (title screen) -> Desk Stand Sleep
  //   Long-press HOME on any other screen    -> Jump straight to HOME (Main Menu)
  if (ev.type == InputEventType::HOME_LONG) {
    if (screen_ == AppScreen::HOME) {
      audio_.playChime(ChimeKind::PTT_OFF);
      enterDeepSleep("home_long_press");
      return;
    }
    if (screen_ == AppScreen::PORTAL) {
      audio_.playChime(ChimeKind::SELECT);
      exitSetupPortal();
      return;
    }
    audio_.playChime(ChimeKind::SELECT);
    if (screen_ == AppScreen::LIVE_COACH_ACTIVE) {
      input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
    }
    navigateTo(AppScreen::HOME, false);
    return;
  }

  if (screen_ == AppScreen::PORTAL) {
    if (ev.type == InputEventType::HOME_SHORT || ev.type == InputEventType::ENC_PRESS ||
        ev.type == InputEventType::SOFTKEY_4) {
      audio_.playChime(ChimeKind::SELECT);
      exitSetupPortal();
    }
    return;
  }

  if (ev.type == InputEventType::HOME_DOUBLE) {
    cfg_.orientation = (cfg_.orientation == "portrait") ? "landscape" : "portrait";
    store_.save(cfg_);
    audio_.playChime(ChimeKind::SELECT);
    display_.drawToast("Orientation: " + cfg_.orientation);
    renderCurrentScreen(true);
    return;
  }

  // Short-press HOME = universal BACK button (one step back!)
  if (ev.type == InputEventType::HOME_SHORT) {
    audio_.playChime(ChimeKind::SELECT);
    if ((screen_ == AppScreen::QUIZ_Q || screen_ == AppScreen::QUIZ_E) && quizIndex_ > 0) {
      --quizIndex_;
      quizChosen_ = (quizIndex_ < static_cast<int>(quizAnswers_.size()) && !quizAnswers_[quizIndex_].isEmpty())
                        ? quizAnswers_[quizIndex_]
                        : "A";
      quizCursor_ = 0;
      navigateTo(AppScreen::QUIZ_E);
      return;
    }
    if (screen_ == AppScreen::EHLE_ATIS || screen_ == AppScreen::RT_DRILL) {
      navigateTo(AppScreen::COMMS);
      return;
    }
    if (screen_ == AppScreen::LIVE_COACH_ACTIVE) {
      input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
      openLiveCoachPicker();
      return;
    }
    if (screen_ == AppScreen::LIVE_COACH_RESULT) {
      openLiveCoachPicker();
      return;
    }
    if (screen_ == AppScreen::LIVE_COACH_PICKER || screen_ == AppScreen::MISSION ||
        screen_ == AppScreen::MSFS_DEBRIEF) {
      navigateTo(AppScreen::SIM_PRACTICE);
      return;
    }
    if (screen_ == AppScreen::CHECKLIST || screen_ == AppScreen::EHLE_CIRCUIT ||
        screen_ == AppScreen::CABRI_LIMITS || screen_ == AppScreen::CABRI_FLOWS ||
        screen_ == AppScreen::WEAK_SPOTS) {
      navigateTo(AppScreen::KNEEPAD);
      return;
    }
    if (screen_ == AppScreen::PTT_REPLY) {
      navigateTo(prevScreen_);
      return;
    }
    if (screen_ != AppScreen::HOME) {
      navigateTo(AppScreen::HOME, false);
    }
    return;
  }

  // Global Push-To-Talk button from any screen!
  if (ev.type == InputEventType::PTT_DOWN) {
    handlePttPress();
    return;
  }

  // Screen-specific controls
  switch (screen_) {
    case AppScreen::HOME: {
      if (ev.type == InputEventType::ENC_CW) {
        homeCursor_ = (homeCursor_ + 1) % 7;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        homeCursor_ = (homeCursor_ + 6) % 7;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (homeCursor_ == 0) startLesson(false);
        else if (homeCursor_ == 1) startQuiz();
        else if (homeCursor_ == 2) navigateTo(AppScreen::COMMS);
        else if (homeCursor_ == 3) navigateTo(AppScreen::SIM_PRACTICE);
        else if (homeCursor_ == 4) navigateTo(AppScreen::KNEEPAD);
        else if (homeCursor_ == 5) { page_ = 0; navigateTo(AppScreen::PROGRESS); }
        else if (homeCursor_ == 6) navigateTo(AppScreen::SETTINGS);
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        audio_.playChime(ChimeKind::SELECT);
        startLesson(false);
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        startQuiz();
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::SIM_PRACTICE);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::KNEEPAD);
      }
      break;
    }

    case AppScreen::LESSON: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_CCW) {
        if (page_ > 0) {
          --page_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_2 || ev.type == InputEventType::ENC_CW) {
        if (page_ + 1 < totalPages_) {
          ++page_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        startQuiz();
      } else if (ev.type == InputEventType::SOFTKEY_4 || ev.type == InputEventType::ENC_PRESS) {
        completeLesson();
      }
      break;
    }

    case AppScreen::QUIZ_Q: {
      if (ev.type == InputEventType::ENC_CW) {
        quizCursor_ = (quizCursor_ + 1) % 4;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        quizCursor_ = (quizCursor_ + 3) % 4;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        const char* opts[4] = {"A", "B", "C", "D"};
        submitQuizAnswer(opts[constrain(quizCursor_, 0, 3)]);
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        submitQuizAnswer("A");
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        submitQuizAnswer("B");
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        submitQuizAnswer("C");
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        submitQuizAnswer("D");
      }
      break;
    }

    case AppScreen::QUIZ_E: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_CW ||
          ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (quizIndex_ + 1 < static_cast<int>(quizQuestions_.size())) {
          ++quizIndex_;
          quizCursor_ = 0;
          if (quizIndex_ < static_cast<int>(quizAnswers_.size()) && !quizAnswers_[quizIndex_].isEmpty()) {
            quizChosen_ = quizAnswers_[quizIndex_];
            navigateTo(AppScreen::QUIZ_E);
          } else {
            navigateTo(AppScreen::QUIZ_Q);
          }
        } else {
          finishQuizAndSubmit();
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        playQuizExplanationAudio();
      } else if (ev.type == InputEventType::SOFTKEY_3 || ev.type == InputEventType::ENC_CCW) {
        if (quizIndex_ > 0) {
          audio_.playChime(ChimeKind::SELECT);
          --quizIndex_;
          quizChosen_ = (quizIndex_ < static_cast<int>(quizAnswers_.size()) && !quizAnswers_[quizIndex_].isEmpty())
                            ? quizAnswers_[quizIndex_]
                            : "A";
          navigateTo(AppScreen::QUIZ_E);
        } else if (ev.type == InputEventType::SOFTKEY_3 && quizIndex_ < static_cast<int>(quizQuestions_.size())) {
          const String& c = quizQuestions_[quizIndex_].conceptName;
          if (!c.isEmpty()) {
            quizMissed_.push_back(c);
            audio_.playChime(ChimeKind::SELECT);
            display_.drawToast("Flagged as Weak Spot!");
          }
        }
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::HOME);
      }
      break;
    }

    case AppScreen::COMMS: {
      if (ev.type == InputEventType::ENC_CW) {
        commsCursor_ = (commsCursor_ + 1) % 3;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        commsCursor_ = (commsCursor_ + 2) % 3;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (commsCursor_ == 0) navigateTo(AppScreen::EHLE_ATIS);
        else if (commsCursor_ == 1) {
          rtFreqIdx_ = kRtDefaultFreqIdx[constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)];
          navigateTo(AppScreen::RT_DRILL);
        } else navigateTo(AppScreen::EHLE_CIRCUIT);
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_ATIS);
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        rtFreqIdx_ = kRtDefaultFreqIdx[constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)];
        navigateTo(AppScreen::RT_DRILL);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_CIRCUIT);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::HOME);
      }
      break;
    }

    case AppScreen::RT_DRILL: {
      if (ev.type == InputEventType::SOFTKEY_1) {
        if (rtDrillIdx_ > 0) {
          --rtDrillIdx_;
          rtFreqIdx_ = kRtDefaultFreqIdx[rtDrillIdx_];
          liveRadio_.disconnect();
          lastLiveWarmAttemptMs_ = 0;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        if (rtDrillIdx_ + 1 < NUM_RT_DRILLS) {
          ++rtDrillIdx_;
          rtFreqIdx_ = kRtDefaultFreqIdx[rtDrillIdx_];
          liveRadio_.disconnect();
          lastLiveWarmAttemptMs_ = 0;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::ENC_CW) {
        rtFreqIdx_ = (rtFreqIdx_ + 1) % NUM_RT_FREQS;
        audio_.playChime(ChimeKind::TICK);
        if (liveRadio_.isReady()) {
          liveRadio_.sendTune(String(kRtFreqIds[rtFreqIdx_]));
        }
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        rtFreqIdx_ = (rtFreqIdx_ + NUM_RT_FREQS - 1) % NUM_RT_FREQS;
        audio_.playChime(ChimeKind::TICK);
        if (liveRadio_.isReady()) {
          liveRadio_.sendTune(String(kRtFreqIds[rtFreqIdx_]));
        }
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        if (rtFreqIdx_ == 0) {
          playAtisAudio();
        } else {
          playRtExampleAudio();
        }
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        playRtExampleAudio();
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_ATIS);
      }
      break;
    }

    case AppScreen::EHLE_ATIS: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_PRESS) {
        playAtisAudio();
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        if (online_) {
          display_.drawToast("Refreshing EHLE METAR...");
          JsonDocument doc;
          bridge_.getJson(cfg_, "/api/v1/ehle/atis?force_refresh=true", doc);
        }
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_CIRCUIT);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::COMMS);
      }
      break;
    }

    case AppScreen::SIM_PRACTICE: {
      if (ev.type == InputEventType::ENC_CW) {
        simCursor_ = (simCursor_ + 1) % 3;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        simCursor_ = (simCursor_ + 2) % 3;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (simCursor_ == 0) openLiveCoachPicker();
        else if (simCursor_ == 1) { page_ = 0; navigateTo(AppScreen::MISSION); }
        else { page_ = 0; navigateTo(AppScreen::MSFS_DEBRIEF); }
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        audio_.playChime(ChimeKind::SELECT);
        openLiveCoachPicker();
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        page_ = 0;
        navigateTo(AppScreen::MISSION);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        page_ = 0;
        navigateTo(AppScreen::MSFS_DEBRIEF);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::HOME);
      }
      break;
    }

    case AppScreen::LIVE_COACH_PICKER: {
      if (ev.type == InputEventType::ENC_CW && !coachScenarios_.empty()) {
        coachPickerCursor_ = (coachPickerCursor_ + 1) % static_cast<int>(coachScenarios_.size());
        audio_.playChime(ChimeKind::TICK);
        drawLiveCoachPicker(false);
      } else if (ev.type == InputEventType::ENC_CCW && !coachScenarios_.empty()) {
        coachPickerCursor_ =
            (coachPickerCursor_ + static_cast<int>(coachScenarios_.size()) - 1) %
            static_cast<int>(coachScenarios_.size());
        audio_.playChime(ChimeKind::TICK);
        drawLiveCoachPicker(false);
      } else if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_PRESS) {
        if (!coachScenarios_.empty()) {
          audio_.playChime(ChimeKind::SELECT);
          const auto& sc = coachScenarios_[coachPickerCursor_];
          display_.drawToast("Starting " + sc.shortTitle + "...");
          if (msfsCoach_.startDrill(cfg_.msfsUrl, sc.id)) {
            activeCoachScenarioId_ = sc.id;
            lastCoachSeverity_ = "ok";
            lastCoachFingerprint_ = "";
            coachPartialCount_ = 0;
            coachResultSynced_ = false;
            resetCoachSpeechState();
            coachDrillStartedMs_ = millis();
            screen_ = AppScreen::LIVE_COACH_ACTIVE;
            pollLiveCoachActive(true);
            // Discard any S1 bounce / impatient re-tap buffered during start/TTS so it cannot trigger S1 Finish!
            InputEvent dropEv;
            while (input_.popEvent(dropEv)) {}
            coachDrillStartedMs_ = millis();
          } else {
            audio_.playChime(ChimeKind::INCORRECT);
            display_.drawToast("Could not start drill on PC");
          }
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        openLiveCoachPicker();
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::SETTINGS);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::SIM_PRACTICE);
      }
      break;
    }

    case AppScreen::LIVE_COACH_ACTIVE: {
      if (ev.type == InputEventType::SOFTKEY_1) {
        if ((millis() - coachDrillStartedMs_) < 2000) {
          DebugLog::logf("[COACH] Ignored S1 Finish within 2s of drill start");
          break;
        }
        audio_.playChime(ChimeKind::COMPLETE);
        display_.drawToast("Finishing drill & scoring...");
        CoachDrillResult res;
        if (msfsCoach_.finishDrill(cfg_.msfsUrl, res) && res.valid) {
          coachResult_ = res;
          coachResultSynced_ = false;
          input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
          screen_ = AppScreen::LIVE_COACH_RESULT;
          drawLiveCoachResult(true);
          if (!coachMuted_) {
            speakCoachPhrase("Drill complete. Score " + String(res.overallScore) + " out of 100.");
          }
        } else {
          DebugLog::logf("[COACH] finishDrill returned no valid result -> returning to picker");
          input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
          openLiveCoachPicker();
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        if ((millis() - coachDrillStartedMs_) < 2000) {
          DebugLog::logf("[COACH] Ignored S2 Abort within 2s of drill start");
          break;
        }
        audio_.playChime(ChimeKind::INCORRECT);
        msfsCoach_.abortDrill(cfg_.msfsUrl);
        input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
        display_.drawToast("Drill aborted");
        openLiveCoachPicker();
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        coachMuted_ = !coachMuted_;
        if (!coachMuted_) audio_.playChime(ChimeKind::TICK);
        drawLiveCoachActive(false);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::TICK);
        coachPartialCount_ = 0;
        drawLiveCoachActive(true);
      }
      break;
    }

    case AppScreen::LIVE_COACH_RESULT: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_PRESS) {
        if (!coachResult_.runId.isEmpty()) {
          audio_.playChime(ChimeKind::SELECT);
          display_.drawToast("Syncing run to Cabri Bridge...");
          if (msfsCoach_.syncRunToBridge(cfg_.msfsUrl, coachResult_.runId)) {
            coachResultSynced_ = true;
            audio_.playChime(ChimeKind::COMPLETE);
            drawLiveCoachResult(false);
          } else {
            audio_.playChime(ChimeKind::INCORRECT);
            display_.drawToast("Sync failed - check Bridge URL on PC");
          }
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        if (!activeCoachScenarioId_.isEmpty()) {
          audio_.playChime(ChimeKind::SELECT);
          display_.drawToast("Restarting drill...");
          if (msfsCoach_.startDrill(cfg_.msfsUrl, activeCoachScenarioId_)) {
            lastCoachSeverity_ = "ok";
            lastCoachFingerprint_ = "";
            coachPartialCount_ = 0;
            coachResultSynced_ = false;
            resetCoachSpeechState();
            coachDrillStartedMs_ = millis();
            screen_ = AppScreen::LIVE_COACH_ACTIVE;
            pollLiveCoachActive(true);
            // Discard any S1 bounce / impatient re-tap buffered during start/TTS so it cannot trigger S1 Finish!
            InputEvent dropEv;
            while (input_.popEvent(dropEv)) {}
            coachDrillStartedMs_ = millis();
          }
        }
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        openLiveCoachPicker();
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::SIM_PRACTICE);
      }
      break;
    }

    case AppScreen::MISSION: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_CCW) {
        page_ = (page_ + NUM_MISSIONS - 1) % NUM_MISSIONS;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_2 || ev.type == InputEventType::ENC_CW) {
        page_ = (page_ + 1) % NUM_MISSIONS;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_3 || ev.type == InputEventType::ENC_PRESS) {
        if (online_) {
          audio_.playChime(ChimeKind::COMPLETE);
          String mId = kMissionIds[constrain(page_, 0, NUM_MISSIONS - 1)];
          JsonDocument resp;
          bridge_.postJson(cfg_, "/api/v1/missions/select", "{\"mission_id\":\"" + mId + "\"}", resp);
          display_.drawToast("Mission Armed: " + mId);
          renderCurrentScreen(false);
        } else {
          display_.drawToast("Arming mission requires Wi-Fi");
        }
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        page_ = 0;
        navigateTo(AppScreen::MSFS_DEBRIEF);
      }
      break;
    }

    case AppScreen::MSFS_DEBRIEF: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_CCW) {
        if (page_ > 0) {
          --page_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_2 || ev.type == InputEventType::ENC_CW) {
        if (page_ + 1 < totalPages_) {
          ++page_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_3 || ev.type == InputEventType::ENC_PRESS) {
        handlePttDebrief(page_);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::SIM_PRACTICE);
      }
      break;
    }

    case AppScreen::KNEEPAD: {
      if (ev.type == InputEventType::ENC_CW) {
        kneepadCursor_ = (kneepadCursor_ + 1) % 5;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        kneepadCursor_ = (kneepadCursor_ + 4) % 5;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (kneepadCursor_ == 0) navigateTo(AppScreen::CHECKLIST);
        else if (kneepadCursor_ == 1) navigateTo(AppScreen::EHLE_CIRCUIT);
        else if (kneepadCursor_ == 2) navigateTo(AppScreen::CABRI_LIMITS);
        else if (kneepadCursor_ == 3) navigateTo(AppScreen::CABRI_FLOWS);
        else navigateTo(AppScreen::WEAK_SPOTS);
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::CHECKLIST);
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_CIRCUIT);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::CABRI_LIMITS);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::CABRI_FLOWS);
      }
      break;
    }

    case AppScreen::CHECKLIST: {
      if (ev.type == InputEventType::ENC_CW) {
        checklistItemCursor_ = (checklistItemCursor_ + 1) % max(1, checklistItemCount_);
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_CCW) {
        int n = max(1, checklistItemCount_);
        checklistItemCursor_ = (checklistItemCursor_ + n - 1) % n;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (online_) {
          String listId = kChecklistIds[checklistIdx_];
          JsonDocument doc;
          bridge_.postJson(cfg_,
                           "/api/v1/checklists/" + listId + "/toggle?item=" + String(checklistItemCursor_),
                           "{}", doc);
        } else if (checklistIdx_ < static_cast<int>(offlineChecklists_.size())) {
          auto& cl = offlineChecklists_[checklistIdx_];
          if (checklistItemCursor_ < static_cast<int>(cl.checked.size())) {
            cl.checked[checklistItemCursor_] = !cl.checked[checklistItemCursor_];
          }
        }
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_1) {
        checklistIdx_ = (checklistIdx_ + NUM_CHECKLISTS - 1) % NUM_CHECKLISTS;
        checklistItemCursor_ = 0;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        checklistIdx_ = (checklistIdx_ + 1) % NUM_CHECKLISTS;
        checklistItemCursor_ = 0;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        if (online_) {
          String listId = kChecklistIds[checklistIdx_];
          JsonDocument doc;
          bridge_.postJson(cfg_, "/api/v1/checklists/" + listId + "/reset", "{}", doc);
        } else if (checklistIdx_ < static_cast<int>(offlineChecklists_.size())) {
          auto& cl = offlineChecklists_[checklistIdx_];
          for (size_t i = 0; i < cl.checked.size(); ++i) cl.checked[i] = false;
        }
        checklistItemCursor_ = 0;
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::KNEEPAD);
      }
      break;
    }

    case AppScreen::EHLE_CIRCUIT:
    case AppScreen::CABRI_LIMITS:
    case AppScreen::CABRI_FLOWS:
    case AppScreen::WEAK_SPOTS: {
      if (ev.type == InputEventType::SOFTKEY_1) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::EHLE_CIRCUIT);
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::CABRI_LIMITS);
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::CABRI_FLOWS);
      } else if (ev.type == InputEventType::SOFTKEY_4 || ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::KNEEPAD);
      }
      break;
    }

    case AppScreen::PROGRESS: {
      if (ev.type == InputEventType::SOFTKEY_1) {
        if (page_ != 0) {
          page_ = 0;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        if (page_ != 1) {
          page_ = 1;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::ENC_CW || ev.type == InputEventType::ENC_CCW) {
        page_ = (page_ == 0) ? 1 : 0;
        audio_.playChime(ChimeKind::TICK);
        renderCurrentScreen(false);
      } else if (ev.type == InputEventType::SOFTKEY_3 || ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        if (online_) {
          progressForceRefresh_ = true;
          display_.drawToast("Syncing latest progress...");
          renderCurrentScreen(false);
        } else {
          display_.drawToast("Sync requires Wi-Fi");
        }
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(AppScreen::HOME);
      }
      break;
    }

    case AppScreen::SETTINGS: {
      if (ev.type == InputEventType::SOFTKEY_1) {
        cycleProfile();
      } else if (ev.type == InputEventType::SOFTKEY_2) {
        // Step volume cleanly: 0 -> 20 -> 40 -> 60 -> 80 -> 100 -> 0
        int nextVol = ((cfg_.volumePct / 20) + 1) * 20;
        if (nextVol > 100) nextVol = 0;
        adjustVolume(nextVol);
      } else if (ev.type == InputEventType::ENC_CW) {
        adjustVolume(min(100, cfg_.volumePct + 5));
      } else if (ev.type == InputEventType::ENC_CCW) {
        adjustVolume(max(0, cfg_.volumePct - 5));
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        syncOfflinePack();
      } else if (ev.type == InputEventType::SOFTKEY_4 || ev.type == InputEventType::ENC_PRESS) {
        audio_.playChime(ChimeKind::SELECT);
        enterSetupPortal();
      }
      break;
    }

    case AppScreen::PTT_REPLY: {
      if (ev.type == InputEventType::SOFTKEY_1 || ev.type == InputEventType::ENC_PRESS) {
        // S1: Replay / Play Audio
        if (online_ && !pttAudioId_.isEmpty()) {
          bridge_.streamAudioToSpeaker(cfg_, pttAudioId_, audio_, [this]() {
            input_.poll();
            InputEvent cancelEv;
            return input_.popEvent(cancelEv);
          });
        }
      } else if (ev.type == InputEventType::ENC_CCW) {
        if (pttPage_ > 0) {
          --pttPage_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        }
      } else if (ev.type == InputEventType::SOFTKEY_2 || ev.type == InputEventType::ENC_CW) {
        // S2: Next Pg or Next Drill (when RT drill is complete on last page)
        if (pttPage_ + 1 < pttTotalPages_) {
          ++pttPage_;
          audio_.playChime(ChimeKind::TICK);
          renderCurrentScreen(false);
        } else if (ev.type == InputEventType::SOFTKEY_2 && pttIsRt_ && pttDrillComplete_) {
          audio_.playChime(ChimeKind::SELECT);
          if (rtDrillIdx_ + 1 < NUM_RT_DRILLS) ++rtDrillIdx_;
          rtFreqIdx_ = kRtDefaultFreqIdx[rtDrillIdx_];
          pttDrillComplete_ = false;
          liveRadio_.disconnect();
          lastLiveWarmAttemptMs_ = 0;
          navigateTo(AppScreen::RT_DRILL);
        }
      } else if (ev.type == InputEventType::SOFTKEY_3) {
        // S3: Grade Drill (if active RT drill) or Retry (if already complete)
        if (pttIsRt_) {
          if (pttDrillComplete_) {
            audio_.playChime(ChimeKind::SELECT);
            pttDrillComplete_ = false;
            rtFreqIdx_ = kRtDefaultFreqIdx[constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)];
            liveRadio_.disconnect();
            lastLiveWarmAttemptMs_ = 0;
            navigateTo(AppScreen::RT_DRILL);
          } else {
            handleRtGrade();
          }
        }
      } else if (ev.type == InputEventType::SOFTKEY_4) {
        audio_.playChime(ChimeKind::SELECT);
        navigateTo(prevScreen_);
      }
      break;
    }

    default:
      break;
  }
}

void TabletApp::handlePttPress() {
  if (!online_) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("PTT Coach requires Wi-Fi connection");
    return;
  }

  String mode = (screen_ == AppScreen::COMMS || screen_ == AppScreen::RT_DRILL || screen_ == AppScreen::EHLE_ATIS ||
                 (screen_ == AppScreen::PTT_REPLY && prevScreen_ == AppScreen::RT_DRILL))
                    ? "rt_drill"
                    : "coach";
  String drillId = (screen_ == AppScreen::RT_DRILL ||
                    (screen_ == AppScreen::PTT_REPLY && prevScreen_ == AppScreen::RT_DRILL))
                       ? String(kRtDrillIds[constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)])
                       : "";
  String freqId = (screen_ == AppScreen::RT_DRILL ||
                   (screen_ == AppScreen::PTT_REPLY && prevScreen_ == AppScreen::RT_DRILL))
                      ? String(kRtFreqIds[constrain(rtFreqIdx_, 0, NUM_RT_FREQS - 1)])
                      : "";

  if (freqId == "atis") {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("ATIS 120.730 is RX-only! Turn knob to DEL/TWR");
    return;
  }

  // Attempt low-latency WebSocket Live Radio first (streams mic in real time + instant audio reply).
  // Automatically falls back to HTTP WAV upload if WS is unavailable or drops mid-turn.
  if (!liveRadio_.isReady()) {
    input_.setPttLed(PttLedState::THINKING_CYAN);
  }
  bool liveConnected = liveRadio_.ensureConnected(cfg_, mode, drillId, 6000, freqId,
                                                  bridge_.activeBaseUrl(cfg_));
  input_.poll();
  if (!input_.isPttHeld()) {
    input_.setPttLed(PttLedState::READY_DIM_GREEN);
    return;
  }
  bool liveStreaming = liveConnected && liveRadio_.startPttTurn();

  input_.setPttLed(PttLedState::RECORDING_RED);
  audio_.playChime(ChimeKind::PTT_ON);
  display_.drawToast(liveStreaming
                         ? (mode == "rt_drill" ? "LIVE RADIO ON AIR... Release PTT" : "LIVE COACH LISTENING...")
                         : (mode == "rt_drill" ? "LISTENING (EHLE RT DRILL)... Release PTT"
                                               : "LISTENING (CABRI COACH)... Release PTT"));

  float durationSec = 0.0f;
  size_t wavLen = audio_.recordPcmStream(
      [this]() {
        input_.poll();
        return input_.isPttHeld();
      },
      liveStreaming
          ? std::function<void(const int16_t*, size_t)>(
                [this, &liveStreaming](const int16_t* samples, size_t count) {
                  if (liveStreaming && !liveRadio_.sendPcmChunk(samples, count)) {
                    liveStreaming = false;
                  }
                })
          : nullptr,
      durationSec);

  audio_.playChime(ChimeKind::PTT_OFF);

  const float minHoldSec = liveStreaming ? 1.0f : 2.0f;
  if (wavLen == 0 || durationSec < minHoldSec) {
    if (liveStreaming) {
      liveRadio_.disconnect(); // Clear aborted partial activity cleanly
    }
    input_.setPttLed(PttLedState::READY_DIM_GREEN);
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Hold PTT >= " + String(minHoldSec, 1) + "s while speaking (" + String(durationSec, 1) + "s)");
    return;
  }

  if (liveStreaming && liveRadio_.isReady()) {
    input_.setPttLed(PttLedState::THINKING_CYAN);
    uint32_t t0 = millis();
    LiveTurnResult liveRes = liveRadio_.finishTurnAndPlay(
        audio_,
        [this]() {
          input_.poll();
          InputEvent cancelEv;
          return input_.popEvent(cancelEv);
        },
        25000);
    DebugLog::logf("[LIVE] mode=%s drill=%s (%.1fs) -> ok=%d audio=%d in %lu ms (reply=%s err=%s)",
                   mode.c_str(), drillId.c_str(), durationSec, liveRes.ok ? 1 : 0, liveRes.audioPlayed ? 1 : 0,
                   static_cast<unsigned long>(millis() - t0), liveRes.replyId.c_str(),
                   liveRes.errorMessage.c_str());
    input_.setPttLed(PttLedState::READY_DIM_GREEN);

    if (liveRes.ok) {
      if (liveRes.drillComplete) {
        audio_.playChime(ChimeKind::COMPLETE);
        liveRadio_.disconnect();
        lastLiveWarmAttemptMs_ = 0;
      }
      if (!liveRes.replyId.isEmpty()) {
        if (screen_ != AppScreen::PTT_REPLY) {
          prevScreen_ = screen_;
        }
        pttReplyId_ = liveRes.replyId;
        pttAudioId_ = "live_" + liveRes.replyId;
        pttPage_ = 0;
        pttTotalPages_ = max(1, liveRes.pages);
        pttIsRt_ = (mode == "rt_drill");
        pttDrillComplete_ = liveRes.drillComplete;
        screen_ = AppScreen::PTT_REPLY;
        renderCurrentScreen(false);
      }
      return;
    }

    // If audio already played partially, don't duplicate with HTTP; otherwise fall back seamlessly!
    liveRadio_.disconnect();
    if (liveRes.audioPlayed) {
      return;
    }
    DebugLog::logf("[LIVE] Falling back to HTTP PTT upload using captured WAV (%u B)",
                   static_cast<unsigned>(wavLen));
  }

  if (durationSec < 2.0f) {
    input_.setPttLed(PttLedState::READY_DIM_GREEN);
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Hold PTT >= 2.0s while speaking (" + String(durationSec, 1) + "s)");
    return;
  }

  input_.setPttLed(PttLedState::THINKING_CYAN);
  display_.drawToast("Sending to Cabri Coach (" + String(durationSec, 1) + "s)...");

  uint32_t t0 = millis();
  PttUploadResult res = bridge_.uploadPttWav(cfg_, audio_.wavBuffer(), wavLen, mode, -1, drillId, freqId);
  DebugLog::logf("[PTT] mode=%s drill=%s wav=%u B (%.1fs) -> HTTP %d in %lu ms (audio=%s)",
                 mode.c_str(), drillId.c_str(), static_cast<unsigned>(wavLen), durationSec, res.httpCode,
                 static_cast<unsigned long>(millis() - t0), res.audioId.c_str());
  input_.setPttLed(PttLedState::READY_DIM_GREEN);

  if (!res.ok) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Coach error (HTTP " + String(res.httpCode) + ")");
    return;
  }

  if (screen_ != AppScreen::PTT_REPLY) {
    prevScreen_ = screen_;
  }
  pttReplyId_ = res.replyId;
  pttAudioId_ = res.audioId;
  pttPage_ = 0;
  pttTotalPages_ = max(1, res.pages);
  pttIsRt_ = (mode == "rt_drill");
  pttDrillComplete_ = false;
  screen_ = AppScreen::PTT_REPLY;
  renderCurrentScreen(false);

  if (!pttAudioId_.isEmpty()) {
    bridge_.streamAudioToSpeaker(cfg_, pttAudioId_, audio_, [this]() {
      input_.poll();
      InputEvent cancelEv;
      return input_.popEvent(cancelEv);
    });
  }
}

void TabletApp::handlePttDebrief(int flightIndex) {
  if (!online_) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Telemetry debrief requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  input_.setPttLed(PttLedState::THINKING_CYAN);
  display_.drawToast("Generating MSFS telemetry debrief...");

  // Send a minimal valid 0.1s silent WAV (debrief mode bypasses 2.0s min duration on bridge)
  uint8_t dummyWav[44] = {0};
  PttUploadResult res = bridge_.uploadPttWav(cfg_, dummyWav, sizeof(dummyWav), "debrief", flightIndex);
  input_.setPttLed(PttLedState::READY_DIM_GREEN);

  if (!res.ok) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Debrief failed (HTTP " + String(res.httpCode) + ")");
    return;
  }

  prevScreen_ = AppScreen::MSFS_DEBRIEF;
  pttReplyId_ = res.replyId;
  pttAudioId_ = res.audioId;
  pttPage_ = 0;
  pttTotalPages_ = max(1, res.pages);
  pttIsRt_ = false;
  pttDrillComplete_ = false;
  screen_ = AppScreen::PTT_REPLY;
  renderCurrentScreen(false);

  if (!pttAudioId_.isEmpty()) {
    bridge_.streamAudioToSpeaker(cfg_, pttAudioId_, audio_, [this]() {
      input_.poll();
      InputEvent cancelEv;
      return input_.popEvent(cancelEv);
    });
  }
}

void TabletApp::handleRtGrade() {
  if (!online_) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("RT grading requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  input_.setPttLed(PttLedState::THINKING_CYAN);
  display_.drawToast("Grading RT drill...");

  // Drain any stray queued events before waiting for streamed audio
  InputEvent staleEv;
  while (input_.popEvent(staleEv)) {}

  if (liveRadio_.isReady()) {
    LiveTurnResult gRes = liveRadio_.finishDrillAndPlay(
        audio_,
        [this]() {
          input_.poll();
          InputEvent cancelEv;
          return input_.popEvent(cancelEv);
        },
        15000);
    liveRadio_.disconnect();
    lastLiveWarmAttemptMs_ = 0;
    if (gRes.ok && !gRes.replyId.isEmpty()) {
      input_.setPttLed(PttLedState::READY_DIM_GREEN);
      audio_.playChime(ChimeKind::COMPLETE);
      pttReplyId_ = gRes.replyId;
      pttAudioId_ = "live_" + gRes.replyId;
      pttPage_ = 0;
      pttTotalPages_ = max(1, gRes.pages);
      pttIsRt_ = true;
      pttDrillComplete_ = true;
      screen_ = AppScreen::PTT_REPLY;
      renderCurrentScreen(false);
      return;
    }
    DebugLog::logf("[RT] Live WS grade failed (%s) -> HTTP /rt_drills/grade fallback",
                   gRes.errorMessage.c_str());
  }

  String freqId = String(kRtFreqIds[constrain(rtFreqIdx_, 0, NUM_RT_FREQS - 1)]);
  String path = "/api/v1/rt_drills/" + String(constrain(rtDrillIdx_, 0, NUM_RT_DRILLS - 1)) +
                "/grade?freq=" + freqId;
  JsonDocument doc;
  bool ok = bridge_.postJson(cfg_, path, "{}", doc);
  input_.setPttLed(PttLedState::READY_DIM_GREEN);
  if (!ok) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Grade unavailable - check Wi-Fi");
    return;
  }

  String replyId = doc["reply_id"] | "";
  if (replyId.isEmpty()) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Grade unavailable");
    return;
  }

  audio_.playChime(ChimeKind::COMPLETE);
  pttReplyId_ = replyId;
  pttAudioId_ = doc["audio_id"] | "";
  pttPage_ = 0;
  pttTotalPages_ = max(1, static_cast<int>(doc["pages"] | 1));
  pttIsRt_ = true;
  pttDrillComplete_ = true;
  screen_ = AppScreen::PTT_REPLY;
  renderCurrentScreen(false);

  if (!pttAudioId_.isEmpty()) {
    bridge_.streamAudioToSpeaker(cfg_, pttAudioId_, audio_, [this]() {
      input_.poll();
      InputEvent cancelEv;
      return input_.popEvent(cancelEv);
    });
  }
}

void TabletApp::navigateTo(AppScreen next, bool forceFull) {
  if (next != AppScreen::RT_DRILL && next != AppScreen::PTT_REPLY) {
    liveRadio_.disconnect();
  }
  screen_ = next;
  renderCurrentScreen(forceFull);
}

String TabletApp::urlEncode(const String& s) {
  String out;
  out.reserve(s.length() * 2);
  const char* hex = "0123456789ABCDEF";
  for (size_t i = 0; i < s.length(); ++i) {
    uint8_t c = static_cast<uint8_t>(s[i]);
    if (isalnum(c) || c == '-' || c == '_' || c == '.' || c == '~') {
      out += static_cast<char>(c);
    } else {
      out += '%';
      out += hex[(c >> 4) & 0x0F];
      out += hex[c & 0x0F];
    }
  }
  return out;
}

String TabletApp::commonQuery(int cursor) const {
  int batt = input_.readBatteryPercent();
  String q = "orientation=" + cfg_.orientation +
             "&battery=" + String(batt) +
             "&online=" + String(online_ ? "true" : "false") +
             "&sound=" + String(audio_.isEnabled() ? "true" : "false") +
             "&volume=" + String(cfg_.volumePct);
  if (cursor >= 0) {
    q += "&cursor=" + String(cursor);
  }
  return q;
}

bool TabletApp::fetchAndDrawBridgeScreen(const String& screenId, const String& extraQuery,
                                         const String& offlineFallbackAsset,
                                         bool offlineIs4Gray, bool forceFull) {
  if (online_) {
    uint32_t t0 = millis();
    ScreenFrameResult res = bridge_.fetchScreen(cfg_, screenId, extraQuery);
    if (res.ok && res.data) {
      totalPages_ = max(1, res.totalPages);
      currentFrameIsLandscape_ = (res.orientation == "landscape");
      DebugLog::logf("[UI] GET screen/%s (%s, %s, %s) OK in %lu ms",
                     screenId.c_str(), res.orientation.c_str(), res.is4Gray ? "4gray" : "1bit",
                     bridge_.isUsingLan() ? "LAN" : "HTTPS",
                     static_cast<unsigned long>(millis() - t0));
      display_.drawPackedFrame(res.data, res.len, res.is4Gray, forceFull);
      return true;
    }
    DebugLog::logf("[UI] Bridge fetch failed for '%s' (HTTP %d, %lu ms), trying offline fallback",
                   screenId.c_str(), res.httpCode, static_cast<unsigned long>(millis() - t0));
  }

  if (!offlineFallbackAsset.isEmpty()) {
    ScreenFrameResult off;
    if (bridge_.loadOfflineFrame(offlineFallbackAsset, off, offlineIs4Gray)) {
      bool assetLandscape = (offlineFallbackAsset == "ehle_circuit.epd" ||
                             offlineFallbackAsset == "cabri_limits.epd" ||
                             offlineFallbackAsset == "ehle_atis.epd" ||
                             offlineFallbackAsset == "idle_dashboard.epd");
      currentFrameIsLandscape_ = assetLandscape;
      display_.drawPackedFrame(off.data, off.len, off.is4Gray, forceFull);
      return true;
    }
  }
  return false;
}

void TabletApp::renderCurrentScreen(bool forceFull) {
  switch (screen_) {
    case AppScreen::HOME: {
      if (!fetchAndDrawBridgeScreen("home", commonQuery(homeCursor_), "", false, forceFull)) {
        drawOfflineHome();
      }
      break;
    }
    case AppScreen::LESSON: {
      String q = commonQuery() + "&page=" + String(page_);
      String offAsset = "lesson_p" + String(page_) + ".epd";
      if (!fetchAndDrawBridgeScreen("lesson", q, offAsset, false, forceFull)) {
        display_.drawStatusCard("LESSON UNAVAILABLE",
                                "No Wi-Fi and no cached offline lesson.",
                                "Go to Settings -> S3 Sync Pack while online.",
                                "HOME: Return to Menu");
      }
      break;
    }
    case AppScreen::QUIZ_Q: {
      if (quizIsOffline_) {
        ScreenFrameResult off;
        if (bridge_.loadOfflineFrame("quiz_0_q" + String(quizIndex_) + ".epd", off, false)) {
          currentFrameIsLandscape_ = false;
          display_.drawPackedFrame(off.data, off.len, false, forceFull);
          break;
        }
      }
      String q = commonQuery(quizCursor_) + "&quiz_id=" + quizId_ + "&page=" + String(quizIndex_);
      fetchAndDrawBridgeScreen("quiz_q", q, "", false, forceFull);
      break;
    }
    case AppScreen::QUIZ_E: {
      if (quizIsOffline_) {
        ScreenFrameResult off;
        if (bridge_.loadOfflineFrame("quiz_0_e" + String(quizIndex_) + ".epd", off, false)) {
          currentFrameIsLandscape_ = false;
          display_.drawPackedFrame(off.data, off.len, false, forceFull);
          break;
        }
      }
      String q = commonQuery() + "&quiz_id=" + quizId_ + "&page=" + String(quizIndex_) +
                 "&chosen=" + quizChosen_;
      fetchAndDrawBridgeScreen("quiz_e", q, "", false, forceFull);
      break;
    }
    case AppScreen::COMMS: {
      if (!fetchAndDrawBridgeScreen("comms", commonQuery(commsCursor_), "", false, forceFull)) {
        display_.drawStatusCard("COMMUNICATIONS TRAINER",
                                "S1: EHLE ATIS (offline cache if synced)",
                                "S2: RT Trainer  |  S3: EHLE Circuit",
                                "HOME: Back");
      }
      break;
    }
    case AppScreen::RT_DRILL: {
      String q = commonQuery(rtFreqIdx_) + "&page=" + String(rtDrillIdx_);
      if (!fetchAndDrawBridgeScreen("rt_drill", q, "", false, forceFull)) {
        display_.drawStatusCard("EHLE RT TRAINER",
                                "Requires Wi-Fi to load RT drills & ATC coach.",
                                "WHO -> CALLSIGN -> WHERE -> WHAT",
                                "HOME: Back");
      }
      break;
    }
    case AppScreen::EHLE_ATIS: {
      if (!fetchAndDrawBridgeScreen("ehle_atis", commonQuery(), "ehle_atis.epd", false, forceFull)) {
        display_.drawStatusCard("EHLE ATIS", "Offline and no cached ATIS.", "", "S4: Back");
      }
      break;
    }
    case AppScreen::SIM_PRACTICE: {
      String q = commonQuery(simCursor_) + "&msfs_url=" + urlEncode(cfg_.msfsUrl);
      if (!fetchAndDrawBridgeScreen("sim_practice", q, "", false, forceFull)) {
        display_.drawStatusCard("SIMULATOR PRACTICE",
                                "S1: Live Coach (:8765 LAN)  |  S2: Missions",
                                "S3: MSFS Debriefs  |  PC: " + (cfg_.msfsUrl.isEmpty() ? String("Not set") : cfg_.msfsUrl),
                                "S4: Home");
      }
      break;
    }
    case AppScreen::LIVE_COACH_PICKER:
      drawLiveCoachPicker(forceFull);
      break;
    case AppScreen::LIVE_COACH_ACTIVE:
      drawLiveCoachActive(forceFull);
      break;
    case AppScreen::LIVE_COACH_RESULT:
      drawLiveCoachResult(forceFull);
      break;
    case AppScreen::MISSION: {
      String q = commonQuery() + "&page=" + String(page_);
      if (!fetchAndDrawBridgeScreen("mission", q, "", true, forceFull)) {
        display_.drawStatusCard("INSTRUCTOR MISSIONS", "Requires Wi-Fi to Cabri Bridge.", "", "S4: Back");
      }
      break;
    }
    case AppScreen::MSFS_DEBRIEF: {
      String q = commonQuery() + "&page=" + String(page_);
      if (!fetchAndDrawBridgeScreen("msfs_debrief", q, "", true, forceFull)) {
        display_.drawStatusCard("MSFS FLIGHT DEBRIEFS", "Requires Wi-Fi to Cabri Bridge.", "", "S4: Back");
      }
      break;
    }
    case AppScreen::KNEEPAD: {
      if (!fetchAndDrawBridgeScreen("kneepad", commonQuery(kneepadCursor_), "", false, forceFull)) {
        drawOfflineKneepad();
      }
      break;
    }
    case AppScreen::CHECKLIST: {
      String listId = kChecklistIds[constrain(checklistIdx_, 0, NUM_CHECKLISTS - 1)];
      String q = commonQuery(checklistItemCursor_) + "&list_id=" + listId;
      if (online_) {
        ScreenFrameResult res = bridge_.fetchScreen(cfg_, "checklist", q);
        if (res.ok && res.data) {
          checklistItemCount_ = max(1, res.totalPages);
          display_.drawPackedFrame(res.data, res.len, res.is4Gray, forceFull);
          break;
        }
      }
      drawOfflineChecklist();
      break;
    }
    case AppScreen::EHLE_CIRCUIT:
      fetchAndDrawBridgeScreen("ehle_circuit", commonQuery(), "ehle_circuit.epd", true, forceFull);
      break;
    case AppScreen::CABRI_LIMITS:
      fetchAndDrawBridgeScreen("cabri_limits", commonQuery(), "cabri_limits.epd", false, forceFull);
      break;
    case AppScreen::CABRI_FLOWS:
      fetchAndDrawBridgeScreen("cabri_flows", commonQuery(), "cabri_flows.epd", false, forceFull);
      break;
    case AppScreen::WEAK_SPOTS:
      fetchAndDrawBridgeScreen("weak_spots", commonQuery(), "weak_spots.epd", false, forceFull);
      break;
    case AppScreen::PROGRESS: {
      String q = commonQuery() + "&page=" + String(page_);
      if (progressForceRefresh_) {
        q += "&force_refresh=true";
        progressForceRefresh_ = false;
      }
      if (!fetchAndDrawBridgeScreen("progress", q, "", false, forceFull)) {
        display_.drawStatusCard("MY PROGRESS (OFFLINE)",
                                "Connect to Wi-Fi to view your 37-day",
                                "syllabus grid, quiz scores & weak spots.",
                                "S4 / HOME: Main Menu");
      }
      break;
    }

    case AppScreen::SETTINGS: {
      String q = commonQuery() +
                 "&wifi_ssid=" + urlEncode(wifi_.connectedSsid()) +
                 "&bridge_url=" + urlEncode(bridge_.activeBaseUrl(cfg_)) +
                 "&msfs_url=" + urlEncode(cfg_.msfsUrl);
      if (!fetchAndDrawBridgeScreen("settings", q, "", false, forceFull)) {
        display_.drawStatusCard("SETTINGS (OFFLINE)",
                                "Profile: " + cfg_.profileId + "  |  Volume: " + String(cfg_.volumePct) + "%",
                                "MSFS PC: " + (cfg_.msfsUrl.isEmpty() ? String("Not set") : cfg_.msfsUrl),
                                "S2: Vol  |  EC11: +/-5%  |  S4: Wi-Fi & OTA Portal");
      }
      break;
    }
    case AppScreen::PTT_REPLY: {
      String q = commonQuery() + "&reply_id=" + pttReplyId_ + "&page=" + String(pttPage_);
      fetchAndDrawBridgeScreen("ptt", q, "", false, forceFull);
      break;
    }
    case AppScreen::PORTAL:
      display_.drawWifiSetupQr(WifiPortal::AP_SSID, WifiPortal::AP_PASS, "192.168.4.1");
      break;
    case AppScreen::BIRTHDAY:
      currentFrameIsLandscape_ = true;
      display_.drawPackedFrame(kBirthdayFrame, BIRTHDAY_FRAME_BYTES, false, true);
      break;
  }
}

void TabletApp::startLesson(bool forceRefresh) {
  page_ = 0;
  lessonIsOffline_ = false;
  if (online_) {
    display_.drawToast("Preparing today's Cabri G2 lesson...");
    JsonDocument doc;
    String body = forceRefresh ? "{\"force_refresh\":true}" : "{\"force_refresh\":false}";
    if (bridge_.postJson(cfg_, "/api/v1/lesson/prepare", body, doc)) {
      currentLessonDay_ = doc["day"] | 1;
      totalPages_ = max(1, static_cast<int>(doc["pages"] | 1));
      navigateTo(AppScreen::LESSON);
      return;
    }
  }
  // Offline fallback
  JsonDocument meta;
  if (bridge_.loadOfflineJson("lesson_meta.json", meta)) {
    currentLessonDay_ = meta["day"] | 1;
    totalPages_ = max(1, static_cast<int>(meta["pages"] | 1));
    lessonIsOffline_ = true;
    navigateTo(AppScreen::LESSON);
  } else {
    display_.drawToast("No offline lesson cached (sync in Settings)");
  }
}

void TabletApp::completeLesson() {
  audio_.playChime(ChimeKind::COMPLETE);
  String body = "{\"day\":" + String(currentLessonDay_) + "}";
  if (online_) {
    display_.drawToast("Completing Day " + String(currentLessonDay_) + "...");
    JsonDocument doc;
    if (bridge_.postJson(cfg_, "/api/v1/lesson/complete", body, doc)) {
      display_.drawToast("Day " + String(currentLessonDay_) + " saved & synced!");
      delay(800);
      navigateTo(AppScreen::HOME);
      return;
    }
  }
  bridge_.queueOfflineAction("lesson_complete", body);
  display_.drawToast("Saved offline (will sync on Wi-Fi)");
  delay(800);
  navigateTo(AppScreen::HOME);
}

void TabletApp::startQuiz() {
  quizQuestions_.clear();
  quizAnswers_.clear();
  quizMissed_.clear();
  quizIndex_ = 0;
  quizCursor_ = 0;
  quizScore_ = 0;
  quizIsOffline_ = false;

  if (online_) {
    display_.drawToast("Generating 10-question PPL(H) quiz...");
    JsonDocument doc;
    if (bridge_.postJson(cfg_, "/api/v1/quiz/generate", "{\"count\":10}", doc)) {
      quizId_ = doc["quiz_id"] | "";
      quizTopic_ = doc["topic"] | "Cabri G2 Quiz";
      for (JsonObject q : doc["questions"].as<JsonArray>()) {
        QuizMetaQuestion mq;
        mq.id = q["id"] | 1;
        mq.correct = q["correct"] | "A";
        mq.conceptName = q["concept"] | "";
        quizQuestions_.push_back(mq);
      }
      if (!quizQuestions_.empty()) {
        quizAnswers_.assign(quizQuestions_.size(), "");
        navigateTo(AppScreen::QUIZ_Q);
        return;
      }
    }
  }

  // Offline cached quiz fallback
  JsonDocument off;
  if (bridge_.loadOfflineJson("quiz_0.json", off)) {
    quizId_ = off["id"] | "offline_0";
    quizTopic_ = off["topic"] | "Offline Cabri Quiz";
    for (JsonObject q : off["questions"].as<JsonArray>()) {
      QuizMetaQuestion mq;
      mq.id = q["id"] | 1;
      mq.correct = q["correct"] | "A";
      mq.conceptName = q["concept"] | "";
      quizQuestions_.push_back(mq);
    }
    if (!quizQuestions_.empty()) {
      quizAnswers_.assign(quizQuestions_.size(), "");
      quizIsOffline_ = true;
      navigateTo(AppScreen::QUIZ_Q);
      return;
    }
  }

  audio_.playChime(ChimeKind::INCORRECT);
  display_.drawToast("Quiz unavailable offline (sync in Settings)");
}

void TabletApp::submitQuizAnswer(const String& choice) {
  if (quizIndex_ >= static_cast<int>(quizQuestions_.size())) return;
  quizChosen_ = choice;
  bool alreadyAnswered = (quizIndex_ < static_cast<int>(quizAnswers_.size()) && !quizAnswers_[quizIndex_].isEmpty());
  if (quizIndex_ < static_cast<int>(quizAnswers_.size())) {
    quizAnswers_[quizIndex_] = choice;
  }
  const auto& q = quizQuestions_[quizIndex_];
  if (choice.equalsIgnoreCase(q.correct)) {
    if (!alreadyAnswered) ++quizScore_;
    audio_.playChime(ChimeKind::CORRECT);
  } else {
    audio_.playChime(ChimeKind::INCORRECT);
    if (!alreadyAnswered && !q.conceptName.isEmpty()) quizMissed_.push_back(q.conceptName);
  }
  navigateTo(AppScreen::QUIZ_E);
}

void TabletApp::playQuizExplanationAudio() {
  if (!online_ || quizIsOffline_) {
    display_.drawToast("Voice explanation requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  display_.drawToast("Loading spoken explanation...");
  JsonDocument doc;
  String path = "/api/v1/quiz/" + quizId_ + "/audio?page=" + String(quizIndex_) + "&chosen=" + quizChosen_;
  if (bridge_.postJson(cfg_, path, "{}", doc)) {
    String audioId = doc["audio_id"] | "";
    if (!audioId.isEmpty()) {
      bridge_.streamAudioToSpeaker(cfg_, audioId, audio_, [this]() {
        input_.poll();
        InputEvent cancelEv;
        return input_.popEvent(cancelEv);
      });
    }
  }
}

void TabletApp::finishQuizAndSubmit() {
  audio_.playChime(ChimeKind::COMPLETE);
  int total = max(1, static_cast<int>(quizQuestions_.size()));
  int pct = (quizScore_ * 100) / total;

  JsonDocument payload;
  payload["topic"] = quizTopic_;
  payload["score"] = String(quizScore_) + "/" + String(total);
  JsonArray missed = payload["missed_concepts"].to<JsonArray>();
  for (const auto& m : quizMissed_) missed.add(m);
  String body;
  serializeJson(payload, body);

  if (online_) {
    JsonDocument resp;
    if (bridge_.postJson(cfg_, "/api/v1/quiz/submit", body, resp)) {
      display_.drawStatusCard("QUIZ COMPLETE!",
                              "Score: " + String(quizScore_) + " / " + String(total) + " (" + String(pct) + "%)",
                              "Topic: " + quizTopic_,
                              "Synced to GitHub progress log  |  HOME: Menu");
      delay(2200);
      navigateTo(AppScreen::HOME);
      return;
    }
  }
  bridge_.queueOfflineAction("quiz_submit", body);
  display_.drawStatusCard("QUIZ COMPLETE (OFFLINE)",
                          "Score: " + String(quizScore_) + " / " + String(total) + " (" + String(pct) + "%)",
                          "Result queued for next Wi-Fi sync.",
                          "HOME: Return to Menu");
  delay(2200);
  navigateTo(AppScreen::HOME);
}

void TabletApp::playRtExampleAudio() {
  if (!online_) {
    display_.drawToast("Example audio requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  display_.drawToast("Playing example radio call...");
  JsonDocument doc;
  String path = "/api/v1/rt_drills/" + String(rtDrillIdx_) + "/example_audio";
  if (bridge_.postJson(cfg_, path, "{}", doc)) {
    String audioId = doc["audio_id"] | "";
    if (!audioId.isEmpty()) {
      bridge_.streamAudioToSpeaker(cfg_, audioId, audio_, [this]() {
        input_.poll();
        InputEvent cancelEv;
        return input_.popEvent(cancelEv);
      });
      return;
    }
  }
  audio_.playChime(ChimeKind::INCORRECT);
  display_.drawToast("Example audio unavailable");
}

void TabletApp::playAtisAudio() {
  if (!online_) {
    display_.drawToast("Voice ATIS requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  display_.drawToast("Synthesizing EHLE ATIS audio...");
  JsonDocument doc;
  if (bridge_.getJson(cfg_, "/api/v1/ehle/atis?include_audio=true", doc)) {
    String audioId = doc["audio_id"] | "";
    if (!audioId.isEmpty()) {
      bridge_.streamAudioToSpeaker(cfg_, audioId, audio_, [this]() {
        input_.poll();
        InputEvent cancelEv;
        return input_.popEvent(cancelEv);
      });
      return;
    }
  }
  audio_.playChime(ChimeKind::INCORRECT);
  display_.drawToast("ATIS audio unavailable");
}

void TabletApp::cycleProfile() {
  audio_.playChime(ChimeKind::SELECT);
  if (online_) {
    JsonDocument doc;
    if (bridge_.getJson(cfg_, "/api/v1/profiles", doc)) {
      JsonArray arr = doc["profiles"].as<JsonArray>();
      std::vector<String> ids;
      for (JsonObject p : arr) {
        String id = p["id"] | "";
        if (!id.isEmpty()) ids.push_back(id);
      }
      if (!ids.empty()) {
        size_t idx = 0;
        for (size_t i = 0; i < ids.size(); ++i) {
          if (ids[i] == cfg_.profileId) {
            idx = (i + 1) % ids.size();
            break;
          }
        }
        cfg_.profileId = ids[idx];
        store_.save(cfg_);
        JsonDocument sel;
        bridge_.postJson(cfg_, "/api/v1/profiles/" + cfg_.profileId + "/select", "{}", sel);
        display_.drawToast("Profile: " + cfg_.profileId);
        renderCurrentScreen(false);
        return;
      }
    }
  }
  // Offline toggle between alice and sandbox
  cfg_.profileId = (cfg_.profileId == "alice") ? "sandbox" : "alice";
  store_.save(cfg_);
  display_.drawToast("Profile: " + cfg_.profileId);
  renderCurrentScreen(false);
}

void TabletApp::adjustVolume(int newVolPct) {
  cfg_.volumePct = constrain(newVolPct, 0, 100);
  cfg_.soundEnabled = (cfg_.volumePct > 0);
  store_.save(cfg_);
  audio_.setVolume(cfg_.volumePct, cfg_.soundEnabled);
  if (cfg_.volumePct > 0) {
    audio_.playChime(ChimeKind::TICK);
  }
  renderCurrentScreen(false);
}

void TabletApp::syncOfflinePack() {
  if (!online_) {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Offline pack sync requires Wi-Fi");
    return;
  }
  audio_.playChime(ChimeKind::SELECT);
  display_.drawToast("Syncing offline flight-bag pack...");
  int flushed = bridge_.flushOfflineQueue(cfg_);
  bool ok = bridge_.syncOfflineBundle(cfg_, [this](const String& msg) {
    display_.drawToast(msg);
  });
  if (ok) {
    audio_.playChime(ChimeKind::COMPLETE);
    String msg = "Offline pack synced!";
    if (flushed > 0) msg += " (+" + String(flushed) + " queued)";
    display_.drawToast(msg);
    offlineChecklists_.clear();
  } else {
    audio_.playChime(ChimeKind::INCORRECT);
    display_.drawToast("Offline pack sync failed");
  }
  renderCurrentScreen(false);
}

const char* TabletApp::screenName(AppScreen s) {
  switch (s) {
    case AppScreen::HOME: return "HOME";
    case AppScreen::LESSON: return "LESSON";
    case AppScreen::QUIZ_Q: return "QUIZ_Q";
    case AppScreen::QUIZ_E: return "QUIZ_E";
    case AppScreen::COMMS: return "COMMS";
    case AppScreen::RT_DRILL: return "RT_DRILL";
    case AppScreen::EHLE_ATIS: return "EHLE_ATIS";
    case AppScreen::SIM_PRACTICE: return "SIM_PRACTICE";
    case AppScreen::LIVE_COACH_PICKER: return "LIVE_COACH_PICKER";
    case AppScreen::LIVE_COACH_ACTIVE: return "LIVE_COACH_ACTIVE";
    case AppScreen::LIVE_COACH_RESULT: return "LIVE_COACH_RESULT";
    case AppScreen::MISSION: return "MISSION";
    case AppScreen::MSFS_DEBRIEF: return "MSFS_DEBRIEF";
    case AppScreen::KNEEPAD: return "KNEEPAD";
    case AppScreen::CHECKLIST: return "CHECKLIST";
    case AppScreen::EHLE_CIRCUIT: return "EHLE_CIRCUIT";
    case AppScreen::CABRI_LIMITS: return "CABRI_LIMITS";
    case AppScreen::CABRI_FLOWS: return "CABRI_FLOWS";
    case AppScreen::WEAK_SPOTS: return "WEAK_SPOTS";
    case AppScreen::PROGRESS: return "PROGRESS";
    case AppScreen::SETTINGS: return "SETTINGS";
    case AppScreen::PTT_REPLY: return "PTT_REPLY";
    case AppScreen::PORTAL: return "PORTAL";
    case AppScreen::BIRTHDAY: return "BIRTHDAY";
  }
  return "UNKNOWN";
}

void TabletApp::startDebugServer() {
  debugServer_.begin(
      [this]() {
        DebugStatusSnapshot snap;
        snap.ip = wifi_.localIp();
        snap.ssid = wifi_.connectedSsid();
        snap.rssi = WiFi.RSSI();
        snap.vbat = input_.readBatteryVolts();
        snap.battPct = input_.readBatteryPercent();
        snap.screen = screenName(screen_);
        snap.profile = cfg_.profileId;
        snap.orientation = currentFrameIsLandscape_ ? "landscape" : "portrait";
        snap.msfsUrl = cfg_.msfsUrl;
        snap.volumePct = cfg_.volumePct;
        return snap;
      },
      [this](const String& action) -> String {
        lastActivityMs_ = millis();
        if (action == "chime") {
          DebugLog::logf("[DBG] Remote chime test (vol=%d%%)", cfg_.volumePct);
          audio_.playChime(ChimeKind::COMPLETE);
          return "Chime played";
        }
        if (action == "refresh") {
          DebugLog::logf("[DBG] Remote full E-Ink refresh");
          renderCurrentScreen(true);
          return "Screen refreshed";
        }
        if (action == "portal") {
          DebugLog::logf("[DBG] Remote Setup AP requested");
          enterSetupPortal();
          return "Setup AP started";
        }
        if (action == "birthday") {
          DebugLog::logf("[DBG] Remote Birthday Card preview");
          showBirthdaySurprise(true);
          return "Birthday card displayed!";
        }
        if (action == "arm_gift") {
          DebugLog::logf("[DBG] Remote Arm Birthday Gift & Sleep scheduled");
          pendingArmGiftSleep_ = true;
          return "Birthday Gift Mode armed — drawing card & sleeping!";
        }
        return "Unknown action: " + action;
      });
}

void TabletApp::enterSetupPortal() {
  bridge_.resetConnection();
  liveRadio_.disconnect();
  debugServer_.stop();
  screen_ = AppScreen::PORTAL;
  input_.setPttLed(PttLedState::THINKING_CYAN);
  wifi_.startPortal(cfg_, store_);
  display_.drawWifiSetupQr(WifiPortal::AP_SSID, WifiPortal::AP_PASS, "192.168.4.1");
}

void TabletApp::exitSetupPortal() {
  wifi_.stopPortal();
  display_.drawStatusCard("CONNECTING WI-FI...",
                          "Reconnecting with updated settings...",
                          "Profile: " + cfg_.profileId + "  |  Vol: " + String(cfg_.volumePct) + "%",
                          "Please wait...");
  online_ = wifi_.connectSaved(cfg_, store_, 5000);
  input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
  if (online_) {
    DebugLog::logf("[NET] Reconnected: %s (%s, RSSI %d dBm)",
                   wifi_.connectedSsid().c_str(), wifi_.localIp().c_str(), WiFi.RSSI());
    bridge_.probeFastEndpoint(cfg_);
    startDebugServer();
    bridge_.flushOfflineQueue(cfg_);
  }
  navigateTo(AppScreen::HOME, true);
}

void TabletApp::playBirthdayCelebration() {
  static constexpr uint8_t kRainbow[6][3] = {
      {150, 0, 60},   // Magenta
      {150, 50, 0},   // Warm Gold
      {0, 140, 40},   // Emerald
      {0, 120, 140},  // Sky Cyan
      {60, 40, 160},  // Royal Blue
      {160, 100, 0},  // Amber
  };
  audio_.playBirthdayMelody([this](int step) {
    const auto& c = kRainbow[step % 6];
    input_.setPttRgb(c[0], c[1], c[2]);
  });
  input_.setPttRgb(140, 30, 80); // Warm celebratory pink-magenta glow while on card
}

void TabletApp::showBirthdaySurprise(bool playMelody) {
  screen_ = AppScreen::BIRTHDAY;
  currentFrameIsLandscape_ = true;
  display_.drawPackedFrame(kBirthdayFrame, BIRTHDAY_FRAME_BYTES, false, true);
  if (playMelody) {
    playBirthdayCelebration();
  }
}

void TabletApp::armBirthdayGiftAndSleep() {
  DebugLog::logf("[GIFT] Arming Birthday Present Mode (keeping Birthday Card on E-Ink & sleeping)...");
  cfg_.giftModeArmed = true;
  store_.save(cfg_);
  screen_ = AppScreen::BIRTHDAY;
  currentFrameIsLandscape_ = true;
  display_.drawPackedFrame(kBirthdayFrame, BIRTHDAY_FRAME_BYTES, false, true);
  audio_.playChime(ChimeKind::COMPLETE);
  debugServer_.stop();
  audio_.shutdown();
  display_.powerOffAndHibernate();
  input_.prepareForDeepSleep();
  bridge_.resetConnection();
  liveRadio_.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);
  delay(60);
  esp_deep_sleep_start();
}

void TabletApp::enterDeepSleep(const String& reason) {
  DebugLog::logf("[PWR] Entering deep sleep (%s)...", reason.c_str());
  debugServer_.stop();

  // Render Desk Dashboard (online or offline cached) before powering off display
  if (reason != "critical_battery") {
    if (!fetchAndDrawBridgeScreen("idle", commonQuery(), "idle_dashboard.epd", true, true)) {
      display_.drawStatusCard("CABRI G2 FLIGHT COACH",
                              "Sleeping — Press HOME or EC11 to wake.",
                              "Profile: " + cfg_.profileId + "  |  Batt: " + String(input_.readBatteryPercent()) + "%",
                              "EHLE Lelystad PPL(H) Companion");
    }
  }

  audio_.shutdown();
  display_.powerOffAndHibernate();
  input_.prepareForDeepSleep();
  bridge_.resetConnection();
  liveRadio_.disconnect();
  WiFi.disconnect(true);
  WiFi.mode(WIFI_OFF);

  delay(60);
  esp_deep_sleep_start();
}

// ---------------------------------------------------------------------------
// Offline Native Fallback Screens (100% usable without Wi-Fi)
// ---------------------------------------------------------------------------

void TabletApp::drawOfflineHome() {
  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  d.setFullWindow();
  d.firstPage();
  const char* items[7] = {
      "1. Lesson (Offline Cache)",
      "2. Quiz (Offline Cache)",
      "3. Communications Trainer",
      "4. Simulator Practice (LAN)",
      "5. Kneepad Mode (Offline Ready)",
      "6. My Progress (Wi-Fi)",
      "7. Settings & Wi-Fi / Volume",
  };
  do {
    d.fillScreen(GxEPD_WHITE);
    d.fillRect(0, 0, 800, 52, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(18, 34);
    d.print("CABRI G2 FLIGHT COACH  [OFFLINE]");
    d.setFont(&FreeSans9pt7b);
    d.setCursor(540, 32);
    d.printf("Batt %d%% | Vol %d%%", input_.readBatteryPercent(), cfg_.volumePct);

    for (int i = 0; i < 7; ++i) {
      int y = 62 + i * 56;
      bool sel = (i == homeCursor_);
      if (sel) {
        d.fillRoundRect(20, y, 646, 48, 6, GxEPD_BLACK);
        d.setTextColor(GxEPD_WHITE);
      } else {
        d.drawRoundRect(20, y, 646, 48, 6, GxEPD_BLACK);
        d.setTextColor(GxEPD_BLACK);
      }
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(38, y + 31);
      d.print(items[i]);
    }
    drawLandscapeSoftkeys(d, "Lesson", "Quiz", "Sim Prac", "Kneepad");
  } while (d.nextPage());
  display_.resetPartialCounter();
}

void TabletApp::drawOfflineKneepad() {
  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  d.setFullWindow();
  d.firstPage();
  const char* items[5] = {
      "1. Cabri G2 Checklists (8 Lists)",
      "2. EHLE Circuit Diagram",
      "3. Cabri G2 Limitations Card",
      "4. Emergency Memory Flows",
      "5. Weak Spots to Drill",
  };
  do {
    d.fillScreen(GxEPD_WHITE);
    d.fillRect(0, 0, 800, 52, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(18, 34);
    d.print("KNEEPAD MODE  (OFFLINE FLIGHT BAG)");

    for (int i = 0; i < 5; ++i) {
      int y = 76 + i * 74;
      bool sel = (i == kneepadCursor_);
      if (sel) {
        d.fillRoundRect(20, y, 646, 62, 6, GxEPD_BLACK);
        d.setTextColor(GxEPD_WHITE);
      } else {
        d.drawRoundRect(20, y, 646, 62, 6, GxEPD_BLACK);
        d.setTextColor(GxEPD_BLACK);
      }
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(38, y + 38);
      d.print(items[i]);
    }
    drawLandscapeSoftkeys(d, "Checklist", "Circuit", "Limits", "Flows");
  } while (d.nextPage());
  display_.resetPartialCounter();
}

void TabletApp::loadOfflineChecklists() {
  if (!offlineChecklists_.empty()) return;
  JsonDocument doc;
  if (!bridge_.loadOfflineJson("checklists.json", doc)) return;
  for (JsonObject clObj : doc["checklists"].as<JsonArray>()) {
    OfflineChecklist cl;
    cl.id = clObj["id"] | "";
    cl.title = clObj["title"] | "";
    for (JsonObject it : clObj["items"].as<JsonArray>()) {
      cl.challenges.push_back(it["challenge"] | "");
      cl.responses.push_back(it["response"] | "");
      cl.checked.push_back(false);
    }
    offlineChecklists_.push_back(std::move(cl));
  }
}

void TabletApp::drawOfflineChecklist() {
  loadOfflineChecklists();
  if (offlineChecklists_.empty()) {
    display_.drawStatusCard("CHECKLISTS OFFLINE",
                            "No cached checklists.json on device.",
                            "Connect Wi-Fi -> Settings -> S3 Sync Pack.",
                            "S4: Back to Kneepad");
    return;
  }
  int idx = constrain(checklistIdx_, 0, static_cast<int>(offlineChecklists_.size()) - 1);
  const auto& cl = offlineChecklists_[idx];
  checklistItemCount_ = max(1, static_cast<int>(cl.challenges.size()));
  checklistItemCursor_ = constrain(checklistItemCursor_, 0, checklistItemCount_ - 1);

  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  d.setFullWindow();
  d.firstPage();
  do {
    d.fillScreen(GxEPD_WHITE);
    d.fillRect(0, 0, 676, 48, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(16, 32);
    d.print(truncateText(cl.title, 36));

    int start = max(0, checklistItemCursor_ - 5);
    int y = 64;
    for (int i = start; i < static_cast<int>(cl.challenges.size()) && y < 448; ++i) {
      bool sel = (i == checklistItemCursor_);
      bool chk = cl.checked[i];
      if (sel) {
        d.fillRect(12, y - 4, 654, 38, GxEPD_BLACK);
        d.setTextColor(GxEPD_WHITE);
      } else {
        d.drawFastHLine(12, y + 34, 654, GxEPD_BLACK);
        d.setTextColor(GxEPD_BLACK);
      }
      d.setFont(&FreeSansBold9pt7b);
      d.setCursor(20, y + 20);
      d.print(chk ? "[X] " : "[ ] ");
      d.print(truncateText(cl.challenges[i], 28));
      d.setCursor(410, y + 20);
      d.print(truncateText(cl.responses[i], 20));
      y += 42;
    }
    drawLandscapeSoftkeys(d, "Prev List", "Next List", "Reset", "Kneepad");
  } while (d.nextPage());
  display_.resetPartialCounter();
}

// ---------------------------------------------------------------------------
// Native E-Ink MSFS 2024 Live Coach (Direct LAN to msfs-companion :8765)
// ---------------------------------------------------------------------------

void TabletApp::openLiveCoachPicker() {
  screen_ = AppScreen::LIVE_COACH_PICKER;
  if (cfg_.msfsUrl.isEmpty()) {
    coachScenarios_.clear();
    drawLiveCoachPicker(true);
    return;
  }

  display_.drawToast("Connecting to MSFS Live Coach...");
  // Kick off background pre-warming of Cabri G2 Live Coach spoken callouts on cabri-bridge (once per boot)
  if (online_ && !coachWarmTriggered_) {
    coachWarmTriggered_ = true;
    JsonDocument warmResp;
    bridge_.postJson(cfg_, "/api/v1/tts/warm_coach", "{}", warmResp);
  }

  // Check if a drill is already running on the PC — jump straight into cockpit view!
  CoachLiveState st;
  CoachDrillResult res;
  if (msfsCoach_.fetchState(cfg_.msfsUrl, st, res) && st.reachable && st.active) {
    coachState_ = st;
    coachResult_ = res;
    activeCoachScenarioId_ = st.scenarioId;
    lastCoachSeverity_ = st.severity;
    lastCoachFingerprint_ = "";
    coachPartialCount_ = 0;
    resetCoachSpeechState();
    coachDrillStartedMs_ = millis();
    screen_ = AppScreen::LIVE_COACH_ACTIVE;
    updateLiveCoachLedAndChime();
    drawLiveCoachActive(true);
    maybeSpeakCoachCue(st);
    InputEvent dropEv;
    while (input_.popEvent(dropEv)) {}
    coachDrillStartedMs_ = millis();
    return;
  }

  msfsCoach_.fetchPlan(cfg_.msfsUrl, coachScenarios_);
  coachPickerCursor_ = constrain(coachPickerCursor_, 0, max(0, static_cast<int>(coachScenarios_.size()) - 1));
  drawLiveCoachPicker(true);
}

void TabletApp::drawLiveCoachPicker(bool forceFull) {
  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  if (forceFull || display_.shouldForceFull()) {
    d.setFullWindow();
    display_.resetPartialCounter();
  } else {
    d.setPartialWindow(0, 0, 800, 480);
    display_.notePartialRefresh();
  }

  d.firstPage();
  do {
    d.fillScreen(GxEPD_WHITE);
    d.fillRect(0, 0, 676, 52, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(16, 34);
    d.print("MSFS 2024 LIVE COACH  (DRILLS)");

    if (cfg_.msfsUrl.isEmpty() || coachScenarios_.empty()) {
      d.setTextColor(GxEPD_BLACK);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(24, 118);
      d.print(cfg_.msfsUrl.isEmpty() ? "MSFS PC URL Not Configured" : "Cannot Reach MSFS Companion PC");

      d.setFont(&FreeSans9pt7b);
      d.setCursor(24, 162);
      d.print("1. On your flight-sim PC, launch:");
      d.setFont(&FreeSansBold9pt7b);
      d.setCursor(44, 192);
      d.print("msfs-companion --lan");

      d.setFont(&FreeSans9pt7b);
      d.setCursor(24, 236);
      d.print("2. Press S3 -> Settings -> S4 Wi-Fi/Setup Portal");
      d.setCursor(24, 266);
      d.print("   and enter your PC URL (e.g. http://192.168.1.50:8765)");

      if (!cfg_.msfsUrl.isEmpty()) {
        d.setCursor(24, 316);
        d.print("Configured URL: " + cfg_.msfsUrl);
      }
      d.setCursor(24, 360);
      d.print("Press S2 to retry once msfs-companion --lan is running.");
    } else {
      int total = static_cast<int>(coachScenarios_.size());
      int visible = 7;
      int start = max(0, min(coachPickerCursor_ - 3, total - visible));
      int y = 64;
      for (int i = start; i < total && (i - start) < visible; ++i) {
        const auto& sc = coachScenarios_[i];
        bool sel = (i == coachPickerCursor_);
        if (sel) {
          d.fillRoundRect(14, y, 650, 52, 5, GxEPD_BLACK);
          d.setTextColor(GxEPD_WHITE);
        } else {
          d.drawRoundRect(14, y, 650, 52, 5, GxEPD_BLACK);
          d.setTextColor(GxEPD_BLACK);
        }
        d.setFont(&FreeSansBold9pt7b);
        d.setCursor(26, y + 23);
        d.printf("S%d  %s", sc.stageNum, truncateText(sc.shortTitle, 32).c_str());

        d.setFont(&FreeSans9pt7b);
        d.setCursor(26, y + 43);
        d.print(truncateText(sc.stageName, 36));

        // Mastery & Best Score badge on right
        String badge = sc.mastery;
        badge.toUpperCase();
        if (badge == "NOT_STARTED") badge = "NEW";
        if (sc.bestScore >= 0) badge += " " + String(sc.bestScore);
        d.setFont(&FreeSansBold9pt7b);
        d.setCursor(510, y + 32);
        d.print(truncateText(badge, 13));

        y += 58;
      }
    }

    drawLandscapeSoftkeys(d, "Start Drill", "Refresh", "Setup PC", "Back");
  } while (d.nextPage());
}

void TabletApp::pollLiveCoachActive(bool forceRedraw) {
  CoachLiveState st;
  CoachDrillResult res;
  if (!msfsCoach_.fetchState(cfg_.msfsUrl, st, res) || !st.reachable) {
    if (forceRedraw) {
      coachState_.reachable = false;
      drawLiveCoachActive(true);
    }
    return;
  }

  coachState_ = st;
  if (res.valid) coachResult_ = res;

  // If the drill completed automatically on the PC, jump straight to Debrief Scorecard!
  if (!st.active && res.valid && !res.runId.isEmpty()) {
    audio_.playChime(ChimeKind::COMPLETE);
    input_.setPttLed(online_ ? PttLedState::READY_DIM_GREEN : PttLedState::OFF);
    coachResultSynced_ = false;
    screen_ = AppScreen::LIVE_COACH_RESULT;
    drawLiveCoachResult(true);
    if (!coachMuted_) {
      speakCoachPhrase("Drill complete. Score " + String(res.overallScore) + " out of 100.");
    }
    return;
  }

  updateLiveCoachLedAndChime();
  // On ongoing live polls (forceRedraw == false), speak BEFORE E-Ink refresh so in-flight warnings
  // and axis corrections are immediate. On initial drill entry (forceRedraw == true), draw the
  // cockpit view first so the user sees the drill started right away, then speak the opening cue.
  if (!forceRedraw) {
    maybeSpeakCoachCue(st);
  }

  // Build compact state fingerprint so we avoid unnecessary E-Ink flickers
  String fp = st.severity + "|" + st.headline + "|" + st.collective + "|" +
              st.cyclicPitch + "|" + st.cyclicRoll + "|" + st.pedal + "|" +
              String(st.phaseIndex) + "|" + String(st.liveScoreEst) + "|" +
              String(static_cast<int>(st.elapsedS) / 3);
  for (size_t i = 0; i < min<size_t>(st.targets.size(), 4); ++i) {
    fp += "|" + st.targets[i].actual + st.targets[i].status;
  }

  if (forceRedraw || fp != lastCoachFingerprint_) {
    lastCoachFingerprint_ = fp;
    bool doFull = forceRedraw || (coachPartialCount_ >= 10);
    if (doFull) coachPartialCount_ = 0;
    else ++coachPartialCount_;
    drawLiveCoachActive(doFull);
  }

  if (forceRedraw) {
    maybeSpeakCoachCue(st);
  }
}

void TabletApp::updateLiveCoachLedAndChime() {
  const String& sev = coachState_.severity;
  if (sev == "warning") {
    input_.setPttLed(PttLedState::COACH_WARNING_RED);
    if (lastCoachSeverity_ != "warning" && !coachMuted_) {
      audio_.playChime(ChimeKind::WARNING);
    }
  } else if (sev == "caution") {
    input_.setPttLed(PttLedState::COACH_CAUTION_YELLOW);
  } else if (sev == "advisory") {
    input_.setPttLed(PttLedState::COACH_ADVISORY_CYAN);
  } else {
    input_.setPttLed(PttLedState::COACH_OK_GREEN);
  }
  lastCoachSeverity_ = sev;
}

void TabletApp::resetCoachSpeechState() {
  lastSpokenCoachText_ = "";
  lastSpokenCoachSev_ = "ok";
  lastSpokenPhaseIdx_ = -1;
  lastCoachSpeakMs_ = 0;
}

void TabletApp::maybeSpeakCoachCue(const CoachLiveState& st) {
  if (coachMuted_ || !audio_.isEnabled() || !online_) return;
  String phrase = st.spoken;
  phrase.trim();
  if (phrase.isEmpty()) {
    phrase = st.headline;
    phrase.trim();
  }
  if (phrase.isEmpty() || phrase == "STANDBY" || phrase == "SELECT A DRILL") return;

  uint32_t now = millis();
  uint32_t sinceLast = (lastCoachSpeakMs_ == 0) ? 999999UL : (now - lastCoachSpeakMs_);
  bool isSame = (phrase == lastSpokenCoachText_);
  bool phaseChanged = (st.phaseIndex != lastSpokenPhaseIdx_);
  bool shouldSpeak = false;

  if (st.severity == "warning") {
    // Immediate safety callout; repeat every 3.5s if warning persists
    shouldSpeak = (!isSame) || (sinceLast >= 3500);
  } else if (phaseChanged) {
    // Announce every new drill phase transition immediately
    shouldSpeak = true;
  } else if (st.severity == "caution" || st.severity == "advisory") {
    // Calm CFI cadence: announce new corrections after 1.6s, repeat persistent deviation after 4.8s
    shouldSpeak = (!isSame && sinceLast >= 1600) || (isSame && sinceLast >= 4800);
  } else {
    // Routine "ok" ("Hold steady" / "On profile"): confirm once when recovering from a correction
    shouldSpeak = (lastCoachSpeakMs_ == 0) || (lastSpokenCoachSev_ != "ok" && sinceLast >= 1800);
  }

  if (!shouldSpeak) return;

  speakCoachPhrase(phrase);
  lastSpokenCoachText_ = phrase;
  lastSpokenCoachSev_ = st.severity;
  lastSpokenPhaseIdx_ = st.phaseIndex;
  lastCoachSpeakMs_ = millis();
  lastCoachPollMs_ = lastCoachSpeakMs_;
}

void TabletApp::speakCoachPhrase(const String& text) {
  if (coachMuted_ || !audio_.isEnabled() || !online_ || text.isEmpty()) return;

  const uint8_t* pcmPtr = nullptr;
  size_t pcmBytes = 0;

  // 1. Check ESP32 PSRAM voice cache (0 ms playback!)
  for (auto& clip : coachVoiceCache_) {
    if (clip.text == text && clip.pcm != nullptr && clip.bytes >= 4) {
      clip.lastUsedMs = millis();
      pcmPtr = clip.pcm;
      pcmBytes = clip.bytes;
      DebugLog::logf("[COACH] Voice HIT (PSRAM): \"%s\" (%u B)", text.c_str(), static_cast<unsigned>(pcmBytes));
      break;
    }
  }

  // 2. Cache miss -> fetch 16 kHz mono PCM from cabri-bridge (disk-cached ~15 ms on LAN)
  if (pcmPtr == nullptr) {
    static constexpr size_t kMaxClipBytes = 160000; // 5.0 s @ 16 kHz 16-bit mono
    uint8_t* tmp = static_cast<uint8_t*>(ps_malloc(kMaxClipBytes));
    if (tmp == nullptr) return;

    uint32_t t0 = millis();
    size_t got = bridge_.fetchTtsPcm(cfg_, urlEncode(text), tmp, kMaxClipBytes);
    if (got < 4) {
      free(tmp);
      DebugLog::logf("[COACH] Voice fetch failed for \"%s\"", text.c_str());
      return;
    }
    DebugLog::logf("[COACH] Voice fetched \"%s\" (%u B in %lu ms)", text.c_str(),
                   static_cast<unsigned>(got), static_cast<unsigned long>(millis() - t0));

    uint8_t* exact = static_cast<uint8_t*>(ps_malloc(got));
    if (exact != nullptr) {
      memcpy(exact, tmp, got);
      free(tmp);
      // Evict least-recently-used clip if cache is full (24 clips ~= 1.2 MB of 8 MB PSRAM)
      if (coachVoiceCache_.size() >= 24) {
        size_t lruIdx = 0;
        for (size_t i = 1; i < coachVoiceCache_.size(); ++i) {
          if (coachVoiceCache_[i].lastUsedMs < coachVoiceCache_[lruIdx].lastUsedMs) {
            lruIdx = i;
          }
        }
        if (coachVoiceCache_[lruIdx].pcm != nullptr) {
          free(coachVoiceCache_[lruIdx].pcm);
        }
        coachVoiceCache_.erase(coachVoiceCache_.begin() + static_cast<ptrdiff_t>(lruIdx));
      }
      CoachVoiceClip clip;
      clip.text = text;
      clip.pcm = exact;
      clip.bytes = got;
      clip.lastUsedMs = millis();
      coachVoiceCache_.push_back(clip);
      pcmPtr = exact;
      pcmBytes = got;
    } else {
      // Fallback: play from tmp without caching
      audio_.playPcm16Mono(reinterpret_cast<const int16_t*>(tmp), got / 2);
      free(tmp);
      return;
    }
  }

  // Stream in 64 ms chunks so buttons (Finish / Abort / Mute) stay responsive mid-sentence
  audio_.beginPcmStream();
  const int16_t* samples = reinterpret_cast<const int16_t*>(pcmPtr);
  size_t totalSamples = pcmBytes / 2;
  size_t off = 0;
  while (off < totalSamples) {
    size_t n = min<size_t>(1024, totalSamples - off);
    audio_.writePcmStreamChunk(samples + off, n);
    off += n;
    input_.poll();
  }
  audio_.endPcmStream();
}

void TabletApp::drawLiveCoachActive(bool forceFull) {
  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  if (forceFull) {
    d.setFullWindow();
    display_.resetPartialCounter();
  } else {
    d.setPartialWindow(0, 0, 800, 480);
  }

  d.firstPage();
  do {
    d.fillScreen(GxEPD_WHITE);

    // 1. Top Status Bar (Scenario + Phase + Live Score + Elapsed)
    d.fillRect(0, 0, 676, 44, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(12, 27);
    String title = coachState_.scenarioTitle.isEmpty() ? String("LIVE COACH") : coachState_.scenarioTitle;
    d.print(truncateText(title, 28));

    int mins = static_cast<int>(coachState_.elapsedS) / 60;
    int secs = static_cast<int>(coachState_.elapsedS) % 60;
    d.setCursor(382, 27);
    d.printf("P%d/%d  %02d:%02d", coachState_.phaseIndex + 1, max(1, coachState_.phaseTotal), mins, secs);

    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(562, 30);
    d.printf("EST %d", coachState_.liveScoreEst);

    // Phase label + progress bar
    d.setTextColor(GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(14, 68);
    d.print(truncateText(coachState_.phaseLabel.isEmpty() ? coachState_.stageName : coachState_.phaseLabel, 34));
    d.drawRect(370, 52, 294, 18, GxEPD_BLACK);
    int fillW = constrain(static_cast<int>(290.0f * (coachState_.phaseProgressPct / 100.0f)), 0, 290);
    d.fillRect(372, 54, fillW, 14, GxEPD_BLACK);

    // 2. Giant Primary Cue Banner
    bool invertBanner = (coachState_.severity == "warning" || coachState_.severity == "caution");
    if (invertBanner) {
      d.fillRoundRect(12, 80, 654, 96, 8, GxEPD_BLACK);
      d.setTextColor(GxEPD_WHITE);
    } else {
      d.drawRoundRect(12, 80, 654, 96, 8, GxEPD_BLACK);
      d.drawRoundRect(14, 82, 650, 92, 6, GxEPD_BLACK);
      d.setTextColor(GxEPD_BLACK);
    }
    d.setFont(&FreeSansBold18pt7b);
    d.setCursor(26, 124);
    String head = coachState_.headline;
    head.toUpperCase();
    d.print(truncateText(head, 24));

    d.setFont(&FreeSans9pt7b);
    d.setCursor(26, 158);
    d.print(truncateText(coachState_.detail, 58));

    // 3. Three-Column 4-Axis Avionics Flight Director
    d.setTextColor(GxEPD_BLACK);
    const int boxY = 188;
    const int boxH = 178;

    // -- COLLECTIVE (Left: x=12..216) --
    d.drawRoundRect(12, boxY, 204, boxH, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(46, boxY + 24);
    d.print("COLLECTIVE");
    d.drawFastHLine(24, boxY + 32, 180, GxEPD_BLACK);
    if (coachState_.collective == "up") {
      drawFilledArrowUp(d, 114, boxY + 92, 34);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(86, boxY + 162);
      d.print("RAISE");
    } else if (coachState_.collective == "down") {
      drawFilledArrowDown(d, 114, boxY + 92, 34);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(76, boxY + 162);
      d.print("LOWER");
    } else {
      d.drawCircle(114, boxY + 94, 24, GxEPD_BLACK);
      d.fillCircle(114, boxY + 94, 8, GxEPD_BLACK);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(80, boxY + 162);
      d.print("HOLD");
    }

    // -- CYCLIC 2D (Center: x=228..452) --
    d.drawRoundRect(228, boxY, 224, boxH, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(304, boxY + 24);
    d.print("CYCLIC");
    d.drawFastHLine(240, boxY + 32, 200, GxEPD_BLACK);
    const int cx = 340;
    const int cy = boxY + 96;
    d.drawCircle(cx, cy, 42, GxEPD_BLACK);
    d.drawFastHLine(cx - 46, cy, 92, GxEPD_BLACK);
    d.drawFastVLine(cx, cy - 46, 92, GxEPD_BLACK);
    int dx = (coachState_.cyclicRoll == "right") ? 26 : (coachState_.cyclicRoll == "left" ? -26 : 0);
    int dy = (coachState_.cyclicPitch == "forward") ? -26 : (coachState_.cyclicPitch == "aft" ? 26 : 0);
    if (dx == 0 && dy == 0) {
      d.fillCircle(cx, cy, 10, GxEPD_BLACK);
    } else {
      d.drawLine(cx, cy, cx + dx, cy + dy, GxEPD_BLACK);
      d.drawLine(cx + 1, cy, cx + dx + 1, cy + dy, GxEPD_BLACK);
      d.fillCircle(cx + dx, cy + dy, 12, GxEPD_BLACK);
    }
    String cycLbl = "";
    if (coachState_.cyclicPitch == "forward") cycLbl += "FWD ";
    else if (coachState_.cyclicPitch == "aft") cycLbl += "AFT ";
    if (coachState_.cyclicRoll == "left") cycLbl += "LEFT";
    else if (coachState_.cyclicRoll == "right") cycLbl += "RIGHT";
    if (cycLbl.isEmpty()) cycLbl = "CENTER";
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(286, boxY + 162);
    d.print(cycLbl);

    // -- PEDALS (Right: x=464..666) --
    d.drawRoundRect(464, boxY, 202, boxH, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(522, boxY + 24);
    d.print("PEDALS");
    d.drawFastHLine(476, boxY + 32, 178, GxEPD_BLACK);
    if (coachState_.pedal == "left") {
      drawFilledArrowLeft(d, 565, boxY + 94, 34);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(514, boxY + 162);
      d.print("L PEDAL");
    } else if (coachState_.pedal == "right") {
      drawFilledArrowRight(d, 565, boxY + 94, 34);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(512, boxY + 162);
      d.print("R PEDAL");
    } else {
      d.drawCircle(565, boxY + 94, 24, GxEPD_BLACK);
      d.fillCircle(565, boxY + 94, 8, GxEPD_BLACK);
      d.setFont(&FreeSansBold12pt7b);
      d.setCursor(532, boxY + 162);
      d.print("HOLD");
    }

    // 4. Bottom Live Targets Strip (up to 4 cards)
    int tCount = min<int>(static_cast<int>(coachState_.targets.size()), 4);
    int cardY = 378;
    int cardH = 90;
    if (tCount > 0) {
      int cardW = (654 - (tCount - 1) * 10) / tCount;
      for (int i = 0; i < tCount; ++i) {
        const auto& t = coachState_.targets[i];
        int x = 12 + i * (cardW + 10);
        bool alert = (t.status == "warning" || t.status == "caution");
        if (alert) {
          d.fillRoundRect(x, cardY, cardW, cardH, 6, GxEPD_BLACK);
          d.setTextColor(GxEPD_WHITE);
        } else {
          d.drawRoundRect(x, cardY, cardW, cardH, 6, GxEPD_BLACK);
          d.setTextColor(GxEPD_BLACK);
        }
        d.setFont(&FreeSansBold9pt7b);
        d.setCursor(x + 10, cardY + 22);
        d.print(truncateText(t.label, 12));

        d.setFont(&FreeSansBold12pt7b);
        d.setCursor(x + 10, cardY + 54);
        d.print(truncateText(t.actual, 11));

        d.setFont(&FreeSans9pt7b);
        d.setCursor(x + 10, cardY + 78);
        d.print("Tgt: " + truncateText(t.target, 10));
      }
    } else {
      d.drawRoundRect(12, cardY, 654, cardH, 6, GxEPD_BLACK);
      d.setTextColor(GxEPD_BLACK);
      d.setFont(&FreeSans9pt7b);
      d.setCursor(24, cardY + 52);
      d.print(coachState_.reachable ? "Waiting for SimConnect telemetry..."
                                    : "PC unreachable - check Wi-Fi & msfs-companion --lan");
    }

    drawLandscapeSoftkeys(d, "Finish", "Abort", coachMuted_ ? "Unmute" : "Mute", "Clean");
  } while (d.nextPage());
}

void TabletApp::drawLiveCoachResult(bool forceFull) {
  currentFrameIsLandscape_ = true;
  auto& d = display_.raw();
  d.setRotation(0);
  if (forceFull || display_.shouldForceFull()) {
    d.setFullWindow();
    display_.resetPartialCounter();
  } else {
    d.setPartialWindow(0, 0, 800, 480);
    display_.notePartialRefresh();
  }

  d.firstPage();
  do {
    d.fillScreen(GxEPD_WHITE);
    d.fillRect(0, 0, 676, 54, GxEPD_BLACK);
    d.setTextColor(GxEPD_WHITE);
    d.setFont(&FreeSansBold12pt7b);
    d.setCursor(16, 35);
    d.print("LIVE COACH DEBRIEF: " + truncateText(coachResult_.scenarioTitle, 24));

    // Big Score Box
    d.setTextColor(GxEPD_BLACK);
    d.drawRoundRect(16, 68, 190, 130, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold24pt7b);
    d.setCursor(54, 132);
    d.printf("%d", coachResult_.overallScore);
    d.setFont(&FreeSansBold12pt7b);
    String outUpper = coachResult_.outcome;
    outUpper.toUpperCase();
    d.setCursor(38, 178);
    d.print(truncateText(outUpper, 11));

    // Criteria list on right
    d.drawRoundRect(220, 68, 444, 186, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(234, 92);
    d.print("5-CRITERION FLIGHT SCORECARD");
    d.drawFastHLine(232, 98, 420, GxEPD_BLACK);
    int cy = 122;
    d.setFont(&FreeSans9pt7b);
    for (size_t i = 0; i < min<size_t>(coachResult_.criteriaLines.size(), 5); ++i) {
      d.setCursor(236, cy);
      d.print(truncateText(coachResult_.criteriaLines[i], 38));
      cy += 26;
    }

    // Sync badge under score box
    d.drawRoundRect(16, 210, 190, 44, 6, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(32, 238);
    d.print(coachResultSynced_ ? "SYNCED TO BRIDGE" : "S1 TO SYNC LOG");

    // Weak points & summary
    d.drawRoundRect(16, 268, 648, 196, 8, GxEPD_BLACK);
    d.setFont(&FreeSansBold9pt7b);
    d.setCursor(30, 294);
    d.print("INSTRUCTOR NOTES & WEAK SPOTS");
    d.drawFastHLine(28, 300, 624, GxEPD_BLACK);
    d.setFont(&FreeSans9pt7b);
    int wy = 326;
    if (!coachResult_.summary.isEmpty()) {
      d.setCursor(30, wy);
      d.print(truncateText(coachResult_.summary, 58));
      wy += 28;
    }
    for (size_t i = 0; i < min<size_t>(coachResult_.weakPoints.size(), 4); ++i) {
      d.setCursor(30, wy);
      d.print("- " + truncateText(coachResult_.weakPoints[i], 56));
      wy += 26;
    }

    drawLandscapeSoftkeys(d, "Sync Log", "Retry", "Drills", "Back");
  } while (d.nextPage());
}
