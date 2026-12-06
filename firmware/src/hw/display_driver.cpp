#include "display_driver.h"

#include <SPI.h>
#include <Fonts/FreeSansBold12pt7b.h>
#include <Fonts/FreeSansBold9pt7b.h>
#include <Fonts/FreeMonoBold9pt7b.h>
#include <qrcode.h>

#include "pins.h"

using namespace CabriPins;

bool DisplayDriver::begin() {
  if (ditherBuf_ == nullptr) {
    ditherBuf_ = static_cast<uint8_t*>(ps_malloc(FRAME_1BIT_BYTES));
    if (ditherBuf_ == nullptr) {
      ditherBuf_ = static_cast<uint8_t*>(malloc(FRAME_1BIT_BYTES));
    }
  }

  pinMode(EPD_PWR, OUTPUT);
  digitalWrite(EPD_PWR, HIGH);
  delay(80); // Settle Waveshare HAT Rev2.3 RT9193-33 LDO & TXS0108E cleanly on battery

  // Explicit SPI begin without MISO; AudioEngine binds IO16 after DisplayDriver::begin()!
  SPI.begin(EPD_SCK, -1, EPD_MOSI, EPD_CS);
  // CRITICAL: 2 ms reset pulse required by Waveshare HAT clever reset circuit!
  display_.init(0, true, 2, false);
  display_.setRotation(0); // Physical 800x480 landscape panel
  initialized_ = true;
  partialCount_ = 0;
  return true;
}

void DisplayDriver::powerOffAndHibernate() {
  if (initialized_) {
    display_.hibernate();
  }
  digitalWrite(EPD_PWR, LOW);
}

void DisplayDriver::drawPackedFrame(const uint8_t* data, size_t len, bool is4Gray, bool forceFull) {
  if (!initialized_ || data == nullptr) return;

  const uint8_t* frame1Bit = data;
  if (is4Gray) {
    if (len < FRAME_4GRAY_BYTES || ditherBuf_ == nullptr) return;
    // Ordered 2x2 Bayer dither of 2-bit 4-gray (0=black, 1=dark, 2=light, 3=white)
    // Produces crisp aviation map shading with zero flicker on 1-bit fast/full LUTs.
    static constexpr uint8_t BAYER2X2[2][2] = {
      { 1, 3 },
      { 2, 0 },
    };
    memset(ditherBuf_, 0, FRAME_1BIT_BYTES);
    for (int y = 0; y < PANEL_H; ++y) {
      const uint8_t* rowIn = data + static_cast<size_t>(y) * (PANEL_W / 4);
      uint8_t* rowOut = ditherBuf_ + static_cast<size_t>(y) * (PANEL_W / 8);
      for (int x = 0; x < PANEL_W; ++x) {
        uint8_t packed = rowIn[x >> 2];
        uint8_t shift = static_cast<uint8_t>(6 - ((x & 3) << 1));
        uint8_t level = (packed >> shift) & 0x03; // 0..3
        bool isWhite = (level == 3) || (level > 0 && level > BAYER2X2[y & 1][x & 1]);
        if (isWhite) {
          rowOut[x >> 3] |= static_cast<uint8_t>(0x80 >> (x & 7));
        }
      }
    }
    frame1Bit = ditherBuf_;
  } else {
    if (len < FRAME_1BIT_BYTES) return;
  }

  bool doFull = forceFull || is4Gray || (partialCount_ >= FULL_REFRESH_INTERVAL);
  display_.epd2.writeImage(frame1Bit, 0, 0, PANEL_W, PANEL_H, false, false, false);
  if (doFull) {
    display_.epd2.refresh(false);
    partialCount_ = 0;
  } else {
    display_.epd2.refresh(true);
    ++partialCount_;
  }
  display_.epd2.writeImageAgain(frame1Bit, 0, 0, PANEL_W, PANEL_H, false, false, false);
  display_.epd2.powerOff();
}

void DisplayDriver::drawToast(const String& message) {
  if (!initialized_) return;
  // Partial-refresh crisp toast box centered near bottom of 800x480 panel
  const int bx = 120;
  const int by = 416;
  const int bw = 560;
  const int bh = 48;
  display_.setRotation(0);
  display_.setPartialWindow(bx, by, bw, bh);
  display_.firstPage();
  do {
    display_.fillRect(bx, by, bw, bh, GxEPD_BLACK);
    display_.drawRect(bx + 2, by + 2, bw - 4, bh - 4, GxEPD_WHITE);
    display_.setTextColor(GxEPD_WHITE);
    display_.setFont(&FreeSansBold9pt7b);
    int16_t tbx, tby;
    uint16_t tbw, tbh;
    display_.getTextBounds(message, 0, 0, &tbx, &tby, &tbw, &tbh);
    int tx = bx + max(12, (bw - static_cast<int>(tbw)) / 2);
    int ty = by + (bh + static_cast<int>(tbh)) / 2 - 2;
    display_.setCursor(tx, ty);
    display_.print(message);
  } while (display_.nextPage());
  ++partialCount_;
}

void DisplayDriver::drawStatusCard(const String& title, const String& line1, const String& line2,
                                   const String& footer) {
  if (!initialized_) return;
  display_.setRotation(0);
  display_.setFullWindow();
  display_.firstPage();
  do {
    display_.fillScreen(GxEPD_WHITE);
    display_.drawRect(8, 8, PANEL_W - 16, PANEL_H - 16, GxEPD_BLACK);
    display_.fillRect(8, 8, PANEL_W - 16, 56, GxEPD_BLACK);
    display_.setTextColor(GxEPD_WHITE);
    display_.setFont(&FreeSansBold12pt7b);
    display_.setCursor(26, 44);
    display_.print(title);

    display_.setTextColor(GxEPD_BLACK);
    display_.setFont(&FreeSansBold12pt7b);
    display_.setCursor(32, 160);
    display_.print(line1);

    if (!line2.isEmpty()) {
      display_.setFont(&FreeMonoBold9pt7b);
      display_.setCursor(32, 220);
      display_.print(line2);
    }

    if (!footer.isEmpty()) {
      display_.drawFastHLine(24, PANEL_H - 64, PANEL_W - 48, GxEPD_BLACK);
      display_.setFont(&FreeSansBold9pt7b);
      display_.setCursor(32, PANEL_H - 32);
      display_.print(footer);
    }
  } while (display_.nextPage());
  partialCount_ = 0;
}

void DisplayDriver::drawWifiSetupQr(const String& apSsid, const String& apPass, const String& ipStr) {
  if (!initialized_) return;
  String qrPayload = "WIFI:T:WPA;S:" + apSsid + ";P:" + apPass + ";;";

  QRCode qrcode;
  uint8_t qrcodeData[qrcode_getBufferSize(4)];
  qrcode_initText(&qrcode, qrcodeData, 4, ECC_LOW, qrPayload.c_str());

  display_.setRotation(0);
  display_.setFullWindow();
  display_.firstPage();
  do {
    display_.fillScreen(GxEPD_WHITE);
    display_.fillRect(0, 0, PANEL_W, 56, GxEPD_BLACK);
    display_.setTextColor(GxEPD_WHITE);
    display_.setFont(&FreeSansBold12pt7b);
    display_.setCursor(24, 38);
    display_.print("CABRI G2  //  WI-FI, BRIDGE & OTA SETUP");

    // Draw scannable QR code on left half
    const int scale = 8;
    const int qrPx = qrcode.size * scale;
    const int qx0 = 44;
    const int qy0 = 88 + max(0, (320 - qrPx) / 2);
    display_.drawRect(qx0 - 10, qy0 - 10, qrPx + 20, qrPx + 20, GxEPD_BLACK);
    for (uint8_t y = 0; y < qrcode.size; ++y) {
      for (uint8_t x = 0; x < qrcode.size; ++x) {
        if (qrcode_getModule(&qrcode, x, y)) {
          display_.fillRect(qx0 + x * scale, qy0 + y * scale, scale, scale, GxEPD_BLACK);
        }
      }
    }

    // Instructions on right half
    const int rx = 380;
    display_.setTextColor(GxEPD_BLACK);
    display_.setFont(&FreeSansBold12pt7b);
    display_.setCursor(rx, 118);
    display_.print("1. Scan QR with Phone");

    display_.setFont(&FreeMonoBold9pt7b);
    display_.setCursor(rx, 158);
    display_.print("SSID: ");
    display_.print(apSsid);
    display_.setCursor(rx, 186);
    display_.print("PASS: ");
    display_.print(apPass);

    display_.setFont(&FreeSansBold12pt7b);
    display_.setCursor(rx, 242);
    display_.print("2. Open Setup Page");
    display_.setFont(&FreeMonoBold9pt7b);
    display_.setCursor(rx, 278);
    display_.print("http://");
    display_.print(ipStr);

    display_.setFont(&FreeSansBold9pt7b);
    display_.setCursor(rx, 328);
    display_.print("Configure:");
    display_.setFont(&FreeMonoBold9pt7b);
    display_.setCursor(rx, 356);
    display_.print("- 2.4 GHz Wi-Fi (up to 10)");
    display_.setCursor(rx, 380);
    display_.print("- Bridge URL, Token & Profile");
    display_.setCursor(rx, 404);
    display_.print("- MSFS PC URL (:8765) & Volume");
    display_.setCursor(rx, 428);
    display_.print("- Wireless Firmware OTA (/ota)");

    display_.drawFastHLine(20, PANEL_H - 36, PANEL_W - 40, GxEPD_BLACK);
    display_.setFont(&FreeSansBold9pt7b);
    display_.setCursor(24, PANEL_H - 12);
    display_.print("Press HOME or EC11 knob to exit Setup Portal and reconnect.");
  } while (display_.nextPage());
  partialCount_ = 0;
}
