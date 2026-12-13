#include "net/debug_server.h"

#include <ArduinoJson.h>
#include <ESPmDNS.h>
#include <Update.h>
#include <WiFi.h>
#include <stdarg.h>

char* DebugLog::buf_ = nullptr;
size_t DebugLog::head_ = 0;
size_t DebugLog::len_ = 0;

void DebugLog::init() {
  if (buf_ == nullptr) {
    buf_ = static_cast<char*>(ps_malloc(BUF_SIZE));
    if (buf_ == nullptr) {
      buf_ = static_cast<char*>(malloc(BUF_SIZE));
    }
    head_ = 0;
    len_ = 0;
  }
}

void DebugLog::clear() {
  head_ = 0;
  len_ = 0;
}

void DebugLog::logf(const char* fmt, ...) {
  char msg[320];
  va_list ap;
  va_start(ap, fmt);
  vsnprintf(msg, sizeof(msg), fmt, ap);
  va_end(ap);

  char line[360];
  uint32_t ms = millis();
  int n = snprintf(line, sizeof(line), "[%lu.%03lus] %s\n",
                   static_cast<unsigned long>(ms / 1000),
                   static_cast<unsigned long>(ms % 1000), msg);
  if (n <= 0) return;

  Serial.print(line);

  if (buf_ == nullptr) init();
  if (buf_ == nullptr) return;

  size_t count = min(static_cast<size_t>(n), sizeof(line) - 1);
  for (size_t i = 0; i < count; ++i) {
    buf_[head_] = line[i];
    head_ = (head_ + 1) % BUF_SIZE;
    if (len_ < BUF_SIZE) ++len_;
  }
}

String DebugLog::dump() {
  if (buf_ == nullptr || len_ == 0) return "(no logs yet)\n";
  String out;
  out.reserve(len_ + 1);
  size_t start = (head_ + BUF_SIZE - len_) % BUF_SIZE;
  size_t firstPart = min(len_, BUF_SIZE - start);
  out.concat(buf_ + start, firstPart);
  if (len_ > firstPart) {
    out.concat(buf_, len_ - firstPart);
  }
  return out;
}

// =============================================================================
// DebugServer
// =============================================================================
void DebugServer::begin(StatusProvider statusCb, CommandHandler cmdCb) {
  stop();
  statusCb_ = statusCb;
  cmdCb_ = cmdCb;

  if (WiFi.status() != WL_CONNECTED) return;

  if (MDNS.begin(MDNS_HOST)) {
    MDNS.addService("http", "tcp", 80);
    mdnsStarted_ = true;
  }

  server_.on("/", HTTP_GET, [this]() {
    server_.send(200, "text/html", buildHtmlPage());
  });

  server_.on("/logs", HTTP_GET, [this]() {
    server_.sendHeader("Cache-Control", "no-store");
    server_.send(200, "text/plain", DebugLog::dump());
  });

  server_.on("/status", HTTP_GET, [this]() {
    JsonDocument doc;
    DebugStatusSnapshot snap = statusCb_ ? statusCb_() : DebugStatusSnapshot{};
    doc["host"] = String(MDNS_HOST) + ".local";
    doc["ip"] = snap.ip;
    doc["ssid"] = snap.ssid;
    doc["rssi"] = snap.rssi;
    doc["vbat"] = roundf(snap.vbat * 100.0f) / 100.0f;
    doc["batt_pct"] = snap.battPct;
    doc["screen"] = snap.screen;
    doc["profile"] = snap.profile;
    doc["orientation"] = snap.orientation;
    doc["msfs_url"] = snap.msfsUrl;
    doc["volume_pct"] = snap.volumePct;
    doc["heap_free"] = ESP.getFreeHeap();
    doc["psram_free"] = ESP.getFreePsram();
    doc["uptime_s"] = millis() / 1000;
    String body;
    serializeJson(doc, body);
    server_.sendHeader("Cache-Control", "no-store");
    server_.send(200, "application/json", body);
  });

  server_.on("/cmd", HTTP_POST, [this]() {
    String action = server_.arg("action");
    if (action == "clear_logs") {
      DebugLog::clear();
      server_.send(200, "text/plain", "Logs cleared");
      return;
    }
    if (action == "reboot") {
      DebugLog::logf("[DBG] Remote reboot requested");
      server_.send(200, "text/plain", "Rebooting tablet...");
      delay(300);
      ESP.restart();
      return;
    }
    String result = cmdCb_ ? cmdCb_(action) : "No handler";
    server_.send(200, "text/plain", result);
  });

  server_.on(
      "/ota", HTTP_POST,
      [this]() {
        server_.send(200, "text/plain", otaOk_ ? "LAN OTA OK! Rebooting..." : "LAN OTA FAILED!");
        if (otaOk_) {
          DebugLog::logf("[OTA] Home-LAN OTA verified -> rebooting!");
          delay(400);
          ESP.restart();
        }
      },
      [this]() {
        HTTPUpload& up = server_.upload();
        if (up.status == UPLOAD_FILE_START) {
          DebugLog::logf("[OTA] Receiving firmware '%s' over LAN...", up.filename.c_str());
          otaOk_ = Update.begin(UPDATE_SIZE_UNKNOWN);
        } else if (up.status == UPLOAD_FILE_WRITE && otaOk_) {
          if (Update.write(up.buf, up.currentSize) != up.currentSize) {
            otaOk_ = false;
          }
        } else if (up.status == UPLOAD_FILE_END && otaOk_) {
          otaOk_ = Update.end(true);
        }
      });

  server_.begin();
  running_ = true;
  DebugLog::logf("[DBG] Wireless Debug & LAN OTA ready: http://%s.local/ (http://%s/)",
                 MDNS_HOST, WiFi.localIP().toString().c_str());
}

void DebugServer::stop() {
  if (running_) {
    server_.stop();
    running_ = false;
  }
  if (mdnsStarted_) {
    MDNS.end();
    mdnsStarted_ = false;
  }
}

void DebugServer::handleClient() {
  if (running_) {
    server_.handleClient();
  }
}

String DebugServer::buildHtmlPage() {
  return R"HTML(<!doctype html>
<html><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Cabri G2 Wireless Debug & OTA</title>
<style>
  body{font-family:system-ui,-apple-system,sans-serif;background:#0e1218;color:#e6edf3;margin:0;padding:16px;max-width:960px;margin:auto}
  h1{font-size:1.25rem;margin:0 0 10px;display:flex;justify-content:space-between;align-items:center}
  .grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:8px;margin-bottom:12px}
  .card{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:10px}
  .k{font-size:.75rem;color:#8b949e;text-transform:uppercase}.v{font-size:1rem;font-weight:700;margin-top:2px}
  .bar{display:flex;flex-wrap:wrap;gap:8px;margin-bottom:10px}
  button{background:#238636;color:#fff;border:none;border-radius:6px;padding:8px 12px;font-weight:600;cursor:pointer}
  button.sec{background:#21262d;border:1px solid #30363d}
  button.warn{background:#9e6a03}
  button.red{background:#da3633}
  pre{background:#010409;border:1px solid #30363d;border-radius:8px;padding:12px;height:360px;overflow:auto;font:12px/1.45 ui-monospace,Consolas,monospace;color:#7ee787;margin:0 0 12px;white-space:pre-wrap}
  .ota{background:#161b22;border:1px solid #30363d;border-radius:8px;padding:12px}
  input[type=file]{color:#e6edf3;margin:8px 0}
</style></head><body>
<h1><span>Cabri G2 Tablet — Wireless Debug</span><span id="up" style="font-size:.85rem;color:#8b949e">...</span></h1>
<div class="grid">
  <div class="card"><div class="k">Wi-Fi / RSSI</div><div class="v" id="wifi">-</div></div>
  <div class="card"><div class="k">Battery</div><div class="v" id="batt">-</div></div>
  <div class="card"><div class="k">Screen</div><div class="v" id="scr">-</div></div>
  <div class="card"><div class="k">Profile / Vol</div><div class="v" id="prof">-</div></div>
  <div class="card"><div class="k">Free RAM / PSRAM</div><div class="v" id="mem">-</div></div>
</div>
<div class="bar">
  <button class="sec" onclick="togglePause()" id="pauseBtn">Pause Logs</button>
  <button class="sec" onclick="cmd('clear_logs')">Clear Logs</button>
  <button class="sec" onclick="cmd('chime')">Test Chime</button>
  <button class="sec" onclick="cmd('refresh')">Full E-Ink Refresh</button>
  <button onclick="cmd('birthday')">Birthday Card</button>
  <button class="warn" onclick="if(confirm('Draw Birthday Card, arm Gift Wake Mode, and put tablet to sleep for wrapping?'))cmd('arm_gift')">Arm Gift &amp; Sleep</button>
  <button class="warn" onclick="cmd('portal')">Open Setup AP</button>
  <button class="red" onclick="if(confirm('Reboot tablet?'))cmd('reboot')">Reboot</button>
</div>
<pre id="logs">Loading logs...</pre>
<div class="ota">
  <b>Home-LAN Wireless Firmware Update (OTA)</b>
  <form method="POST" action="/ota" enctype="multipart/form-data">
    <input type="file" name="firmware" accept=".bin" required>
    <button type="submit">Upload firmware.bin</button>
  </form>
  <div style="font-size:.8rem;color:#8b949e">CLI tip: <code>curl.exe -F "firmware=@firmware.bin" http://cabri-tablet.local/ota</code></div>
</div>
<script>
let paused = false;
function togglePause(){ paused = !paused; document.getElementById('pauseBtn').textContent = paused ? 'Resume Logs' : 'Pause Logs'; }
async function cmd(a){ const r = await fetch('/cmd?action='+a,{method:'POST'}); const t = await r.text(); if(a==='clear_logs') document.getElementById('logs').textContent=''; else console.log(t); poll(); }
async function poll(){
  try{
    const s = await (await fetch('/status')).json();
    document.getElementById('up').textContent = s.ip + ' | up ' + s.uptime_s + 's';
    document.getElementById('wifi').textContent = s.ssid + ' (' + s.rssi + ' dBm)';
    document.getElementById('batt').textContent = s.vbat.toFixed(2) + 'V (' + s.batt_pct + '%)';
    document.getElementById('scr').textContent = s.screen + ' (' + s.orientation + ')';
    document.getElementById('prof').textContent = s.profile + ' / ' + s.volume_pct + '%';
    document.getElementById('mem').textContent = Math.round(s.heap_free/1024)+'K / '+Math.round(s.psram_free/1024)+'K';
    if(!paused){
      const el = document.getElementById('logs');
      const atBottom = (el.scrollTop + el.clientHeight >= el.scrollHeight - 24);
      el.textContent = await (await fetch('/logs')).text();
      if(atBottom) el.scrollTop = el.scrollHeight;
    }
  }catch(e){ document.getElementById('up').textContent = 'Offline / Sleeping'; }
}
poll(); setInterval(poll, 1500);
</script></body></html>)HTML";
}
