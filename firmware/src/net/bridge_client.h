#pragma once

#include <Arduino.h>
#include <ArduinoJson.h>
#include <functional>

#include "app_config.h"
#include "hw/audio_engine.h"

struct ScreenFrameResult {
  bool ok = false;
  bool is4Gray = false;
  String orientation = "portrait";
  int totalPages = 1;
  String audioId = "";
  const uint8_t* data = nullptr;
  size_t len = 0;
  int httpCode = 0;
};

struct PttUploadResult {
  bool ok = false;
  String replyId;
  int pages = 1;
  String audioId;
  String summary;
  int httpCode = 0;
};

class BridgeClient {
 public:
  bool begin();

  // Fetch packed 1bit (48,000 B) or 4gray (96,000 B) frame into PSRAM buffer
  ScreenFrameResult fetchScreen(const TabletConfig& cfg, const String& screenId,
                                const String& queryParams);

  // JSON REST helpers against cabri-bridge (adds Bearer token & X-Profile-Id automatically)
  bool getJson(const TabletConfig& cfg, const String& path, JsonDocument& doc, int* outCode = nullptr);
  bool postJson(const TabletConfig& cfg, const String& path, const String& jsonBody,
                JsonDocument& doc, int* outCode = nullptr);

  // Upload 16 kHz mono WAV recorded in PSRAM to POST /api/v1/voice/ptt
  PttUploadResult uploadPttWav(const TabletConfig& cfg, const uint8_t* wavData, size_t wavLen,
                               const String& mode, int flightIndex = -1, const String& drillId = "",
                               const String& freqId = "");

  // Stream GET /api/v1/audio/{audio_id} straight into MAX98357A speaker (cancellable!)
  bool streamAudioToSpeaker(const TabletConfig& cfg, const String& audioId,
                            AudioEngine& audio, std::function<bool()> shouldCancel);

  // LittleFS Offline Flight-Bag bundle management (/offline/ & /queue/pending_sync.json)
  bool syncOfflineBundle(const TabletConfig& cfg, std::function<void(const String&)> progressCb = nullptr);
  bool loadOfflineFrame(const String& assetName, ScreenFrameResult& out, bool is4Gray = false);
  bool loadOfflineJson(const String& assetName, JsonDocument& doc);
  bool hasOfflineBundle() const;

  void queueOfflineAction(const String& kind, const String& payloadJson);
  int flushOfflineQueue(const TabletConfig& cfg);

 private:
  uint8_t* frameBuf_ = nullptr; // 96,000 B in 8 MB OPI PSRAM
  bool fsReady_ = false;
};
