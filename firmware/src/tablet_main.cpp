#include <Arduino.h>

#include "ui/tablet_app.h"

namespace {
TabletApp gApp;
}

void setup() {
  Serial.begin(115200);
  // CRITICAL: prevent ESP32-S3 USB-CDC from blocking when plugged into PC without serial monitor!
  Serial.setTxTimeoutMs(0);
  delay(200);

  gApp.begin();
}

void loop() {
  gApp.loop();
}
