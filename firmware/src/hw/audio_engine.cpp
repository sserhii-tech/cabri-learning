#include "audio_engine.h"

#include <math.h>
#include "pins.h"

using namespace CabriPins;

bool AudioEngine::begin(int volumePct, bool enabled) {
  volumePct_ = constrain(volumePct, 0, 100);
  enabled_ = enabled;

  pinMode(AMP_SD, OUTPUT);
  digitalWrite(AMP_SD, LOW);

  if (wavBuf_ == nullptr) {
    wavBuf_ = static_cast<uint8_t*>(ps_malloc(WAV_HEADER_BYTES + MAX_PTT_SAMPLES * sizeof(int16_t)));
  }

  // --- I2S1 TX: DFR0954 (MAX98357A) 16-bit Stereo (mono duplicated L+R) ---
  i2s_chan_config_t txCfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
  txCfg.auto_clear = true;
  if (i2s_new_channel(&txCfg, &txChan_, nullptr) == ESP_OK) {
    i2s_std_config_t txStd = {
      .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE_HZ),
      .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_16BIT, I2S_SLOT_MODE_STEREO),
      .gpio_cfg = {
        .mclk = I2S_GPIO_UNUSED,
        .bclk = static_cast<gpio_num_t>(AMP_BCLK),
        .ws   = static_cast<gpio_num_t>(AMP_LRC),
        .dout = static_cast<gpio_num_t>(AMP_DIN),
        .din  = I2S_GPIO_UNUSED,
        .invert_flags = { false, false, false },
      },
    };
    if (i2s_channel_init_std_mode(txChan_, &txStd) == ESP_OK &&
        i2s_channel_enable(txChan_) == ESP_OK) {
      ampOk_ = true;
    }
  }

  // --- I2S0 RX: Adafruit ICS-43434 (24-bit in 32-bit Philips, Left slot, SEL=GND) ---
  i2s_chan_config_t rxCfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_0, I2S_ROLE_MASTER);
  if (i2s_new_channel(&rxCfg, nullptr, &rxChan_) == ESP_OK) {
    i2s_std_config_t rxStd = {
      .clk_cfg  = I2S_STD_CLK_DEFAULT_CONFIG(AUDIO_SAMPLE_RATE_HZ),
      .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
      .gpio_cfg = {
        .mclk = I2S_GPIO_UNUSED,
        .bclk = static_cast<gpio_num_t>(MIC_BCLK),
        .ws   = static_cast<gpio_num_t>(MIC_WS),
        .dout = I2S_GPIO_UNUSED,
        .din  = static_cast<gpio_num_t>(MIC_DOUT),
        .invert_flags = { false, false, false },
      },
    };
    rxStd.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;
    if (i2s_channel_init_std_mode(rxChan_, &rxStd) == ESP_OK &&
        i2s_channel_enable(rxChan_) == ESP_OK) {
      micOk_ = true;
    }
  }
  return ampOk_ && micOk_;
}

void AudioEngine::shutdown() {
  digitalWrite(AMP_SD, LOW);
}

void AudioEngine::setVolume(int volumePct, bool enabled) {
  volumePct_ = constrain(volumePct, 0, 100);
  enabled_ = enabled;
}

void AudioEngine::writeSilenceMs(uint32_t ms) {
  if (!ampOk_ || txChan_ == nullptr) return;
  int16_t zeros[256 * 2] = {0};
  size_t total = (AUDIO_SAMPLE_RATE_HZ * ms) / 1000;
  size_t sent = 0;
  while (sent < total) {
    size_t n = min(static_cast<size_t>(256), total - sent);
    size_t written = 0;
    i2s_channel_write(txChan_, zeros, n * 4, &written, pdMS_TO_TICKS(200));
    sent += n;
  }
}

void AudioEngine::playTone(float freqHz, uint32_t durationMs, float gainScale) {
  if (!ampOk_ || txChan_ == nullptr || !isEnabled()) return;

  digitalWrite(AMP_SD, HIGH);
  writeSilenceMs(30); // Let MAX98357A wake and lock PLL cleanly

  const size_t totalSamples = (AUDIO_SAMPLE_RATE_HZ * durationMs) / 1000;
  const float vol = (volumePct_ / 100.0f) * gainScale;
  int16_t chunk[256 * 2];
  size_t produced = 0;

  while (produced < totalSamples) {
    size_t n = min(static_cast<size_t>(256), totalSamples - produced);
    for (size_t i = 0; i < n; ++i) {
      size_t idx = produced + i;
      float env = 1.0f;
      if (idx < 96) env = static_cast<float>(idx) / 96.0f;
      else if (totalSamples - idx < 96) env = static_cast<float>(totalSamples - idx) / 96.0f;
      float s = sinf(2.0f * PI * freqHz * static_cast<float>(idx) / AUDIO_SAMPLE_RATE_HZ);
      int16_t sample = static_cast<int16_t>(s * 28000.0f * vol * env);
      chunk[2 * i]     = sample;
      chunk[2 * i + 1] = sample;
    }
    size_t written = 0;
    i2s_channel_write(txChan_, chunk, n * 4, &written, pdMS_TO_TICKS(200));
    produced += n;
  }

  writeSilenceMs(95); // Drain DMA cleanly before shutting down amp
  digitalWrite(AMP_SD, LOW);
}

void AudioEngine::playChime(ChimeKind kind) {
  if (!isEnabled()) return;
  switch (kind) {
    case ChimeKind::TICK:
      playTone(1200.0f, 32, 0.20f);
      break;
    case ChimeKind::SELECT:
      playTone(880.0f, 55, 0.25f);
      break;
    case ChimeKind::CORRECT:
      playTone(660.0f, 80, 0.26f);
      playTone(990.0f, 120, 0.28f);
      break;
    case ChimeKind::INCORRECT:
      playTone(330.0f, 100, 0.26f);
      playTone(240.0f, 150, 0.26f);
      break;
    case ChimeKind::PTT_ON:
      playTone(1050.0f, 55, 0.26f);
      break;
    case ChimeKind::PTT_OFF:
      playTone(780.0f, 55, 0.26f);
      break;
    case ChimeKind::COMPLETE:
    case ChimeKind::STARTUP:
      playTone(523.25f, 110, 0.24f);
      playTone(659.25f, 110, 0.24f);
      playTone(783.99f, 170, 0.26f);
      break;
    case ChimeKind::WARNING:
      playTone(1320.0f, 90, 0.34f);
      playTone(980.0f, 90, 0.34f);
      break;
  }
}

void AudioEngine::playBirthdayMelody(std::function<void(int)> onNoteCb) {
  // Classic "Happy Birthday to You" in C major (gentle warm sine + 2nd harmonic)
  struct Note {
    float freq;
    uint16_t ms;
    uint16_t gapMs;
  };
  static constexpr Note kSong[] = {
      {392.00f, 220, 40},  {392.00f, 160, 40},  {440.00f, 380, 60},  {392.00f, 380, 60},
      {523.25f, 380, 60},  {493.88f, 680, 120},
      {392.00f, 220, 40},  {392.00f, 160, 40},  {440.00f, 380, 60},  {392.00f, 380, 60},
      {587.33f, 380, 60},  {523.25f, 680, 120},
      {392.00f, 220, 40},  {392.00f, 160, 40},  {783.99f, 380, 60},  {659.25f, 380, 60},
      {523.25f, 380, 60},  {493.88f, 380, 60},  {440.00f, 620, 120},
      {698.46f, 220, 40},  {698.46f, 160, 40},  {659.25f, 380, 60},  {523.25f, 380, 60},
      {587.33f, 380, 60},  {523.25f, 820, 40},
  };

  if (!ampOk_ || txChan_ == nullptr || !isEnabled()) {
    // Still cycle LED callback briefly even if muted
    if (onNoteCb) {
      for (int i = 0; i < 8; ++i) {
        onNoteCb(i);
        delay(120);
      }
    }
    return;
  }

  digitalWrite(AMP_SD, HIGH);
  writeSilenceMs(35);

  const float vol = (volumePct_ / 100.0f) * 0.28f;
  int16_t chunk[256 * 2];
  constexpr int kCount = sizeof(kSong) / sizeof(kSong[0]);

  for (int idx = 0; idx < kCount; ++idx) {
    if (onNoteCb) onNoteCb(idx);
    const size_t totalSamples = (AUDIO_SAMPLE_RATE_HZ * kSong[idx].ms) / 1000;
    size_t produced = 0;
    while (produced < totalSamples) {
      size_t n = min(static_cast<size_t>(256), totalSamples - produced);
      for (size_t i = 0; i < n; ++i) {
        size_t sIdx = produced + i;
        float env = 1.0f;
        if (sIdx < 160) env = static_cast<float>(sIdx) / 160.0f;
        else if (totalSamples - sIdx < 240) env = static_cast<float>(totalSamples - sIdx) / 240.0f;
        float t = static_cast<float>(sIdx) / AUDIO_SAMPLE_RATE_HZ;
        float wave = 0.82f * sinf(2.0f * PI * kSong[idx].freq * t) +
                     0.18f * sinf(4.0f * PI * kSong[idx].freq * t);
        int16_t sample = static_cast<int16_t>(wave * 28000.0f * vol * env);
        chunk[2 * i]     = sample;
        chunk[2 * i + 1] = sample;
      }
      size_t written = 0;
      i2s_channel_write(txChan_, chunk, n * 4, &written, pdMS_TO_TICKS(200));
      produced += n;
    }
    writeSilenceMs(kSong[idx].gapMs);
  }

  writeSilenceMs(110);
  digitalWrite(AMP_SD, LOW);
}

void AudioEngine::beginPcmStream() {
  if (!ampOk_ || txChan_ == nullptr || !isEnabled()) return;
  digitalWrite(AMP_SD, HIGH);
  writeSilenceMs(35);
}

void AudioEngine::writePcmStreamChunk(const int16_t* samples, size_t count) {
  if (!ampOk_ || txChan_ == nullptr || !isEnabled() || samples == nullptr || count == 0) return;
  const float vol = volumePct_ / 100.0f;
  int16_t stereo[256 * 2];
  size_t idx = 0;
  while (idx < count) {
    size_t n = min(static_cast<size_t>(256), count - idx);
    for (size_t i = 0; i < n; ++i) {
      int32_t scaled = static_cast<int32_t>(samples[idx + i] * vol);
      int16_t s = static_cast<int16_t>(constrain(scaled, -32767, 32767));
      stereo[2 * i]     = s;
      stereo[2 * i + 1] = s;
    }
    size_t written = 0;
    i2s_channel_write(txChan_, stereo, n * 4, &written, pdMS_TO_TICKS(250));
    idx += n;
  }
}

void AudioEngine::endPcmStream() {
  if (!ampOk_ || txChan_ == nullptr) return;
  writeSilenceMs(110);
  digitalWrite(AMP_SD, LOW);
}

void AudioEngine::playPcm16Mono(const int16_t* samples, size_t count) {
  if (!isEnabled() || samples == nullptr || count == 0) return;
  beginPcmStream();
  writePcmStreamChunk(samples, count);
  endPcmStream();
}

void AudioEngine::writeWavHeader(uint8_t* dst, uint32_t pcmBytes, uint32_t sampleRate) {
  auto put32 = [](uint8_t* p, uint32_t v) {
    p[0] = v & 0xFF;
    p[1] = (v >> 8) & 0xFF;
    p[2] = (v >> 16) & 0xFF;
    p[3] = (v >> 24) & 0xFF;
  };
  auto put16 = [](uint8_t* p, uint16_t v) {
    p[0] = v & 0xFF;
    p[1] = (v >> 8) & 0xFF;
  };
  memcpy(dst + 0, "RIFF", 4);
  put32(dst + 4, 36 + pcmBytes);
  memcpy(dst + 8, "WAVE", 4);
  memcpy(dst + 12, "fmt ", 4);
  put32(dst + 16, 16);
  put16(dst + 20, 1); // PCM
  put16(dst + 22, 1); // Mono
  put32(dst + 24, sampleRate);
  put32(dst + 28, sampleRate * 2);
  put16(dst + 32, 2);
  put16(dst + 34, 16);
  memcpy(dst + 36, "data", 4);
  put32(dst + 40, pcmBytes);
}

size_t AudioEngine::recordWavToPsram(std::function<bool()> shouldContinue, float& outDurationSec) {
  return recordPcmStream(std::move(shouldContinue), nullptr, outDurationSec);
}

size_t AudioEngine::recordPcmStream(std::function<bool()> shouldContinue,
                                    std::function<void(const int16_t*, size_t)> onChunk,
                                    float& outDurationSec) {
  outDurationSec = 0.0f;
  if (!micOk_ || rxChan_ == nullptr || wavBuf_ == nullptr) return 0;

  int16_t* pcmOut = reinterpret_cast<int16_t*>(wavBuf_ + WAV_HEADER_BYTES);
  int32_t rawBuf[256];
  int16_t streamBuf[1024]; // 64 ms @ 16 kHz (2,048 bytes)
  size_t streamFill = 0;

  // Discard ~60 ms while ICS-43434 wakes up
  for (int i = 0; i < 4; ++i) {
    size_t br = 0;
    i2s_channel_read(rxChan_, rawBuf, sizeof(rawBuf), &br, pdMS_TO_TICKS(100));
  }

  size_t recorded = 0;
  float dcPrevX = 0.0f;
  float dcPrevY = 0.0f;

  while (recorded < MAX_PTT_SAMPLES && shouldContinue()) {
    size_t bytesRead = 0;
    esp_err_t err = i2s_channel_read(rxChan_, rawBuf, sizeof(rawBuf), &bytesRead, pdMS_TO_TICKS(100));
    if (err != ESP_OK || bytesRead == 0) continue;

    size_t frames = bytesRead / sizeof(int32_t);
    for (size_t i = 0; i < frames && recorded < MAX_PTT_SAMPLES; ++i) {
      float x = static_cast<float>(rawBuf[i] >> 14); // 24-bit in 32-bit slot with ~4x digital gain
      float y = x - dcPrevX + 0.995f * dcPrevY;
      dcPrevX = x;
      dcPrevY = y;
      int16_t s = static_cast<int16_t>(constrain(static_cast<int32_t>(y), -32767, 32767));
      pcmOut[recorded++] = s;
      if (onChunk) {
        streamBuf[streamFill++] = s;
        if (streamFill >= 1024) {
          onChunk(streamBuf, streamFill);
          streamFill = 0;
        }
      }
    }
  }
  if (onChunk && streamFill > 0) {
    onChunk(streamBuf, streamFill);
  }

  uint32_t pcmBytes = static_cast<uint32_t>(recorded * sizeof(int16_t));
  writeWavHeader(wavBuf_, pcmBytes, AUDIO_SAMPLE_RATE_HZ);
  outDurationSec = static_cast<float>(recorded) / AUDIO_SAMPLE_RATE_HZ;
  return WAV_HEADER_BYTES + pcmBytes;
}
