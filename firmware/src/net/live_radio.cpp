#include "net/live_radio.h"

#include <ArduinoJson.h>

#include "net/debug_server.h"

bool LiveRadioClient::parseBridgeUrl(const String& bridgeUrl, bool& outSsl, String& outHost,
                                     uint16_t& outPort, String& outBasePath) {
  String s = bridgeUrl;
  s.trim();
  while (s.endsWith("/")) s.remove(s.length() - 1);

  if (s.startsWith("https://")) {
    outSsl = true;
    outPort = 443;
    s = s.substring(8);
  } else if (s.startsWith("http://")) {
    outSsl = false;
    outPort = 80;
    s = s.substring(7);
  } else {
    return false;
  }

  int slashIdx = s.indexOf('/');
  String hostPort = (slashIdx >= 0) ? s.substring(0, slashIdx) : s;
  outBasePath = (slashIdx >= 0) ? s.substring(slashIdx) : "";

  int colonIdx = hostPort.lastIndexOf(':');
  if (colonIdx > 0) {
    outHost = hostPort.substring(0, colonIdx);
    int p = hostPort.substring(colonIdx + 1).toInt();
    if (p > 0 && p <= 65535) outPort = static_cast<uint16_t>(p);
  } else {
    outHost = hostPort;
  }
  return !outHost.isEmpty();
}

bool LiveRadioClient::ensureConnected(const TabletConfig& cfg, const String& mode,
                                      const String& drillId, uint32_t timeoutMs, const String& freqId,
                                      const String& baseUrlOverride) {
  const String& baseUrl = baseUrlOverride.isEmpty() ? cfg.bridgeUrl : baseUrlOverride;
  String key = baseUrl + "|" + cfg.profileId + "|" + mode + "|" + drillId;
  if (active_ && connected_ && ready_ && sessionKey_ == key) {
    if (!freqId.isEmpty()) {
      sendTune(freqId);
    }
    return true;
  }

  disconnect();

  bool useSsl = false;
  String host;
  uint16_t port = 80;
  String basePath;
  if (!parseBridgeUrl(baseUrl, useSsl, host, port, basePath)) {
    return false;
  }

  String path = basePath + "/api/v1/voice/live?mode=" + mode;
  if (!drillId.isEmpty()) path += "&drill_id=" + drillId;
  if (!freqId.isEmpty()) path += "&freq=" + freqId;
  if (!cfg.profileId.isEmpty()) path += "&profile=" + cfg.profileId;

  extraHeaders_ = "";
  if (!cfg.deviceToken.isEmpty()) {
    extraHeaders_ += "Authorization: Bearer " + cfg.deviceToken;
  }
  if (!cfg.profileId.isEmpty()) {
    if (!extraHeaders_.isEmpty()) extraHeaders_ += "\r\n";
    extraHeaders_ += "X-Profile-Id: " + cfg.profileId;
  }

  connected_ = false;
  ready_ = false;
  turnError_ = false;
  sessionKey_ = key;
  active_ = true;

  ws_.onEvent([this](WStype_t t, uint8_t* p, size_t l) { onWsEvent(t, p, l); });
  ws_.setReconnectInterval(200); // NOTE: WebSocketsClient skips connect while millis() < reconnectInterval!

  if (useSsl) {
    ws_.beginSSL(host.c_str(), port, path.c_str(), "", "");
  } else {
    ws_.begin(host.c_str(), port, path.c_str(), "");
  }
  if (!extraHeaders_.isEmpty()) {
    ws_.setExtraHeaders(extraHeaders_.c_str());
  }

  uint32_t t0 = millis();
  while ((millis() - t0) < timeoutMs && active_ && !ready_ && !turnError_) {
    ws_.loop();
    delay(5);
  }

  if (!ready_) {
    DebugLog::logf("[LIVE] WS connect failed/timeout after %lu ms (%s:%u, conn=%d err=%d)",
                   static_cast<unsigned long>(millis() - t0), host.c_str(), port,
                   connected_ ? 1 : 0, turnError_ ? 1 : 0);
    disconnect();
    return false;
  }

  lastPingMs_ = millis();
  DebugLog::logf("[LIVE] WS ready in %lu ms (mode=%s drill=%s)",
                 static_cast<unsigned long>(millis() - t0), mode.c_str(), drillId.c_str());
  return true;
}

void LiveRadioClient::disconnect() {
  if (active_) {
    ws_.disconnect();
  }
  active_ = false;
  connected_ = false;
  ready_ = false;
  sessionKey_ = "";
  activeAudio_ = nullptr;
  streamStarted_ = false;
}

void LiveRadioClient::loop() {
  if (!active_) return;
  ws_.loop();
  if (connected_ && ready_ && (millis() - lastPingMs_) > 20000) {
    lastPingMs_ = millis();
    String ping = "{\"type\":\"ping\"}";
    ws_.sendTXT(ping);
  }
}

bool LiveRadioClient::sendTune(const String& freqId) {
  if (!isReady() || freqId.isEmpty()) return false;
  String msg = "{\"type\":\"tune\",\"freq\":\"" + freqId + "\"}";
  bool sent = ws_.sendTXT(msg);
  ws_.loop();
  DebugLog::logf("[LIVE] COM1 tuned -> %s (sent=%d)", freqId.c_str(), sent ? 1 : 0);
  return sent;
}

bool LiveRadioClient::startPttTurn() {
  if (!isReady()) return false;
  String msg = "{\"type\":\"ptt_start\"}";
  bool sent = ws_.sendTXT(msg);
  ws_.loop();
  return sent;
}

bool LiveRadioClient::sendPcmChunk(const int16_t* samples, size_t sampleCount) {
  if (!isReady() || samples == nullptr || sampleCount == 0) return false;
  bool ok = ws_.sendBIN(reinterpret_cast<const uint8_t*>(samples), sampleCount * sizeof(int16_t));
  ws_.loop();
  return ok;
}

LiveTurnResult LiveRadioClient::finishTurnAndPlay(AudioEngine& audio,
                                                  std::function<bool()> shouldCancel,
                                                  uint32_t maxWaitMs) {
  return sendControlAndPlay("{\"type\":\"ptt_end\"}", audio, std::move(shouldCancel), maxWaitMs);
}

LiveTurnResult LiveRadioClient::finishDrillAndPlay(AudioEngine& audio,
                                                   std::function<bool()> shouldCancel,
                                                   uint32_t maxWaitMs) {
  return sendControlAndPlay("{\"type\":\"finish_drill\"}", audio, std::move(shouldCancel), maxWaitMs);
}

LiveTurnResult LiveRadioClient::sendControlAndPlay(const String& jsonCtrl, AudioEngine& audio,
                                                   std::function<bool()> shouldCancel,
                                                   uint32_t maxWaitMs) {
  curResult_ = LiveTurnResult{};
  if (!isReady()) {
    curResult_.errorMessage = "WS not connected";
    return curResult_;
  }

  activeAudio_ = &audio;
  streamStarted_ = false;
  turnComplete_ = false;
  turnError_ = false;
  lastAudioRxMs_ = millis();

  String msg = jsonCtrl;
  if (!ws_.sendTXT(msg)) {
    activeAudio_ = nullptr;
    curResult_.errorMessage = "Failed to send WS control";
    return curResult_;
  }

  uint32_t t0 = millis();
  while (active_ && connected_ && !turnComplete_ && !turnError_ && (millis() - t0) < maxWaitMs) {
    ws_.loop();
    if (shouldCancel && shouldCancel()) {
      DebugLog::logf("[LIVE] Playback cancelled by user button");
      break;
    }
    delay(2);
  }

  if (streamStarted_) {
    audio.endPcmStream();
    streamStarted_ = false;
  }
  activeAudio_ = nullptr;

  if (turnComplete_ && !turnError_) {
    curResult_.ok = true;
  } else if (curResult_.errorMessage.isEmpty()) {
    curResult_.errorMessage = connected_ ? "Live turn timeout" : "WS disconnected";
  }
  return curResult_;
}

void LiveRadioClient::onWsEvent(WStype_t type, uint8_t* payload, size_t length) {
  switch (type) {
    case WStype_CONNECTED:
      connected_ = true;
      DebugLog::logf("[LIVE] WS TCP/TLS connected (awaiting ready...)");
      break;

    case WStype_DISCONNECTED:
      DebugLog::logf("[LIVE] WS disconnected: %.*s", static_cast<int>(length),
                     payload ? reinterpret_cast<const char*>(payload) : "");
      connected_ = false;
      ready_ = false;
      turnError_ = true;
      break;

    case WStype_ERROR:
      DebugLog::logf("[LIVE] WS error: %.*s", static_cast<int>(length),
                     payload ? reinterpret_cast<const char*>(payload) : "");
      turnError_ = true;
      break;

    case WStype_BIN:
      if (activeAudio_ != nullptr && payload != nullptr && length >= 2) {
        if (!streamStarted_) {
          activeAudio_->beginPcmStream();
          streamStarted_ = true;
          curResult_.audioPlayed = true;
        }
        activeAudio_->writePcmStreamChunk(reinterpret_cast<const int16_t*>(payload), length / 2);
        lastAudioRxMs_ = millis();
      }
      break;

    case WStype_TEXT: {
      if (payload == nullptr || length == 0) break;
      JsonDocument doc;
      if (deserializeJson(doc, payload, length) != DeserializationError::Ok) break;
      String mtype = doc["type"] | "";
      if (mtype == "ready") {
        ready_ = true;
      } else if (mtype == "turn_complete") {
        curResult_.replyId = doc["reply_id"] | "";
        curResult_.pages = max(1, static_cast<int>(doc["pages"] | 1));
        curResult_.transcript = doc["transcript"] | "";
        curResult_.drillComplete = doc["drill_complete"] | false;
        turnComplete_ = true;
      } else if (mtype == "error") {
        curResult_.errorMessage = doc["message"] | "Live voice error";
        turnError_ = true;
      }
      break;
    }

    default:
      break;
  }
}
