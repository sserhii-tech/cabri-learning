#pragma once

#include <Arduino.h>
#include <DNSServer.h>
#include <WebServer.h>

#include "app_config.h"

class WifiPortal {
 public:
  static constexpr const char* AP_SSID = "Cabri-G2-Setup";
  static constexpr const char* AP_PASS = "cabrig2g2";

  // Try connecting to saved 2.4 GHz Wi-Fi networks (fast-connect last-used first, then scan).
  bool connectSaved(TabletConfig& cfg, ConfigStore& store, uint32_t timeoutMs = 4500);
  bool isConnected() const;
  String connectedSsid() const;
  String localIp() const;

  // Start Captive Setup AP (192.168.4.1) with Wi-Fi config, Bridge/MSFS/Volume settings, and /ota!
  void startPortal(TabletConfig& cfg, ConfigStore& store);
  void handlePortalClient();
  void stopPortal();
  bool isPortalActive() const { return portalActive_; }
  bool consumeConfigSavedFlag() {
    bool v = configSaved_;
    configSaved_ = false;
    return v;
  }

 private:
  String buildHtmlPage();

  WebServer server_{80};
  DNSServer dns_;
  TabletConfig* cfg_ = nullptr;
  ConfigStore* store_ = nullptr;
  bool portalActive_ = false;
  bool configSaved_ = false;
  bool otaOk_ = false;
  String cachedScanOptions_;
};
