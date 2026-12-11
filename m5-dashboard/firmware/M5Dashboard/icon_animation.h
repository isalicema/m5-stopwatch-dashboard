#pragma once

#include <cstddef>
#include <cstdint>

enum class DashboardCodexIconMode {
  idle,
  working,
  waiting,
  done,
  failed,
};

inline bool dashboardDeadlinePending(uint32_t now, uint32_t deadline) {
  return deadline != 0 && static_cast<int32_t>(deadline - now) > 0;
}

inline DashboardCodexIconMode selectDashboardCodexIconMode(
    bool connected, int active, int waiting, int errors, bool doneVisible) {
  if (!connected) return DashboardCodexIconMode::idle;
  if (waiting > 0) return DashboardCodexIconMode::waiting;
  if (active > 0) return DashboardCodexIconMode::working;
  if (errors > 0) return DashboardCodexIconMode::failed;
  if (doneVisible) return DashboardCodexIconMode::done;
  return DashboardCodexIconMode::idle;
}

inline size_t dashboardAnimationFrame(uint32_t now, uint32_t intervalMs,
                                      size_t frameCount) {
  if (intervalMs == 0 || frameCount == 0) return 0;
  return static_cast<size_t>(now / intervalMs) % frameCount;
}

inline uint8_t dashboardClaudeScalePercent(size_t frame) {
  constexpr uint8_t scales[] = {92, 95, 99, 104, 108, 104, 99, 95};
  return scales[frame % (sizeof(scales) / sizeof(scales[0]))];
}

constexpr uint32_t kDashboardCompletionFullHoldUntilMs = 2200;
constexpr uint32_t kDashboardCompletionDurationMs = 2600;

constexpr char kAntigravityCompletionProvider = 'G';

struct DashboardCompletionRgb {
  uint8_t red;
  uint8_t green;
  uint8_t blue;
};

struct DashboardCompletionPalette {
  DashboardCompletionRgb background;
  DashboardCompletionRgb accent;
  DashboardCompletionRgb track;
};

inline DashboardCompletionPalette dashboardCompletionPalette(char provider) {
  if (provider == kAntigravityCompletionProvider) {
    return {{7, 16, 21}, {56, 201, 232}, {32, 52, 60}};
  }
  if (provider == 'A') return {{15, 11, 9}, {217, 119, 87}, {54, 42, 37}};
  return {{7, 8, 17}, {95, 103, 255}, {34, 37, 57}};
}

inline const uint16_t *dashboardUnpackCompletionRow(
    const uint16_t *packed, uint16_t *row, size_t width) {
  size_t column = 0;
  while (column < width) {
    const uint16_t control = *packed++;
    const size_t count = control & 0x7FFF;
    if (control & 0x8000) {
      const uint16_t color = *packed++;
      for (size_t index = 0; index < count; ++index) row[column++] = color;
    } else {
      for (size_t index = 0; index < count; ++index) row[column++] = *packed++;
    }
  }
  return packed;
}

struct DashboardAntigravityCompletions {
  uint64_t newest = 0;
  size_t pending = 0;

  void observe(uint64_t sequence, bool live) {
    if (sequence <= newest) return;
    newest = sequence;
    if (live) ++pending;
  }

  bool take() {
    if (pending == 0) return false;
    --pending;
    return true;
  }
};

struct DashboardCompletionAnimationFrame {
  bool visible = false;
  uint16_t ringDegrees = 0;
  int8_t providerIconStep = -1;
  uint16_t successRadius = 0;
  uint8_t intensityPercent = 100;
};

constexpr uint16_t kDashboardCompletionFullRadius = 340;

inline uint16_t dashboardCompletionSmoothPermille(uint32_t elapsed,
                                                  uint32_t duration) {
  if (duration == 0 || elapsed >= duration) return 1000;
  uint64_t t = static_cast<uint64_t>(elapsed) * 1000 / duration;
  return static_cast<uint16_t>(t * t * (3000 - 2 * t) / 1000000);
}

inline DashboardCompletionAnimationFrame dashboardCompletionAnimationFrame(
    uint32_t elapsedMs) {
  DashboardCompletionAnimationFrame frame;
  if (elapsedMs >= kDashboardCompletionDurationMs) return frame;

  frame.visible = true;
  frame.ringDegrees = elapsedMs >= 1000
                          ? 360
                          : static_cast<uint16_t>(elapsedMs * 360 / 1000);

  // The provider icon exits completely before the success check starts. The
  // 150 ms empty beat prevents the first check frames from growing through
  // the icon, which looked like two completion symbols drawn on top of one
  // another on the physical display.
  if (elapsedMs < 650) {
    frame.providerIconStep = 0;
  } else if (elapsedMs < 700) {
    frame.providerIconStep = 1;
  } else if (elapsedMs < 750) {
    frame.providerIconStep = 2;
  } else if (elapsedMs < 800) {
    frame.providerIconStep = 3;
  } else if (elapsedMs < 850) {
    frame.providerIconStep = 4;
  }

  if (elapsedMs >= 1000 && elapsedMs < 1140) {
    frame.successRadius =
        static_cast<uint16_t>((elapsedMs - 1000) * 64 / 140);
  } else if (elapsedMs < 1230 && elapsedMs >= 1140) {
    frame.successRadius =
        static_cast<uint16_t>(64 - (elapsedMs - 1140) * 6 / 90);
  } else if (elapsedMs >= 1230 && elapsedMs < 1700) {
    uint16_t smooth =
        dashboardCompletionSmoothPermille(elapsedMs - 1230, 470);
    frame.successRadius = static_cast<uint16_t>(
        58 + (kDashboardCompletionFullRadius - 58) * smooth / 1000);
  } else if (elapsedMs >= 1700) {
    frame.successRadius = kDashboardCompletionFullRadius;
    // Keep the full-screen check fully visible on the physical AMOLED before
    // fading it. The old 300 ms immediate fade was shorter than a reliably
    // perceived full-frame phase once rendering and display transfer time
    // were included, so the animation appeared to stop at the small check.
    if (elapsedMs >= kDashboardCompletionFullHoldUntilMs) {
      frame.intensityPercent = static_cast<uint8_t>(
          (kDashboardCompletionDurationMs - elapsedMs) * 100 /
          (kDashboardCompletionDurationMs -
           kDashboardCompletionFullHoldUntilMs));
    }
  }
  return frame;
}
