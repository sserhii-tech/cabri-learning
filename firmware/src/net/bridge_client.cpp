#include "bridge_client.h"

#include <LittleFS.h>

#include "hw/display_driver.h"
#include "net/debug_server.h"

namespace {
void attachBridgeHeaders(HTTPClient& http, const TabletConfig& cfg) {
  if (!cfg.deviceToken.isEmpty()) {
    http.addHeader("Authorization", "Bearer " + cfg.deviceToken);
  }
  if (!cfg.profileId.isEmpty()) {
    http.addHeader("X-Profile-Id", cfg.profileId);
  }
}
} // namespace

bool BridgeClient::begin() {
  if (frameBuf_ == nullptr) {
    frameBuf_ = static_cast<uint8_t*>(ps_malloc(DisplayDriver::FRAME_4GRAY_BYTES));
  }
  tlsClient_.setInsecure();
  http_.setReuse(true);
  fsReady_ = LittleFS.begin(true);
  if (fsReady_) {
    LittleFS.mkdir("/offline");
    LittleFS.mkdir("/queue");
  }
  return frameBuf_ != nullptr;
}

void BridgeClient::resetConnection() {
  http_.setReuse(false);
  http_.end();
  plainClient_.stop();
  tlsClient_.stop();
}

String BridgeClient::activeBaseUrl(const TabletConfig& cfg) const {
  if (!activeBaseUrl_.isEmpty()) return activeBaseUrl_;
  return cfg.bridgeUrl;
}

void BridgeClient::probeFastEndpoint(const TabletConfig& cfg) {
  resetConnection();
  activeBaseUrl_ = cfg.bridgeUrl;
  usingLan_ = false;
  String lan = cfg.bridgeLanUrl;
  lan.trim();
  while (lan.endsWith("/")) lan.remove(lan.length() - 1);
  if (lan.isEmpty()) return;

  WiFiClient probeClient;
  HTTPClient probeHttp;
  probeClient.setTimeout(1);
  probeHttp.setConnectTimeout(600);
  probeHttp.setTimeout(600);
  probeHttp.setReuse(false);
  uint32_t t0 = millis();
  if (probeHttp.begin(probeClient, lan + "/")) {
    int code = probeHttp.GET();
    probeHttp.end();
    if (code == 200) {
      activeBaseUrl_ = lan;
      usingLan_ = true;
      DebugLog::logf("[NET] Fast LAN bridge active (%s, %lu ms)",
                     activeBaseUrl_.c_str(), static_cast<unsigned long>(millis() - t0));
      return;
    }
  }
  DebugLog::logf("[NET] LAN bridge unreachable (%s); using remote HTTPS", lan.c_str());
}

bool BridgeClient::openRequest(const TabletConfig& cfg, const String& path, uint16_t timeoutMs,
                               bool collectEpdHeaders) {
  String base = activeBaseUrl(cfg);
  if (base.isEmpty()) return false;
  String url = base + path;

  http_.setReuse(true);
  http_.setTimeout(timeoutMs);
  if (collectEpdHeaders) {
    const char* hdrKeys[] = {"X-Pixel-Format", "X-Orientation", "X-Total-Pages", "X-Audio-Id"};
    http_.collectHeaders(hdrKeys, 4);
  }

  uint32_t sockTimeoutSec = max<uint32_t>(1, (static_cast<uint32_t>(timeoutMs) + 999) / 1000);
  bool ok = false;
  if (url.startsWith("https://")) {
    tlsClient_.setInsecure();
    tlsClient_.setTimeout(sockTimeoutSec);
    ok = http_.begin(tlsClient_, url);
  } else {
    plainClient_.setTimeout(sockTimeoutSec);
    ok = http_.begin(plainClient_, url);
  }
  if (!ok) return false;
  attachBridgeHeaders(http_, cfg);
  return true;
}

bool BridgeClient::handleTransportFailure(const TabletConfig& cfg, int code) {
  resetConnection();
  if (code > 0) return false; // Genuine HTTP error response (e.g. 401/404/500), not stale socket
  if (usingLan_ && !cfg.bridgeUrl.isEmpty()) {
    DebugLog::logf("[NET] LAN bridge dropped (code %d) -> falling back to remote HTTPS", code);
    usingLan_ = false;
    activeBaseUrl_ = cfg.bridgeUrl;
  }
  return true; // Caller should retry once on a fresh socket
}

ScreenFrameResult BridgeClient::fetchScreen(const TabletConfig& cfg, const String& screenId,
                                            const String& queryParams) {
  ScreenFrameResult res;
  if (frameBuf_ == nullptr || activeBaseUrl(cfg).isEmpty()) return res;

  String path = "/api/v1/screen/" + screenId;
  if (!queryParams.isEmpty()) {
    path += (queryParams.startsWith("?") ? queryParams : ("?" + queryParams));
  }

  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 15000, true)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return res;
    }
    int code = http_.GET();
    res.httpCode = code;
    if (code != 200) {
      if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
      resetConnection();
      return res;
    }

    String fmt = http_.header("X-Pixel-Format");
    res.is4Gray = (fmt == "4gray");
    res.orientation = http_.header("X-Orientation");
    if (res.orientation.isEmpty()) res.orientation = cfg.orientation;
    int tp = http_.header("X-Total-Pages").toInt();
    res.totalPages = tp > 0 ? tp : 1;
    res.audioId = http_.header("X-Audio-Id");

    size_t expected = res.is4Gray ? DisplayDriver::FRAME_4GRAY_BYTES : DisplayDriver::FRAME_1BIT_BYTES;
    WiFiClient* stream = http_.getStreamPtr();
    size_t got = 0;
    uint32_t lastByteMs = millis();
    while (got < expected && (millis() - lastByteMs < 8000)) {
      size_t avail = stream->available();
      if (avail > 0) {
        size_t toRead = min(avail, expected - got);
        int n = stream->readBytes(frameBuf_ + got, toRead);
        if (n > 0) {
          got += static_cast<size_t>(n);
          lastByteMs = millis();
        }
      } else if (!http_.connected()) {
        break;
      } else {
        delay(2);
      }
    }

    if (got == expected) {
      http_.end(); // Keeps TCP/TLS socket alive when setReuse(true)!
      res.ok = true;
      res.data = frameBuf_;
      res.len = got;
      return res;
    }
    resetConnection(); // Partial read: discard socket so keep-alive framing stays clean
  }
  return res;
}

bool BridgeClient::getJson(const TabletConfig& cfg, const String& path, JsonDocument& doc, int* outCode) {
  if (activeBaseUrl(cfg).isEmpty()) return false;
  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 15000, false)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return false;
    }
    int code = http_.GET();
    if (outCode) *outCode = code;
    if (code != 200) {
      if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
      resetConnection();
      return false;
    }
    String payload = http_.getString();
    http_.end();
    return deserializeJson(doc, payload) == DeserializationError::Ok;
  }
  return false;
}

bool BridgeClient::postJson(const TabletConfig& cfg, const String& path, const String& jsonBody,
                            JsonDocument& doc, int* outCode) {
  if (activeBaseUrl(cfg).isEmpty()) return false;
  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 60000, false)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return false;
    }
    http_.addHeader("Content-Type", "application/json");
    int code = http_.POST(jsonBody);
    if (outCode) *outCode = code;
    if (code < 200 || code >= 300) {
      if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
      resetConnection();
      return false;
    }
    String payload = http_.getString();
    http_.end();
    if (payload.isEmpty()) return true;
    return deserializeJson(doc, payload) == DeserializationError::Ok;
  }
  return false;
}

PttUploadResult BridgeClient::uploadPttWav(const TabletConfig& cfg, const uint8_t* wavData, size_t wavLen,
                                           const String& mode, int flightIndex, const String& drillId,
                                           const String& freqId) {
  PttUploadResult out;
  if (activeBaseUrl(cfg).isEmpty() || wavData == nullptr || wavLen < 44) return out;

  String path = "/api/v1/voice/ptt?mode=" + mode;
  if (flightIndex >= 0) {
    path += "&flight_index=" + String(flightIndex);
  }
  if (!drillId.isEmpty()) {
    path += "&drill_id=" + drillId;
  }
  if (!freqId.isEmpty()) {
    path += "&freq=" + freqId;
  }

  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 65000, false)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return out;
    }
    http_.addHeader("Content-Type", "audio/wav");
    int code = http_.POST(const_cast<uint8_t*>(wavData), wavLen);
    out.httpCode = code;
    if (code != 200) {
      if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
      resetConnection();
      return out;
    }
    String body = http_.getString();
    http_.end();

    JsonDocument doc;
    if (deserializeJson(doc, body) == DeserializationError::Ok) {
      out.ok = true;
      out.replyId = doc["reply_id"] | "";
      out.pages = doc["pages"] | 1;
      out.audioId = doc["audio_id"] | "";
      out.summary = doc["transcript_summary"] | "";
    }
    return out;
  }
  return out;
}

bool BridgeClient::streamAudioToSpeaker(const TabletConfig& cfg, const String& audioId,
                                        AudioEngine& audio, std::function<bool()> shouldCancel) {
  if (activeBaseUrl(cfg).isEmpty() || audioId.isEmpty() || !audio.isEnabled()) return false;

  String path = "/api/v1/audio/" + audioId;
  int code = -1;
  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 60000, false)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return false;
    }
    code = http_.GET();
    if (code == 200) break;
    if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
    resetConnection();
    return false;
  }
  if (code != 200) return false;

  int totalLen = http_.getSize();
  WiFiClient* stream = http_.getStreamPtr();
  audio.beginPcmStream();

  uint8_t chunk[1024];
  size_t leftover = 0;
  int remaining = totalLen;
  uint32_t lastByteMs = millis();
  bool cancelled = false;

  while ((remaining != 0) && (millis() - lastByteMs < 6000)) {
    if (shouldCancel && shouldCancel()) {
      cancelled = true;
      break;
    }
    size_t avail = stream->available();
    if (avail > 0) {
      size_t maxRead = sizeof(chunk) - leftover;
      if (remaining > 0 && static_cast<size_t>(remaining) < maxRead) {
        maxRead = static_cast<size_t>(remaining);
      }
      int n = stream->readBytes(chunk + leftover, min(avail, maxRead));
      if (n > 0) {
        lastByteMs = millis();
        if (remaining > 0) remaining -= n;
        size_t totalBytes = leftover + static_cast<size_t>(n);
        size_t sampleCount = totalBytes / 2;
        if (sampleCount > 0) {
          audio.writePcmStreamChunk(reinterpret_cast<const int16_t*>(chunk), sampleCount);
        }
        leftover = totalBytes & 1;
        if (leftover) chunk[0] = chunk[totalBytes - 1];
      }
    } else if (!http_.connected()) {
      break;
    } else {
      delay(2);
    }
  }

  audio.endPcmStream();
  if (cancelled || remaining != 0) {
    resetConnection(); // Unread bytes on wire: close socket cleanly so next keep-alive request isn't corrupted
  } else {
    http_.end();
  }
  return true;
}

size_t BridgeClient::fetchTtsPcm(const TabletConfig& cfg, const String& encodedText,
                                 uint8_t* outBuf, size_t maxBytes) {
  if (activeBaseUrl(cfg).isEmpty() || encodedText.isEmpty() || outBuf == nullptr || maxBytes < 64) {
    return 0;
  }
  String path = "/api/v1/tts/pcm?text=" + encodedText;
  int code = -1;
  for (int attempt = 0; attempt < 2; ++attempt) {
    if (!openRequest(cfg, path, 15000, false)) {
      if (attempt == 0 && handleTransportFailure(cfg, -1)) continue;
      return 0;
    }
    code = http_.GET();
    if (code == 200) break;
    if (attempt == 0 && handleTransportFailure(cfg, code)) continue;
    resetConnection();
    return 0;
  }
  if (code != 200) return 0;

  int totalLen = http_.getSize();
  WiFiClient* stream = http_.getStreamPtr();
  size_t got = 0;
  int remaining = totalLen;
  uint32_t lastByteMs = millis();

  while ((remaining != 0) && (millis() - lastByteMs < 6000)) {
    size_t avail = stream->available();
    if (avail > 0) {
      size_t space = maxBytes - got;
      if (space == 0) break;
      size_t toRead = min(avail, space);
      if (remaining > 0 && static_cast<size_t>(remaining) < toRead) {
        toRead = static_cast<size_t>(remaining);
      }
      int n = stream->readBytes(outBuf + got, toRead);
      if (n > 0) {
        got += static_cast<size_t>(n);
        if (remaining > 0) remaining -= n;
        lastByteMs = millis();
      }
    } else if (!http_.connected()) {
      break;
    } else {
      delay(2);
    }
  }

  if (remaining != 0) {
    resetConnection();
  } else {
    http_.end();
  }
  return got & ~static_cast<size_t>(1); // Ensure even byte length for int16_t PCM samples
}

bool BridgeClient::hasOfflineBundle() const {
  return fsReady_ && LittleFS.exists("/offline/manifest.json");
}

bool BridgeClient::syncOfflineBundle(const TabletConfig& cfg,
                                     std::function<void(const String&)> progressCb) {
  if (!fsReady_ || activeBaseUrl(cfg).isEmpty()) return false;

  JsonDocument remoteMan;
  if (!getJson(cfg, "/api/v1/offline/manifest", remoteMan)) return false;

  // Load existing local manifest hashes to skip unchanged files
  JsonDocument localMan;
  if (LittleFS.exists("/offline/manifest.json")) {
    File f = LittleFS.open("/offline/manifest.json", "r");
    if (f) {
      deserializeJson(localMan, f);
      f.close();
    }
  }

  JsonArray assets = remoteMan["assets"].as<JsonArray>();
  int idx = 0;
  int total = static_cast<int>(assets.size());
  for (JsonObject a : assets) {
    ++idx;
    String name = a["name"] | "";
    String sha = a["sha256"] | "";
    if (name.isEmpty()) continue;

    String path = "/offline/" + name;
    bool unchanged = false;
    if (LittleFS.exists(path) && localMan["assets"].is<JsonArray>()) {
      for (JsonObject la : localMan["assets"].as<JsonArray>()) {
        if (name == (la["name"] | "") && sha == (la["sha256"] | "")) {
          unchanged = true;
          break;
        }
      }
    }
    if (unchanged) continue;

    if (progressCb) {
      progressCb("Syncing " + String(idx) + "/" + String(total) + ": " + name);
    }

    if (!openRequest(cfg, "/api/v1/offline/asset/" + name, 15000, false)) {
      continue;
    }
    if (http_.GET() == 200) {
      File out = LittleFS.open(path, "w");
      if (out) {
        http_.writeToStream(&out);
        out.close();
      }
    }
    http_.end();
  }

  File mf = LittleFS.open("/offline/manifest.json", "w");
  if (mf) {
    serializeJson(remoteMan, mf);
    mf.close();
  }
  return true;
}

bool BridgeClient::loadOfflineFrame(const String& assetName, ScreenFrameResult& out, bool is4Gray) {
  if (!fsReady_ || frameBuf_ == nullptr) return false;
  String path = "/offline/" + assetName;
  if (!LittleFS.exists(path)) return false;

  File f = LittleFS.open(path, "r");
  if (!f) return false;
  size_t expected = is4Gray ? DisplayDriver::FRAME_4GRAY_BYTES : DisplayDriver::FRAME_1BIT_BYTES;
  size_t got = f.read(frameBuf_, expected);
  f.close();
  if (got == expected) {
    out.ok = true;
    out.is4Gray = is4Gray;
    out.data = frameBuf_;
    out.len = got;
    return true;
  }
  return false;
}

bool BridgeClient::loadOfflineJson(const String& assetName, JsonDocument& doc) {
  if (!fsReady_) return false;
  String path = "/offline/" + assetName;
  if (!LittleFS.exists(path)) return false;
  File f = LittleFS.open(path, "r");
  if (!f) return false;
  bool ok = deserializeJson(doc, f) == DeserializationError::Ok;
  f.close();
  return ok;
}

void BridgeClient::queueOfflineAction(const String& kind, const String& payloadJson) {
  if (!fsReady_) return;
  JsonDocument qDoc;
  if (LittleFS.exists("/queue/pending_sync.json")) {
    File f = LittleFS.open("/queue/pending_sync.json", "r");
    if (f) {
      deserializeJson(qDoc, f);
      f.close();
    }
  }
  JsonArray arr = qDoc["items"].is<JsonArray>() ? qDoc["items"].as<JsonArray>() : qDoc["items"].to<JsonArray>();
  JsonObject item = arr.add<JsonObject>();
  item["kind"] = kind;
  item["payload"] = payloadJson;

  File out = LittleFS.open("/queue/pending_sync.json", "w");
  if (out) {
    serializeJson(qDoc, out);
    out.close();
  }
}

int BridgeClient::flushOfflineQueue(const TabletConfig& cfg) {
  if (!fsReady_ || !LittleFS.exists("/queue/pending_sync.json")) return 0;
  JsonDocument qDoc;
  {
    File f = LittleFS.open("/queue/pending_sync.json", "r");
    if (!f) return 0;
    if (deserializeJson(qDoc, f) != DeserializationError::Ok) {
      f.close();
      return 0;
    }
    f.close();
  }
  JsonArray items = qDoc["items"].as<JsonArray>();
  if (items.size() == 0) return 0;

  JsonDocument remaining;
  JsonArray remArr = remaining["items"].to<JsonArray>();
  int flushed = 0;

  for (JsonObject it : items) {
    String kind = it["kind"] | "";
    String payload = it["payload"] | "{}";
    String path = (kind == "lesson_complete") ? "/api/v1/lesson/complete" : "/api/v1/quiz/submit";
    JsonDocument resp;
    if (postJson(cfg, path, payload, resp)) {
      ++flushed;
    } else {
      JsonObject keep = remArr.add<JsonObject>();
      keep["kind"] = kind;
      keep["payload"] = payload;
    }
  }

  if (remArr.size() == 0) {
    LittleFS.remove("/queue/pending_sync.json");
  } else {
    File out = LittleFS.open("/queue/pending_sync.json", "w");
    if (out) {
      serializeJson(remaining, out);
      out.close();
    }
  }
  return flushed;
}
