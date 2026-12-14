#include "wifi_portal.h"

#include <Update.h>
#include <WiFi.h>
#include <algorithm>
#include <vector>

#include "net/debug_server.h"

namespace {

struct ApCandidate {
  int cfgIdx = -1;
  int32_t rssi = -127;
  int32_t channel = 0;
  uint8_t bssid[6] = {0};
  bool hasBssid = false;
};

bool sameBssid(const uint8_t* a, const uint8_t* b) {
  if (!a || !b) return false;
  return memcmp(a, b, 6) == 0;
}

bool tryConnectBssid(const String& ssid, const String& pass, int32_t channel,
                     const uint8_t* bssid, uint32_t timeoutMs) {
  if (ssid.isEmpty()) return false;
  WiFi.disconnect(false, false);
  delay(80);
  if (bssid != nullptr && channel > 0) {
    WiFi.begin(ssid.c_str(), pass.c_str(), channel, bssid, true);
  } else {
    WiFi.begin(ssid.c_str(), pass.c_str());
  }
  uint32_t t0 = millis();
  while (WiFi.status() != WL_CONNECTED && (millis() - t0 < timeoutMs)) {
    delay(60);
  }
  return WiFi.status() == WL_CONNECTED;
}

std::vector<ApCandidate> scanSavedCandidates(const TabletConfig& cfg) {
  std::vector<ApCandidate> out;
  int n = WiFi.scanNetworks(false, false, false, 180);
  if (n <= 0) {
    WiFi.scanDelete();
    return out;
  }
  for (int i = 0; i < n; ++i) {
    String found = WiFi.SSID(i);
    if (found.isEmpty()) continue;
    int32_t rssi = WiFi.RSSI(i);
    int32_t ch = WiFi.channel(i);
    const uint8_t* bssidPtr = WiFi.BSSID(i);
    for (size_t s = 0; s < cfg.wifiNets.size(); ++s) {
      if (cfg.wifiNets[s].ssid == found) {
        ApCandidate cand;
        cand.cfgIdx = static_cast<int>(s);
        cand.rssi = rssi;
        cand.channel = ch;
        if (bssidPtr != nullptr) {
          memcpy(cand.bssid, bssidPtr, 6);
          cand.hasBssid = true;
        }
        out.push_back(cand);
        break;
      }
    }
  }
  WiFi.scanDelete();
  std::sort(out.begin(), out.end(), [](const ApCandidate& a, const ApCandidate& b) {
    return a.rssi > b.rssi;
  });
  return out;
}

} // namespace

bool WifiPortal::connectSaved(TabletConfig& cfg, ConfigStore& store, uint32_t timeoutMs) {
  if (cfg.wifiNets.empty()) return false;

  WiFi.mode(WIFI_STA);
  WiFi.setScanMethod(WIFI_ALL_CHANNEL_SCAN);
  WiFi.setSortMethod(WIFI_CONNECT_AP_BY_SIGNAL);
  WiFi.setAutoReconnect(false);
  WiFi.disconnect(false, false);
  delay(100);

  // 1. Scan all 2.4 GHz channels first so we pick the strongest AP (both across multiple saved
  //    SSIDs AND across multiple BSSIDs of the same SSID in a multi-AP/mesh house).
  auto candidates = scanSavedCandidates(cfg);
  for (const auto& c : candidates) {
    const auto& net = cfg.wifiNets[c.cfgIdx];
    DebugLog::logf("[NET] Trying '%s' ch=%ld RSSI=%ld dBm",
                   net.ssid.c_str(), static_cast<long>(c.channel), static_cast<long>(c.rssi));
    if (tryConnectBssid(net.ssid, net.pass, c.channel, c.hasBssid ? c.bssid : nullptr, timeoutMs)) {
      WiFi.setAutoReconnect(true);
      if (cfg.lastWifiIdx != c.cfgIdx) {
        cfg.lastWifiIdx = c.cfgIdx;
        store.save(cfg);
      }
      return true;
    }
  }

  // 2. Fallback for hidden / slow-beacon SSIDs (e.g. phone hotspot): try each saved SSID directly
  int last = constrain(cfg.lastWifiIdx, 0, static_cast<int>(cfg.wifiNets.size()) - 1);
  for (size_t offset = 0; offset < cfg.wifiNets.size(); ++offset) {
    int idx = (last + static_cast<int>(offset)) % static_cast<int>(cfg.wifiNets.size());
    const auto& net = cfg.wifiNets[idx];
    if (tryConnectBssid(net.ssid, net.pass, 0, nullptr, min<uint32_t>(timeoutMs, 4000))) {
      WiFi.setAutoReconnect(true);
      if (cfg.lastWifiIdx != idx) {
        cfg.lastWifiIdx = idx;
        store.save(cfg);
      }
      return true;
    }
  }

  WiFi.setAutoReconnect(true);
  return false;
}

bool WifiPortal::checkAndRoam(TabletConfig& cfg, ConfigStore& store, int32_t weakRssiThreshold,
                              int32_t minImprovementDb) {
  if (cfg.wifiNets.empty() || portalActive_) return false;

  // Case 1: Connection dropped completely -> immediately fail over to strongest available saved AP
  if (WiFi.status() != WL_CONNECTED) {
    DebugLog::logf("[NET] Wi-Fi lost — scanning for available saved AP...");
    return connectSaved(cfg, store, 4500);
  }

  // Case 2: Connected, but weak signal -> scan for a significantly stronger AP (same or other saved SSID)
  int32_t curRssi = WiFi.RSSI();
  if (curRssi >= weakRssiThreshold) return false;

  const uint8_t* curBssid = WiFi.BSSID();
  auto candidates = scanSavedCandidates(cfg);
  if (candidates.empty()) return false;

  const auto& best = candidates.front();
  bool isDifferentAp = !best.hasBssid || !sameBssid(best.bssid, curBssid);
  if (!isDifferentAp || best.rssi < curRssi + minImprovementDb) {
    return false;
  }

  const auto& targetNet = cfg.wifiNets[best.cfgIdx];
  DebugLog::logf("[NET] Roaming from %ld dBm -> '%s' ch=%ld (%ld dBm)",
                 static_cast<long>(curRssi), targetNet.ssid.c_str(),
                 static_cast<long>(best.channel), static_cast<long>(best.rssi));
  WiFi.setAutoReconnect(false);
  if (tryConnectBssid(targetNet.ssid, targetNet.pass, best.channel,
                      best.hasBssid ? best.bssid : nullptr, 4500)) {
    WiFi.setAutoReconnect(true);
    if (cfg.lastWifiIdx != best.cfgIdx) {
      cfg.lastWifiIdx = best.cfgIdx;
      store.save(cfg);
    }
    return true;
  }
  WiFi.setAutoReconnect(true);
  return false;
}

bool WifiPortal::isConnected() const {
  return WiFi.status() == WL_CONNECTED;
}

String WifiPortal::connectedSsid() const {
  return isConnected() ? WiFi.SSID() : "";
}

String WifiPortal::localIp() const {
  return isConnected() ? WiFi.localIP().toString() : "";
}

static String htmlEscape(const String& s) {
  String out;
  out.reserve(s.length() + 8);
  for (size_t i = 0; i < s.length(); ++i) {
    char c = s[i];
    if (c == '&') out += "&amp;";
    else if (c == '<') out += "&lt;";
    else if (c == '>') out += "&gt;";
    else if (c == '"') out += "&quot;";
    else out += c;
  }
  return out;
}

String WifiPortal::buildHtmlPage() {
  String curSsid = (cfg_ && !cfg_->wifiNets.empty())
    ? cfg_->wifiNets[constrain(cfg_->lastWifiIdx, 0, static_cast<int>(cfg_->wifiNets.size()) - 1)].ssid
    : "";

  String h = F("<!DOCTYPE html><html><head><meta name='viewport' content='width=device-width,initial-scale=1'>"
               "<title>Cabri G2 Tablet Setup</title><style>"
               "body{font-family:system-ui,sans-serif;background:#11161f;color:#e6edf3;margin:0;padding:16px}"
               ".card{max-width:480px;margin:0 auto 14px;background:#1b222d;border:1px solid #303947;border-radius:10px;padding:16px}"
               "h2{margin:0 0 12px;font-size:18px;color:#fff}h3{margin:0 0 10px;font-size:15px;color:#93c5fd}"
               "label{display:block;font-size:13px;margin:10px 0 4px;color:#b1bac4}"
               "input,select{width:100%;box-sizing:border-box;padding:9px;border-radius:6px;border:1px solid #3d4756;background:#0d1117;color:#fff;font-size:14px}"
               "button{margin-top:14px;width:100%;padding:11px;border:none;border-radius:8px;background:#238636;color:#fff;font-weight:700;font-size:15px;cursor:pointer}"
               ".ota{background:#1f6feb}.hint{font-size:12px;color:#8b949e;margin-top:6px}"
               "</style></head><body><div class='card'><h2>Cabri G2 E-Ink Flight Coach</h2>"
               "<form method='POST' action='/save'><h3>1. Wi-Fi (2.4 GHz)</h3>"
               "<label>Select Scanned Network</label><select name='ssid_sel'><option value=''>-- Keep / Manual --</option>");
  h += cachedScanOptions_;
  h += F("</select><label>Or Type SSID Manually</label><input name='ssid_man' value='");
  h += htmlEscape(curSsid);
  h += F("' placeholder='Home-WiFi-2.4G'><label>Wi-Fi Password</label>"
         "<input name='wifi_pass' type='password' placeholder='Leave blank to keep saved password'>");
  if (cfg_ && !cfg_->wifiNets.empty()) {
    h += F("<div class='hint'>Saved APs (auto-roams to strongest): ");
    for (size_t i = 0; i < cfg_->wifiNets.size(); ++i) {
      if (i > 0) h += ", ";
      h += htmlEscape(cfg_->wifiNets[i].ssid);
    }
    h += F("</div>");
  }
  h += F("<h3 style='margin-top:18px'>2. Cabri Bridge &amp; MSFS Live Coach</h3>"
         "<label>Bridge URL (Remote HTTPS)</label><input name='bridge_url' value='");
  h += htmlEscape(cfg_ ? cfg_->bridgeUrl : "");
  h += F("'><label>Local LAN Bridge URL (optional, instant at home)</label><input name='bridge_lan' value='");
  h += htmlEscape(cfg_ ? cfg_->bridgeLanUrl : "");
  h += F("' placeholder='http://192.168.178.10:8742'><div class='hint'>Used automatically on home Wi-Fi (no TLS wait); falls back to HTTPS away from home.</div>"
         "<label>Device Bearer Token</label><input name='dev_token' value='");
  h += htmlEscape(cfg_ ? cfg_->deviceToken : "");
  h += F("' placeholder='Paste DEVICE_TOKEN'><label>Pilot Profile ID</label><input name='profile_id' value='");
  h += htmlEscape(cfg_ ? cfg_->profileId : "alice");
  h += F("'><label>MSFS Live Coach LAN URL (optional)</label><input name='msfs_url' value='");
  h += htmlEscape(cfg_ ? cfg_->msfsUrl : "");
  h += F("' placeholder='http://192.168.1.50:8765'><div class='hint'>Run msfs-companion --lan on your sim PC</div>"
         "<label>Speaker Volume (0 = Mute, 100 = Max): <span id='vv'>");
  h += String(cfg_ ? cfg_->volumePct : 70);
  h += F("</span>%</label><input name='vol_pct' type='range' min='0' max='100' step='5' value='");
  h += String(cfg_ ? cfg_->volumePct : 70);
  h += F("' oninput='document.getElementById(\"vv\").textContent=this.value'>"
         "<button type='submit'>Save &amp; Connect</button></form></div>"
         "<div class='card'><h3>3. Wireless Firmware OTA Update</h3>"
         "<form method='POST' action='/ota' enctype='multipart/form-data'>"
         "<input type='file' name='firmware' accept='.bin' required>"
         "<button class='ota' type='submit'>Upload firmware.bin</button>"
         "<div class='hint'>Upload .pio/build/cabri_tablet/firmware.bin without opening the case.</div>"
         "</form></div></body></html>");
  return h;
}

void WifiPortal::startPortal(TabletConfig& cfg, ConfigStore& store) {
  cfg_ = &cfg;
  store_ = &store;
  configSaved_ = false;

  // Scan nearby 2.4 GHz networks before starting AP
  WiFi.mode(WIFI_AP_STA);
  int n = WiFi.scanNetworks(false, false, false, 180);
  cachedScanOptions_ = "";
  for (int i = 0; i < n && i < 16; ++i) {
    String s = WiFi.SSID(i);
    if (s.isEmpty()) continue;
    cachedScanOptions_ += "<option value='" + htmlEscape(s) + "'>" + htmlEscape(s) +
                          " (" + String(WiFi.RSSI(i)) + " dBm)</option>";
  }
  WiFi.scanDelete();

  WiFi.softAP(AP_SSID, AP_PASS);
  delay(100);
  dns_.start(53, "*", WiFi.softAPIP());

  server_.on("/", HTTP_GET, [this]() {
    server_.send(200, "text/html", buildHtmlPage());
  });
  server_.on("/save", HTTP_POST, [this]() {
    if (cfg_ && store_) {
      String selSsid = server_.arg("ssid_sel");
      String manSsid = server_.arg("ssid_man");
      String ssid = !selSsid.isEmpty() ? selSsid : manSsid;
      String pass = server_.arg("wifi_pass");
      if (!ssid.isEmpty()) {
        // Preserve existing password if user left password box empty for same SSID
        if (pass.isEmpty()) {
          for (const auto& net : cfg_->wifiNets) {
            if (net.ssid == ssid) {
              pass = net.pass;
              break;
            }
          }
        }
        store_->addOrUpdateWifi(*cfg_, ssid, pass);
      }
      String bUrl = server_.arg("bridge_url");
      bUrl.trim();
      while (bUrl.endsWith("/")) bUrl.remove(bUrl.length() - 1);
      if (!bUrl.isEmpty()) cfg_->bridgeUrl = bUrl;

      if (server_.hasArg("bridge_lan")) {
        String lanUrl = server_.arg("bridge_lan");
        lanUrl.trim();
        while (lanUrl.endsWith("/")) lanUrl.remove(lanUrl.length() - 1);
        cfg_->bridgeLanUrl = lanUrl;
      }

      String tok = server_.arg("dev_token");
      tok.trim();
      if (!tok.isEmpty()) cfg_->deviceToken = tok;

      String prof = server_.arg("profile_id");
      prof.trim();
      if (!prof.isEmpty()) cfg_->profileId = prof;

      String mUrl = server_.arg("msfs_url");
      mUrl.trim();
      while (mUrl.endsWith("/")) mUrl.remove(mUrl.length() - 1);
      cfg_->msfsUrl = mUrl;

      if (server_.hasArg("vol_pct")) {
        cfg_->volumePct = constrain(server_.arg("vol_pct").toInt(), 0, 100);
        cfg_->soundEnabled = cfg_->volumePct > 0;
      }
      store_->save(*cfg_);
      configSaved_ = true;
    }
    server_.send(200, "text/html",
                 "<html><body style='font-family:sans-serif;background:#111;color:#fff;padding:24px'>"
                 "<h2>Saved!</h2><p>Tablet is connecting to Wi-Fi now. You can close this page.</p></body></html>");
  });

  server_.on(
      "/ota", HTTP_POST,
      [this]() {
        server_.send(200, "text/plain", otaOk_ ? "OTA OK! Rebooting..." : "OTA FAILED!");
        if (otaOk_) {
          delay(400);
          ESP.restart();
        }
      },
      [this]() {
        HTTPUpload& up = server_.upload();
        if (up.status == UPLOAD_FILE_START) {
          otaOk_ = Update.begin(UPDATE_SIZE_UNKNOWN);
        } else if (up.status == UPLOAD_FILE_WRITE && otaOk_) {
          if (Update.write(up.buf, up.currentSize) != up.currentSize) {
            otaOk_ = false;
          }
        } else if (up.status == UPLOAD_FILE_END && otaOk_) {
          otaOk_ = Update.end(true);
        }
      });

  server_.onNotFound([this]() {
    server_.sendHeader("Location", "http://192.168.4.1/", true);
    server_.send(302, "text/plain", "");
  });

  server_.begin();
  portalActive_ = true;
}

void WifiPortal::handlePortalClient() {
  if (!portalActive_) return;
  dns_.processNextRequest();
  server_.handleClient();
}

void WifiPortal::stopPortal() {
  if (!portalActive_) return;
  server_.stop();
  dns_.stop();
  WiFi.softAPdisconnect(true);
  WiFi.mode(WIFI_STA);
  portalActive_ = false;
}
