#pragma once

namespace config {
  struct video_t;
}

namespace platf::dxgi {
  // platf::display() opens several candidate capture backends on this thread.
  // Report only the final failed backend's display-specific reason; encoder,
  // D3D device, IPC and access failures must not authorize topology changes.
  inline thread_local bool capture_initialization_display_unavailable = false;

  // Startup can stop waiting while a native display open is still in the
  // driver. That worker keeps its own settings and cannot publish live state.
  struct capture_probe_settings_t {
    const config::video_t &video;
    int log_level;
  };
  inline thread_local const capture_probe_settings_t *capture_probe_settings = nullptr;

  inline const config::video_t &capture_initialization_video_settings(const config::video_t &current) {
    return capture_probe_settings ? capture_probe_settings->video : current;
  }
}
