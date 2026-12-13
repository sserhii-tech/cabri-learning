#pragma once

#include <Arduino.h>
#include <driver/i2s_std.h>
#include <functional>

enum class ChimeKind {
  TICK,
  SELECT,
  CORRECT,
  INCORRECT,
  PTT_ON,
  PTT_OFF,
  COMPLETE,
  WARNING,
  STARTUP,
};

class AudioEngine {
 public:
  static constexpr size_t MAX_PTT_SECONDS = 30;
  static constexpr size_t MAX_PTT_SAMPLES = 16000 * MAX_PTT_SECONDS; // 480,000 samples (~960 KB PSRAM)
  static constexpr size_t WAV_HEADER_BYTES = 44;

  // Must be called AFTER DisplayDriver::begin() so IO16 stays dedicated to I2S0 RX!
  bool begin(int volumePct = 70, bool enabled = true);
  void shutdown();

  void setVolume(int volumePct, bool enabled = true);
  int volumePct() const { return volumePct_; }
  bool isEnabled() const { return enabled_ && volumePct_ > 0; }

  void playChime(ChimeKind kind);
  void playTone(float freqHz, uint32_t durationMs, float gainScale = 0.25f);
  void playBirthdayMelody(std::function<void(int)> onNoteCb = nullptr);

  // Stream raw 16 kHz 16-bit signed mono PCM directly to MAX98357A speaker
  void playPcm16Mono(const int16_t* samples, size_t count);
  void beginPcmStream();
  void writePcmStreamChunk(const int16_t* samples, size_t count);
  void endPcmStream();

  // Record from ICS-43434 into PSRAM WAV buffer while shouldContinue() returns true (up to 30 s).
  // Returns total WAV byte length (44 + pcmBytes), or 0 on failure.
  size_t recordWavToPsram(std::function<bool()> shouldContinue, float& outDurationSec);
  // Same capture into wavBuf_, plus streams 64 ms (1,024-sample) 16 kHz mono PCM chunks via onChunk
  // while recording so Live Radio WebSocket can transmit in real time with automatic WAV fallback.
  size_t recordPcmStream(std::function<bool()> shouldContinue,
                         std::function<void(const int16_t*, size_t)> onChunk,
                         float& outDurationSec);
  const uint8_t* wavBuffer() const { return wavBuf_; }

 private:
  void writeSilenceMs(uint32_t ms);
  static void writeWavHeader(uint8_t* dst, uint32_t pcmBytes, uint32_t sampleRate);

  i2s_chan_handle_t rxChan_ = nullptr;
  i2s_chan_handle_t txChan_ = nullptr;
  bool micOk_ = false;
  bool ampOk_ = false;
  int volumePct_ = 70;
  bool enabled_ = true;

  uint8_t* wavBuf_ = nullptr; // 44 + 960,000 bytes in 8 MB OPI PSRAM
};
