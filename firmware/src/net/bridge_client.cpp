#include "bridge_client.h"

#include <HTTPClient.h>
#include <LittleFS.h>
#include <WiFiClient.h>
#include <WiFiClientSecure.h>

#include "hw/display_driver.h"

namespace {
bool beginHttpForUrl(HTTPClient& http, WiFiClient& plainClient, WiFiClientSecure& tlsClient,
                     const String& url, uint16_t timeoutMs = 15000) {
  http.setTimeout(timeoutMs);
  if (url.startsWith("https://")) {
    tlsClient.setInsecure();
    tlsClient.setTimeout(timeoutMs);
    return http.begin(tlsClient, url);
  }
  plainClient.setTimeout(timeoutMs);
  return http.begin(plainClient, url);
}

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
  fsReady_ = LittleFS.begin(true);
  if (fsReady_) {
    LittleFS.mkdir("/offline");
    LittleFS.mkdir("/queue");
  }
  return frameBuf_ != nullptr;
}

ScreenFrameResult BridgeClient::fetchScreen(const TabletConfig& cfg, const String& screenId,
                                            const String& queryParams) {
  ScreenFrameResult res;
  if (frameBuf_ == nullptr || cfg.bridgeUrl.isEmpty()) return res;

  String url = cfg.bridgeUrl + "/api/v1/screen/" + screenId;
  if (!queryParams.isEmpty()) {
    url += (queryParams.startsWith("?") ? queryParams : ("?" + queryParams));
  }

  WiFiClient plain;
  WiFiClientSecure tls;
  HTTPClient http;
  http.setTimeout(15000);
  const char* hdrKeys[] = {"X-Pixel-Format", "X-Orientation", "X-Total-Pages", "X-Audio-Id"};
  http.collectHeaders(hdrKeys, 4);

  if (!beginHttpForUrl(http, plain, tls, url)) return res;
  attachBridgeHeaders(http, cfg);

  int code = http.GET();
  res.httpCode = code;
  if (code != 200) {
    http.end();
    return res;
  }

  String fmt = http.header("X-Pixel-Format");
  res.is4Gray = (fmt == "4gray");
  res.orientation = http.header("X-Orientation");
  if (res.orientation.isEmpty()) res.orientation = cfg.orientation;
  int tp = http.header("X-Total-Pages").toInt();
  res.totalPages = tp > 0 ? tp : 1;
  res.audioId = http.header("X-Audio-Id");

  size_t expected = res.is4Gray ? DisplayDriver::FRAME_4GRAY_BYTES : DisplayDriver::FRAME_1BIT_BYTES;
  WiFiClient* stream = http.getStreamPtr();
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
    } else if (!http.connected()) {
      break;
    } else {
      delay(2);
    }
  }
  http.end();

  if (got == expected) {
    res.ok = true;
    res.data = frameBuf_;
    res.len = got;
  }
  return res;
}

bool BridgeClient::getJson(const TabletConfig& cfg, const String& path, JsonDocument& doc, int* outCode) {
  if (cfg.bridgeUrl.isEmpty()) return false;
  WiFiClient plain;
  WiFiClientSecure tls;
  HTTPClient http;
  http.setTimeout(15000);
  if (!beginHttpForUrl(http, plain, tls, cfg.bridgeUrl + path)) return false;
  attachBridgeHeaders(http, cfg);

  int code = http.GET();
  if (outCode) *outCode = code;
  if (code != 200) {
    http.end();
    return false;
  }
  String payload = http.getString();
  http.end();
  return deserializeJson(doc, payload) == DeserializationError::Ok;
}

bool BridgeClient::postJson(const TabletConfig& cfg, const String& path, const String& jsonBody,
                            JsonDocument& doc, int* outCode) {
  if (cfg.bridgeUrl.isEmpty()) return false;
  WiFiClient plain;
  WiFiClientSecure tls;
  HTTPClient http;
  if (!beginHttpForUrl(http, plain, tls, cfg.bridgeUrl + path, 60000)) return false; // Gemini lesson/quiz generation
  attachBridgeHeaders(http, cfg);
  http.addHeader("Content-Type", "application/json");

  int code = http.POST(jsonBody);
  if (outCode) *outCode = code;
  if (code < 200 || code >= 300) {
    http.end();
    return false;
  }
  String payload = http.getString();
  http.end();
  if (payload.isEmpty()) return true;
  return deserializeJson(doc, payload) == DeserializationError::Ok;
}

PttUploadResult BridgeClient::uploadPttWav(const TabletConfig& cfg, const uint8_t* wavData, size_t wavLen,
                                           const String& mode, int flightIndex, const String& drillId,
                                           const String& freqId) {
  PttUploadResult out;
  if (cfg.bridgeUrl.isEmpty() || wavData == nullptr || wavLen < 44) return out;

  String url = cfg.bridgeUrl + "/api/v1/voice/ptt?mode=" + mode;
  if (flightIndex >= 0) {
    url += "&flight_index=" + String(flightIndex);
  }
  if (!drillId.isEmpty()) {
    url += "&drill_id=" + drillId;
  }
  if (!freqId.isEmpty()) {
    url += "&freq=" + freqId;
  }

  WiFiClient plain;
  WiFiClientSecure tls;
  HTTPClient http;
  if (!beginHttpForUrl(http, plain, tls, url, 65000)) return out; // Multimodal audio + reasoning
  attachBridgeHeaders(http, cfg);
  http.addHeader("Content-Type", "audio/wav");

  int code = http.POST(const_cast<uint8_t*>(wavData), wavLen);
  out.httpCode = code;
  if (code != 200) {
    http.end();
    return out;
  }
  String body = http.getString();
  http.end();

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

bool BridgeClient::streamAudioToSpeaker(const TabletConfig& cfg, const String& audioId,
                                        AudioEngine& audio, std::function<bool()> shouldCancel) {
  if (cfg.bridgeUrl.isEmpty() || audioId.isEmpty() || !audio.isEnabled()) return false;

  WiFiClient plain;
  WiFiClientSecure tls;
  HTTPClient http;
  if (!beginHttpForUrl(http, plain, tls, cfg.bridgeUrl + "/api/v1/audio/" + audioId, 60000)) return false;
  attachBridgeHeaders(http, cfg);

  int code = http.GET();
  if (code != 200) {
    http.end();
    return false;
  }

  int totalLen = http.getSize();
  WiFiClient* stream = http.getStreamPtr();
  audio.beginPcmStream();

  uint8_t chunk[1024];
  size_t leftover = 0;
  int remaining = totalLen;
  uint32_t lastByteMs = millis();

  while ((remaining != 0) && (millis() - lastByteMs < 6000)) {
    if (shouldCancel && shouldCancel()) break;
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
    } else if (!http.connected()) {
      break;
    } else {
      delay(2);
    }
  }

  audio.endPcmStream();
  http.end();
  return true;
}

bool BridgeClient::hasOfflineBundle() const {
  return fsReady_ && LittleFS.exists("/offline/manifest.json");
}

bool BridgeClient::syncOfflineBundle(const TabletConfig& cfg,
                                     std::function<void(const String&)> progressCb) {
  if (!fsReady_ || cfg.bridgeUrl.isEmpty()) return false;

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

    WiFiClient plain;
    WiFiClientSecure tls;
    HTTPClient http;
    http.setTimeout(15000);
    if (!beginHttpForUrl(http, plain, tls, cfg.bridgeUrl + "/api/v1/offline/asset/" + name)) {
      continue;
    }
    attachBridgeHeaders(http, cfg);
    if (http.GET() == 200) {
      File out = LittleFS.open(path, "w");
      if (out) {
        http.writeToStream(&out);
        out.close();
      }
    }
    http.end();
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
