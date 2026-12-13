#pragma once

#include <Arduino.h>
#include <WebServer.h>
#include <functional>

// =============================================================================
// Wireless PSRAM Ring-Buffer Logger (mirrors to USB Serial + HTTP /logs)
// =============================================================================
class DebugLog {
 public:
  static constexpr size_t BUF_SIZE = 16384; // 16 KB in PSRAM

  static void init();
  static void clear();
  static void logf(const char* fmt, ...);
  static String dump();

 private:
  static char* buf_;
  static size_t head_;
  static size_t len_;
};

// =============================================================================
// Home-LAN Wireless Debug Console + Direct LAN OTA Server (cabri-tablet.local)
// Only runs while awake on STA Wi-Fi; stops cleanly for Setup AP & Deep Sleep.
// =============================================================================
struct DebugStatusSnapshot {
  String ip;
  String ssid;
  int rssi = 0;
  float vbat = 0.0f;
  int battPct = 100;
  String screen;
  String profile;
  String orientation;
  String msfsUrl;
  int volumePct = 70;
};

class DebugServer {
 public:
  static constexpr const char* MDNS_HOST = "cabri-tablet";

  using StatusProvider = std::function<DebugStatusSnapshot()>;
  using CommandHandler = std::function<String(const String& action)>;

  void begin(StatusProvider statusCb, CommandHandler cmdCb);
  void stop();
  void handleClient();
  bool isRunning() const { return running_; }

 private:
  String buildHtmlPage();

  WebServer server_{80};
  StatusProvider statusCb_;
  CommandHandler cmdCb_;
  bool running_ = false;
  bool mdnsStarted_ = false;
  bool otaOk_ = false;
};
