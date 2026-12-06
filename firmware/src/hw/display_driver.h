#pragma once

#include <Arduino.h>
#include <GxEPD2_BW.h>

class DisplayDriver {
 public:
  static constexpr int PANEL_W = 800;
  static constexpr int PANEL_H = 480;
  static constexpr size_t FRAME_1BIT_BYTES = (PANEL_W * PANEL_H) / 8;  // 48,000 B
  static constexpr size_t FRAME_4GRAY_BYTES = (PANEL_W * PANEL_H) / 4; // 96,000 B
  static constexpr int FULL_REFRESH_INTERVAL = 8;

  bool begin();
  void powerOffAndHibernate();

  // Render pre-packed frames directly from cabri-bridge or LittleFS offline cache.
  // Supports both 1-bit (48,000 B) and 4-gray (96,000 B, Bayer-dithered cleanly to 1-bit).
  void drawPackedFrame(const uint8_t* data, size_t len, bool is4Gray, bool forceFull = false);

  // Quick 0.4s partial status banner / toast overlay along bottom of panel
  void drawToast(const String& message);

  // Crisp full-screen info / splash / error / QR setup cards
  void drawStatusCard(const String& title, const String& line1, const String& line2 = "",
                      const String& footer = "");
  void drawWifiSetupQr(const String& apSsid, const String& apPass, const String& ipStr);

  // Access underlying GxEPD2 canvas for native Live Coach 4-axis avionics UI
  using PanelType = GxEPD2_750_GDEY075T7;
  using DisplayType = GxEPD2_BW<PanelType, 120>;
  DisplayType& raw() { return display_; }

  void resetPartialCounter() { partialCount_ = 0; }
  bool shouldForceFull() const { return partialCount_ >= FULL_REFRESH_INTERVAL; }
  void notePartialRefresh() { ++partialCount_; }

 private:
  DisplayType display_{PanelType(10, 11, 12, 13)};
  uint8_t* ditherBuf_ = nullptr; // 48,000 B in PSRAM for 4gray -> 1bit conversion
  int partialCount_ = 0;
  bool initialized_ = false;
};
