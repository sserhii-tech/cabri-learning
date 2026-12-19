#pragma once

#include <Arduino.h>
#include <vector>

#include "app_config.h"
#include "hw/audio_engine.h"
#include "hw/display_driver.h"
#include "hw/input_manager.h"
#include "net/bridge_client.h"
#include "net/debug_server.h"
#include "net/live_radio.h"
#include "net/msfs_coach.h"
#include "net/wifi_portal.h"

enum class AppScreen {
  HOME,
  LESSON,
  QUIZ_Q,
  QUIZ_E,
  COMMS,
  RT_DRILL,
  EHLE_ATIS,
  SIM_PRACTICE,
  LIVE_COACH_PICKER,
  LIVE_COACH_ACTIVE,
  LIVE_COACH_RESULT,
  MISSION,
  MSFS_DEBRIEF,
  KNEEPAD,
  CHECKLIST,
  EHLE_CIRCUIT,
  CABRI_LIMITS,
  CABRI_FLOWS,
  WEAK_SPOTS,
  PROGRESS,
  SETTINGS,
  PTT_REPLY,
  PORTAL,
  BIRTHDAY,
};

struct QuizMetaQuestion {
  int id = 1;
  String correct = "A";
  String conceptName;
};

struct OfflineChecklist {
  String id;
  String title;
  std::vector<String> challenges;
  std::vector<String> responses;
  std::vector<bool> checked;
};

struct CoachVoiceClip {
  String text;
  uint8_t* pcm = nullptr;
  size_t bytes = 0;
  uint32_t lastUsedMs = 0;
};

class TabletApp {
 public:
  void begin();
  void loop();

 private:
  void handleEvent(const InputEvent& ev);
  void handlePttPress();
  void handlePttDebrief(int flightIndex);
  void handleRtGrade();

  void navigateTo(AppScreen next, bool forceFull = false);
  void renderCurrentScreen(bool forceFull = false);
  void enterDeepSleep(const String& reason);

  // Bridge screen fetching helper (appends orientation, battery, online, profile, etc.)
  bool fetchAndDrawBridgeScreen(const String& screenId, const String& extraQuery = "",
                                const String& offlineFallbackAsset = "",
                                bool offlineIs4Gray = false, bool forceFull = false);
  String commonQuery(int cursor = -1) const;
  static String urlEncode(const String& s);

  // Feature helpers
  void startLesson(bool forceRefresh = false);
  void completeLesson();
  void startQuiz();
  void submitQuizAnswer(const String& choice);
  void playQuizExplanationAudio();
  void finishQuizAndSubmit();
  void playAtisAudio();
  void playRtExampleAudio();
  void cycleProfile();
  void adjustVolume(int newVolPct);
  void syncOfflinePack();
  void enterSetupPortal();
  void exitSetupPortal();
  void startDebugServer();
  void showBirthdaySurprise(bool playMelody = true);
  void playBirthdayCelebration();
  void armBirthdayGiftAndSleep();
  static const char* screenName(AppScreen s);

  // Offline native fallback renderers (so tablet works 100% without Wi-Fi)
  void drawOfflineHome();
  void drawOfflineKneepad();
  void loadOfflineChecklists();
  void drawOfflineChecklist();

  // Native E-Ink MSFS Live Coach screens (:8765)
  void openLiveCoachPicker();
  void pollLiveCoachActive(bool forceRedraw = false);
  void drawLiveCoachPicker(bool forceFull = false);
  void drawLiveCoachActive(bool forceFull = false);
  void drawLiveCoachResult(bool forceFull = false);
  void updateLiveCoachLedAndChime();
  void resetCoachSpeechState();
  void maybeSpeakCoachCue(const CoachLiveState& st);
  void speakCoachPhrase(const String& text);

  static constexpr uint32_t IDLE_SLEEP_TIMEOUT_MS = 180000; // 3 minutes
  static constexpr uint32_t LIVE_COACH_POLL_MS = 850;
  static constexpr int NUM_CHECKLISTS = 8;
  static constexpr int NUM_MISSIONS = 9;
  static constexpr int NUM_RT_DRILLS = 11;
  static constexpr int NUM_RT_FREQS = 5;

  TabletConfig cfg_;
  ConfigStore store_;
  DisplayDriver display_;
  InputManager input_;
  AudioEngine audio_;
  WifiPortal wifi_;
  BridgeClient bridge_;
  LiveRadioClient liveRadio_;
  MsfsCoachClient msfsCoach_;
  DebugServer debugServer_;

  AppScreen screen_ = AppScreen::HOME;
  AppScreen prevScreen_ = AppScreen::HOME;
  bool online_ = false;
  bool currentFrameIsLandscape_ = false;
  bool pendingArmGiftSleep_ = false;
  uint32_t lastActivityMs_ = 0;
  uint32_t lastLiveWarmAttemptMs_ = 0;

  // Navigation cursors & paging
  int homeCursor_ = 0;       // 0..6
  int commsCursor_ = 0;      // 0..2
  int simCursor_ = 0;        // 0..2
  int kneepadCursor_ = 0;    // 0..4
  int page_ = 0;
  int totalPages_ = 1;
  int currentLessonDay_ = 1;
  int rtDrillIdx_ = 0;
  int rtFreqIdx_ = 1; // 0=ATIS, 1=DEL, 2=TWR, 3=INFO, 4=GRD
  bool lessonIsOffline_ = false;
  bool progressForceRefresh_ = false;

  // Quiz state
  String quizId_;
  String quizTopic_;
  bool quizIsOffline_ = false;
  int quizIndex_ = 0;
  int quizCursor_ = 0; // 0..3 (A..D)
  String quizChosen_ = "A";
  int quizScore_ = 0;
  std::vector<QuizMetaQuestion> quizQuestions_;
  std::vector<String> quizAnswers_;
  std::vector<String> quizMissed_;

  // Checklist state
  int checklistIdx_ = 0;
  int checklistItemCursor_ = 0;
  int checklistItemCount_ = 8;
  std::vector<OfflineChecklist> offlineChecklists_;

  // PTT Reply state
  String pttReplyId_;
  String pttAudioId_;
  int pttPage_ = 0;
  int pttTotalPages_ = 1;
  bool pttIsRt_ = false;
  bool pttDrillComplete_ = false;

  // MSFS Live Coach state
  std::vector<CoachScenario> coachScenarios_;
  int coachPickerCursor_ = 0;
  String activeCoachScenarioId_;
  CoachLiveState coachState_;
  CoachDrillResult coachResult_;
  String lastCoachSeverity_ = "ok";
  String lastCoachFingerprint_;
  uint32_t lastCoachPollMs_ = 0;
  uint32_t coachDrillStartedMs_ = 0;
  int coachPartialCount_ = 0;
  bool coachMuted_ = false;
  bool coachResultSynced_ = false;
  bool coachWarmTriggered_ = false;
  String lastSpokenCoachText_;
  String lastSpokenCoachSev_ = "ok";
  int lastSpokenPhaseIdx_ = -1;
  uint32_t lastCoachSpeakMs_ = 0;
  std::vector<CoachVoiceClip> coachVoiceCache_;
};
