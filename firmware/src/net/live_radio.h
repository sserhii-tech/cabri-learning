#pragma once

#include <Arduino.h>
#include <WebSocketsClient.h>
#include <functional>

#include "app_config.h"
#include "hw/audio_engine.h"

struct LiveTurnResult {
  bool ok = false;
  bool audioPlayed = false;
  bool drillComplete = false;
  String replyId;
  int pages = 1;
  String transcript;
  String errorMessage;
};

class LiveRadioClient {
 public:
  // Connect (or reuse existing open session if mode/drillId/profile match).
  // Returns true once bridge sends {"type":"ready"}.
  bool ensureConnected(const TabletConfig& cfg, const String& mode, const String& drillId = "",
                       uint32_t timeoutMs = 4500, const String& freqId = "",
                       const String& baseUrlOverride = "");
  void disconnect();
  void loop();

  bool isReady() const { return connected_ && ready_; }
  const String& sessionKey() const { return sessionKey_; }

  bool sendTune(const String& freqId);
  bool startPttTurn();
  bool sendPcmChunk(const int16_t* samples, size_t sampleCount);
  LiveTurnResult finishTurnAndPlay(AudioEngine& audio,
                                   std::function<bool()> shouldCancel = nullptr,
                                   uint32_t maxWaitMs = 25000);
  LiveTurnResult finishDrillAndPlay(AudioEngine& audio,
                                    std::function<bool()> shouldCancel = nullptr,
                                    uint32_t maxWaitMs = 25000);

 private:
  LiveTurnResult sendControlAndPlay(const String& jsonCtrl, AudioEngine& audio,
                                    std::function<bool()> shouldCancel, uint32_t maxWaitMs);
  void onWsEvent(WStype_t type, uint8_t* payload, size_t length);
  static bool parseBridgeUrl(const String& bridgeUrl, bool& outSsl, String& outHost, uint16_t& outPort,
                             String& outBasePath);

  WebSocketsClient ws_;
  bool active_ = false;
  bool connected_ = false;
  bool ready_ = false;
  String sessionKey_;
  String extraHeaders_;
  uint32_t lastPingMs_ = 0;

  // Per-turn streaming playback state
  AudioEngine* activeAudio_ = nullptr;
  bool streamStarted_ = false;
  bool turnComplete_ = false;
  bool turnError_ = false;
  uint32_t lastAudioRxMs_ = 0;
  LiveTurnResult curResult_;
};
