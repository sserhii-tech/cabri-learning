#pragma once

#include <Arduino.h>
#include <Preferences.h>
#include <vector>

struct SavedWifiNet {
  String ssid;
  String pass;
};

struct TabletConfig {
  String bridgeUrl = "https://cabri.oliebol.synology.me";
  String bridgeLanUrl = "";      // Optional home-LAN HTTP URL (e.g. http://192.168.178.10:8742)
  String deviceToken = "";
  String profileId = "alice";
  String msfsUrl = "";           // e.g. http://192.168.1.100:8765 (msfs-companion --lan)
  String orientation = "portrait";
  int volumePct = 70;            // 0..100 (0 = muted)
  bool soundEnabled = true;
  bool giftModeArmed = false;    // One-shot: wakes straight into Yasha's Birthday Card + melody!
  int lastWifiIdx = 0;
  std::vector<SavedWifiNet> wifiNets;
};

class ConfigStore {
 public:
  static constexpr int MAX_WIFI_NETS = 10;

  void load(TabletConfig& cfg) {
    Preferences prefs;
    if (!prefs.begin("cabri_cfg", true)) return;

    cfg.bridgeUrl    = prefs.getString("bridge_url", cfg.bridgeUrl);
    cfg.bridgeLanUrl = prefs.getString("bridge_lan", "");
    cfg.deviceToken  = prefs.getString("dev_token", "");
    cfg.profileId    = prefs.getString("profile_id", "alice");
    cfg.msfsUrl      = prefs.getString("msfs_url", "");
    cfg.orientation  = prefs.getString("orient", "portrait");
    cfg.volumePct    = constrain(prefs.getInt("vol_pct", 70), 0, 100);
    cfg.soundEnabled = prefs.getBool("sound_on", true);
    cfg.giftModeArmed = prefs.getBool("gift_armed", false);
    cfg.lastWifiIdx  = prefs.getInt("wifi_last", 0);

    cfg.wifiNets.clear();
    int count = constrain(prefs.getInt("wifi_cnt", 0), 0, MAX_WIFI_NETS);
    for (int i = 0; i < count; ++i) {
      String sKey = "ws_" + String(i);
      String pKey = "wp_" + String(i);
      String ssid = prefs.getString(sKey.c_str(), "");
      String pass = prefs.getString(pKey.c_str(), "");
      if (!ssid.isEmpty()) {
        cfg.wifiNets.push_back({ssid, pass});
      }
    }
    prefs.end();
  }

  void save(const TabletConfig& cfg) {
    Preferences prefs;
    if (!prefs.begin("cabri_cfg", false)) return;

    prefs.putString("bridge_url", cfg.bridgeUrl);
    prefs.putString("bridge_lan", cfg.bridgeLanUrl);
    prefs.putString("dev_token", cfg.deviceToken);
    prefs.putString("profile_id", cfg.profileId);
    prefs.putString("msfs_url", cfg.msfsUrl);
    prefs.putString("orient", cfg.orientation);
    prefs.putInt("vol_pct", constrain(cfg.volumePct, 0, 100));
    prefs.putBool("sound_on", cfg.soundEnabled);
    prefs.putBool("gift_armed", cfg.giftModeArmed);
    prefs.putInt("wifi_last", cfg.lastWifiIdx);

    int count = min(static_cast<int>(cfg.wifiNets.size()), MAX_WIFI_NETS);
    prefs.putInt("wifi_cnt", count);
    for (int i = 0; i < count; ++i) {
      String sKey = "ws_" + String(i);
      String pKey = "wp_" + String(i);
      prefs.putString(sKey.c_str(), cfg.wifiNets[i].ssid);
      prefs.putString(pKey.c_str(), cfg.wifiNets[i].pass);
    }
    prefs.end();
  }

  void addOrUpdateWifi(TabletConfig& cfg, const String& ssid, const String& pass) {
    if (ssid.isEmpty()) return;
    for (size_t i = 0; i < cfg.wifiNets.size(); ++i) {
      if (cfg.wifiNets[i].ssid == ssid) {
        cfg.wifiNets[i].pass = pass;
        cfg.lastWifiIdx = static_cast<int>(i);
        save(cfg);
        return;
      }
    }
    if (static_cast<int>(cfg.wifiNets.size()) >= MAX_WIFI_NETS) {
      cfg.wifiNets.erase(cfg.wifiNets.begin());
    }
    cfg.wifiNets.push_back({ssid, pass});
    cfg.lastWifiIdx = static_cast<int>(cfg.wifiNets.size()) - 1;
    save(cfg);
  }
};
