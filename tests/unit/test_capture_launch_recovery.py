#!/usr/bin/env python3
"""Execute production capture classification and launch recovery at inert OS seams."""
import argparse
import re
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--compiler', default='g++')
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]


def function(source, signature):
    start = source.index(signature)
    brace = source.index('{', start)
    depth, end = 1, brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


common = r'''
#include <algorithm>
#include <cassert>
#include <chrono>
#include <functional>
#include <memory>
#include <mutex>
#include <new>
#include <optional>
#include <sstream>
#include <stop_token>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>
#define BOOST_LOG(level) std::ostringstream()
namespace platf {
struct adapter_id_t { int high_part; unsigned low_part; bool operator==(const adapter_id_t &) const = default; };
}
namespace video {
enum class capture_probe_result_e { ready, display_unavailable, capture_failed, no_frame, encoder_unavailable };
enum class capture_source_e { active_output, exact_output };
struct config_t { int width{}, height{}, framerate{}, framerateX100{}, dynamicRange{};
 capture_source_e capture_source = capture_source_e::active_output; std::optional<std::string> capture_output;
 std::stop_token capture_probe_stop {}; };
using encoder_probe_adapter_hint_lease_t = unsigned;
}
'''
classification = common + r'''
#include "src/platform/windows/capture_initialization.h"
namespace display_device {
enum class DisplayRecoveryBehavior { Skip };
struct DisplayRecoveryBehaviorGuard { explicit DisplayRecoveryBehaviorGuard(DisplayRecoveryBehavior) {} };
std::stop_source *cancel_name_lookup = nullptr;
auto map_output_name(const std::string &output) {
  if (cancel_name_lookup) { cancel_name_lookup->request_stop(); return std::string {}; }
  return output;
}
std::optional<std::string> pinned_display_name = "physical-pin";
std::stop_source *cancel_identity_lookup = nullptr;
int identity_lookups_before_stop = 0;
auto active_display_name_for_device_id(const std::string &id) {
  assert(id == "physical-id");
  if (cancel_identity_lookup && --identity_lookups_before_stop == 0) cancel_identity_lookup->request_stop();
  return pinned_display_name;
}
}
namespace boost { bool iequals(const std::string &a, const std::string &b) { return a == b; } }
namespace platf {
enum class capture_e { ok, timeout, interrupted, reinit, error };
struct display_t {
 static inline int live = 0;
 display_t() { ++live; }
 ~display_t() { --live; }
 std::optional<adapter_id_t> capture_adapter_id() const { return adapter_id_t{1, 2}; }
 capture_e probe_capture_ready(std::stop_token stop) const {
  if (reinit_once) {
    reinit_once = false;
    if (renumber_on_reinit) display_device::pinned_display_name = "renumbered";
    if (withdraw_on_reinit) display_device::pinned_display_name.reset();
    return capture_e::reinit;
  }
  return stop.stop_requested() ? capture_e::interrupted : readiness;
 }
 static inline capture_e readiness = capture_e::ok;
 static inline bool reinit_once = false, renumber_on_reinit = false, withdraw_on_reinit = false;
};
struct mem_type_e { static constexpr int dxgi = 1; };
bool capture_opens = false, missing = true;
int attempts = 0;
std::string attempted_output;
std::optional<adapter_id_t> attempted_adapter;
std::stop_source *cancel_open = nullptr;
auto display(int, const std::string &output, const video::config_t &config, std::optional<adapter_id_t> adapter) {
  ++attempts;
  attempted_output = output;
  attempted_adapter = adapter;
  if (cancel_open) {
    assert(config.capture_probe_stop == cancel_open->get_token());
    cancel_open->request_stop();
  }
  dxgi::capture_initialization_display_unavailable = missing || output == "missing";
  return capture_opens && output != "missing" ? std::make_shared<display_t>() : std::shared_ptr<display_t>{};
}
}
namespace video {
#ifndef _WIN32
#define _WIN32 1
#endif
''' + function((root / 'src/video.cpp').read_text(), '  struct physical_capture_target_t {') + ';\n' + function((root / 'src/video.cpp').read_text(), '  void check_physical_capture_target(') + r'''
std::mutex encoder_probe_mutex;
struct formats_t { int dev_type = 1; } formats;
struct encoder_t { formats_t *platform_formats = &formats; } encoder;
encoder_t *chosen_encoder = &encoder;
int enumerations = 0;
std::optional<platf::adapter_id_t> pin_adapter;
std::stop_source *cancel_refresh = nullptr;
void refresh_displays(int, std::vector<std::string> &outputs, int &selected,
                      std::optional<std::string>, std::size_t, const config_t *, bool,
                      std::optional<physical_capture_target_t> *target) {
  ++enumerations;
  if (cancel_refresh) { cancel_refresh->request_stop(); return; }
  // Normal capture's refresh supplies an automatic open when no names exist.
  outputs = {pin_adapter ? "physical-pin" : ""}; selected = 0;
  if (pin_adapter) {
    *target = physical_capture_target_t{"physical-id", *pin_adapter};
    // The real refresh resolves the stable pin before exposing any output name.
    if (const auto name = display_device::active_display_name_for_device_id("physical-id")) outputs = {*name};
    else outputs.clear();
  }
}
capture_probe_result_e probe_capture(const config_t &, std::optional<platf::adapter_id_t> = std::nullopt, std::optional<std::stop_token> = std::nullopt, std::optional<std::string> = std::nullopt, std::string * = nullptr);
''' + function((root / 'src/video.cpp').read_text(), '  capture_probe_result_e probe_capture(') + r'''
}
int main() {
  using enum video::capture_probe_result_e;
  assert(video::probe_capture({}) == display_unavailable);
  assert(platf::attempts == 1); // Recovery classification follows a real open attempt.
  platf::missing = false;
  assert(video::probe_capture({}) == capture_failed); // Backend, adapter and access errors never force a monitor.
  platf::capture_opens = true;
  assert(video::probe_capture({}) == ready);
  assert(platf::display_t::live == 0); // Preflight must release the duplication/IPC session before real capture.
  const auto attempts = platf::attempts;
  video::config_t exact;
  exact.capture_source = video::capture_source_e::exact_output;
  exact.capture_output = "missing";
  assert(video::probe_capture(exact) == display_unavailable);
  assert(platf::attempts == attempts + 1 && platf::attempted_output == "missing"); // Never open a physical fallback.
  exact.capture_output = "virtual";
  std::stop_source cancellation;
  display_device::cancel_name_lookup = &cancellation;
  assert(video::probe_capture(exact, std::nullopt, cancellation.get_token()) == no_frame);
  assert(platf::attempts == attempts + 1);
  display_device::cancel_name_lookup = nullptr;
  std::stop_source during_open;
  platf::cancel_open = &during_open;
  assert(video::probe_capture(exact, std::nullopt, during_open.get_token()) == no_frame);
  assert(platf::attempts == attempts + 2 && platf::display_t::live == 0);
  platf::cancel_open = nullptr;
  assert(video::probe_capture(exact) == ready);
  assert(video::probe_capture(exact, platf::adapter_id_t{1, 2}) == ready);
  assert((platf::attempted_adapter == platf::adapter_id_t{1, 2}));
  assert(video::probe_capture(exact, platf::adapter_id_t{3, 4}) == capture_failed);
  platf::display_t::readiness = platf::capture_e::timeout;
  assert(video::probe_capture(exact, std::nullopt, std::stop_token{}) == no_frame);
  platf::display_t::readiness = platf::capture_e::reinit;
  assert(video::probe_capture(exact, std::nullopt, std::stop_token{}) == capture_failed);
  platf::display_t::readiness = platf::capture_e::ok;
  platf::display_t::reinit_once = true;
  const auto before_reopen = platf::attempts;
  assert(video::probe_capture(exact, std::nullopt, std::stop_token{}) == ready);
  assert(platf::attempts == before_reopen + 2);
  platf::display_t::reinit_once = platf::display_t::renumber_on_reinit = true;
  std::string verified_output;
  assert(video::probe_capture(exact, platf::adapter_id_t{1, 2}, std::stop_token{}, "physical-id", &verified_output) == ready);
  assert(platf::attempted_output == "renumbered" && verified_output == "renumbered");
  const auto prior_name = exact.capture_output;
  exact.capture_output.reset();
  assert(video::probe_capture(exact, std::nullopt, std::stop_token{}, "physical-id") == ready);
  assert(platf::attempted_output == "renumbered");
  exact.capture_output = prior_name;
  platf::display_t::renumber_on_reinit = false;
  platf::display_t::reinit_once = platf::display_t::withdraw_on_reinit = true;
  const auto before_withdrawal = platf::attempts;
  assert(video::probe_capture(exact, std::nullopt, std::stop_token{}, "physical-id") == display_unavailable);
  assert(platf::attempts == before_withdrawal + 1);
  platf::display_t::withdraw_on_reinit = false;
  display_device::pinned_display_name = "physical-pin";
  video::pin_adapter = platf::adapter_id_t{1, 2};
  assert(video::probe_capture({}) == ready);
  assert(platf::attempted_adapter == video::pin_adapter && platf::attempted_output == "physical-pin");
  std::stop_source during_identity_lookup;
  display_device::cancel_identity_lookup = &during_identity_lookup;
  display_device::identity_lookups_before_stop = 2;
  const auto before_cancelled_lookup = platf::attempts;
  assert(video::probe_capture({}, std::nullopt, during_identity_lookup.get_token()) == no_frame);
  assert(during_identity_lookup.stop_requested() && platf::attempts == before_cancelled_lookup + 1); // Pin identity is checked after the first open.
  std::stop_source before_exact_open;
  display_device::cancel_identity_lookup = &before_exact_open;
  display_device::identity_lookups_before_stop = 2;
  const auto before_cancelled_exact = platf::attempts;
  assert(video::probe_capture(exact, std::nullopt, before_exact_open.get_token(), "physical-id") == no_frame);
  assert(before_exact_open.stop_requested() && platf::attempts == before_cancelled_exact);
  display_device::cancel_identity_lookup = nullptr;
  std::stop_source during_refresh;
  video::cancel_refresh = &during_refresh;
  const auto before_cancelled_refresh = platf::attempts;
  assert(video::probe_capture({}, std::nullopt, during_refresh.get_token()) == no_frame);
  assert(during_refresh.stop_requested() && platf::attempts == before_cancelled_refresh);
  video::cancel_refresh = nullptr;
  display_device::pinned_display_name.reset(); // The old name still opens a different monitor.
  const auto before_missing_pin = platf::attempts;
  assert(video::probe_capture({}) == display_unavailable);
  assert(platf::attempts == before_missing_pin);
  video::pin_adapter.reset();
  const auto enumerations = video::enumerations;
  platf::capture_opens = false;
  assert(video::probe_capture(exact) == capture_failed); // Locked target absent from DDX enumeration is opened directly.
  assert(video::enumerations == enumerations && platf::attempted_output == "virtual");
  video::chosen_encoder = nullptr;
  assert(video::probe_capture({}) == encoder_unavailable);
}
'''

wgc_readiness = common + r'''
#include <cstdint>
enum class capture_e { ok, timeout, interrupted, reinit, error };
struct D3D11_TEXTURE2D_DESC { unsigned Width = 0, Height = 0; };
struct frame_record_t {
 bool published = false;
 bool read(std::uint64_t &id, std::uint64_t &) const { id = published ? 1 : 0; return true; }
};
struct ipc_session_t {
 bool initialized = true, reinit = false, swapped = false, stopped = false;
 int starts = 0, waits = 0;
 int ready_on_wait = 0;
 capture_e result = capture_e::timeout;
 frame_record_t frame;
 D3D11_TEXTURE2D_DESC texture_desc {1920, 1080};
 std::stop_source *stop_during_initialize = nullptr;
 void request_stop() { stopped = true; }
 void initialize_if_needed() { ++starts; if (stop_during_initialize) stop_during_initialize->request_stop(); }
 bool is_initialized() const { return initialized; }
 bool should_reinit() const { return reinit; }
 bool should_swap_to_dxgi() const { return swapped; }
 const frame_record_t *frame_record() const { return &frame; }
 bool peek_shared_texture_desc(D3D11_TEXTURE2D_DESC &desc) const { desc = texture_desc; return true; }
 capture_e wait_for_frame(std::chrono::milliseconds timeout) {
  assert(timeout == std::chrono::milliseconds(250));
  assert(++waits <= 8); // Unexpected readiness retries must fail instead of hanging.
  const auto status = ready_on_wait && waits >= ready_on_wait ? capture_e::ok : result;
  if (status == capture_e::ok) frame.published = true;
  return status;
 }
};
bool secure_desktop = false;
bool screensaver_requires_restart = false;
int desktop_switches = 0;
bool screensaver_requires_wgc_reinit(const std::string &name) {
 assert(name == "target");
 return screensaver_requires_restart;
}
bool wgc_stall_requires_dxgi_fallback(std::chrono::steady_clock::time_point &, std::chrono::steady_clock::time_point &) {
 return secure_desktop;
}
void note_wgc_desktop_switch() { ++desktop_switches; }
''' + function((root / 'src/platform/windows/display_wgc.cpp').read_text(), '  static capture_e probe_wgc_capture(') + r'''
int main() {
 ipc_session_t session;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", {}) == capture_e::timeout);
 assert(session.starts == 1 && session.waits == 1);
 session.result = capture_e::ok;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", {}) == capture_e::ok);
 session.frame.published = true; session.result = capture_e::timeout;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", {}) == capture_e::ok && session.waits == 2);
 screensaver_requires_restart = true;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", {}) == capture_e::reinit && session.waits == 2);
 screensaver_requires_restart = false;
 assert(probe_wgc_capture(&session, 2560, 1440, "target", {}) == capture_e::reinit && session.waits == 2);
 session.reinit = true;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", {}) == capture_e::reinit && session.waits == 2);
 session.reinit = false;
 std::stop_source late_frame;
 session.frame.published = false;
 session.ready_on_wait = 4;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", late_frame.get_token()) == capture_e::ok && session.waits == 4);
 session.ready_on_wait = 0;
 session.frame.published = false;
 secure_desktop = true;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", late_frame.get_token()) == capture_e::reinit && desktop_switches == 1);
 std::stop_source cancellation;
 session.stop_during_initialize = &cancellation;
 assert(probe_wgc_capture(&session, 1920, 1080, "target", cancellation.get_token()) == capture_e::interrupted && session.stopped);
}
'''

manual_switch = common + r'''
#include "src/capture_recovery.h"
#include "src/video_policy.h"
#ifndef _WIN32
#define _WIN32 1
#endif
using namespace std::literals;
namespace boost { bool iequals(const std::string &a, const std::string &b) { return a == b; } }
namespace config {
using runtime_output_override_lease_t = std::uint64_t;
std::optional<std::string> pin = "physical-id";
std::string override_name;
runtime_output_override_lease_t current_lease = 1;
auto runtime_physical_capture_output(runtime_output_override_lease_t *lease) {
 *lease = pin ? current_lease : 0;
 return pin;
}
runtime_output_override_lease_t set_runtime_output_name_override_with_lease(std::string name) {
 override_name = std::move(name);
 pin.reset();
 return ++current_lease;
}
bool clear_runtime_output_name_override_if_lease(runtime_output_override_lease_t lease) {
 if (lease == 0 || lease != current_lease) return false;
 override_name.clear();
 pin.reset();
 return true;
}
runtime_output_override_lease_t replace_runtime_physical_capture_output_if_lease(std::string name, runtime_output_override_lease_t expected) {
 if (!pin || expected != current_lease) return 0;
 const auto lease = set_runtime_output_name_override_with_lease(std::move(name));
 pin = override_name;
 return lease;
}
}
namespace nvhttp {
// The lock boundary fails immediately on a blocking acquisition while held.
struct lifecycle_mutex_t {
 bool locked = false;
 unsigned attempts = 0;
 void lock() { assert(!locked); locked = true; }
 bool try_lock() { ++attempts; if (locked) return false; locked = true; return true; }
 void unlock() { assert(locked); locked = false; }
} lifecycle;
auto &stream_lifecycle_mutex() { return lifecycle; }
}
namespace proc {
struct proc_t {
 int app_id = 0;
 std::optional<config::runtime_output_override_lease_t> _runtime_output_override_lease;
 int current_app_id() const { return app_id; }
 config::runtime_output_override_lease_t switch_physical_capture_output(
   std::string device_id, config::runtime_output_override_lease_t expected_lease, bool &owned_by_app);
} proc;
''' + function((root / 'src/process.cpp').read_text(), '  config::runtime_output_override_lease_t proc_t::switch_physical_capture_output(') + r'''
}
namespace platf {
using mem_type_e = int;
auto display_names(mem_type_e) { return std::vector<std::string>{"physical-pin", "other-monitor"}; }
struct resolved_adapter_t {
 std::optional<int> luid;
 explicit operator bool() const { return luid.has_value(); }
};
resolved_adapter_t resolve_output_adapter(const std::string &) { return {2}; }
}
namespace VDISPLAY {
bool other_monitor_is_virtual = false;
std::optional<bool> is_any_managed_virtual_display_output(const std::string &id) {
 return id == "other-id" && other_monitor_is_virtual;
}
}
bool target_adapter_validated = true;
struct probe_target_t {
 struct { std::string identity, source; bool resolved = false; } adapter_identity;
};
std::string luid_cache_identity(int luid) { return std::to_string(luid); }
std::string build_probe_cache_key(const probe_target_t *target) { return target->adapter_identity.identity; }
struct probe_status_t { bool successful; };
probe_status_t encoder_probe_status_for_key(const std::string &key) { return {key == "2" && target_adapter_validated}; }
namespace display_device { enum class DeviceEnumerationDetail { Minimal }; }
namespace display_helper_integration {
struct device_t { std::string m_display_name, m_device_id; };
bool enumeration_available = true;
bool republish_pin = false;
std::optional<std::vector<device_t>> enumerate_devices(display_device::DeviceEnumerationDetail) {
 if (!enumeration_available) return std::nullopt;
 if (republish_pin) ++config::current_lease;
 return std::vector<device_t>{{"physical-pin", "physical-id"}, {"other-monitor", "other-id"}};
}
}
namespace video::policy {
''' + function((root / 'src/video_policy.cpp').read_text(), '  std::optional<std::string> select_manual_display_output(') + r'''
}
struct capture_worker {
 config::runtime_output_override_lease_t manual_output_lease {};
''' + function((root / 'src/video.cpp').read_text(), '    ~private_capture_t()').replace('~private_capture_t', '~capture_worker') + '\n' + (function((root / 'src/video.cpp').read_text(), '    std::optional<std::string> select_switch(')
       .replace('policy::', 'video::policy::')
       .replace('capture_recovery::', 'video::capture_recovery::')
       .replace('time_point deadline', 'time_point deadline [[maybe_unused]]')) + r'''
};
int main() {
 using enum video::policy::capture_selection_e;
 {
  capture_worker worker;
  const std::vector<std::string> pinned{"physical-pin"};
  assert(!worker.select_switch(0, process_preferred, -1, pinned) && config::pin);
  assert(!worker.select_switch(0, exact_output, 1, pinned) && config::pin);
  assert(!worker.select_switch(0, process_preferred, 0, pinned) && config::pin);
  assert(!worker.select_switch(0, process_preferred, 0, {}) && config::pin);
  display_helper_integration::enumeration_available = false;
  assert(!worker.select_switch(0, process_preferred, 1, {}) && config::pin);
  display_helper_integration::enumeration_available = true;
  display_helper_integration::republish_pin = true;
  assert(!worker.select_switch(0, process_preferred, 1, {}) && config::pin);
  display_helper_integration::republish_pin = false;
  VDISPLAY::other_monitor_is_virtual = true;
  assert(!worker.select_switch(0, process_preferred, 1, {}) && config::pin);
  VDISPLAY::other_monitor_is_virtual = false;
  target_adapter_validated = false;
  assert(!worker.select_switch(0, process_preferred, 1, {}) && config::pin);
  target_adapter_validated = true;
  assert(worker.select_switch(0, process_preferred, 1, {}) == "other-monitor");
  assert(config::pin == "other-id" && config::override_name == "other-id");
 }
 assert(config::override_name.empty() && !config::pin);
 {
  config::pin = "physical-id";
  capture_worker previous;
  assert(previous.select_switch(0, process_preferred, 1, {}) == "other-monitor");
  config::set_runtime_output_name_override_with_lease("next-session");
 }
 assert(config::override_name == "next-session");
 proc::proc.app_id = 1;
 {
  config::pin = "physical-id";
  capture_worker worker;
  assert(worker.select_switch(0, process_preferred, 1, {}) == "other-monitor");
 }
 assert(config::pin == "other-id" && proc::proc._runtime_output_override_lease);
 assert(config::clear_runtime_output_name_override_if_lease(*proc::proc._runtime_output_override_lease));
 assert(!config::pin);
 config::pin = "physical-id";
 std::unique_lock lock(nvhttp::stream_lifecycle_mutex());
 capture_worker worker;
 const auto attempts = nvhttp::lifecycle.attempts;
 assert(!worker.select_switch(0, process_preferred, 1, {}));
 assert(nvhttp::lifecycle.attempts > attempts && config::pin == "physical-id");
 lock.unlock();
 assert(worker.select_switch(0, process_preferred, 1, {}) == "other-monitor");
 assert(config::pin == "other-id");
}
'''

dxgi_readiness = common + r'''
enum class capture_e { ok, timeout, reinit, interrupted };
struct DXGI_OUTDUPL_FRAME_INFO {
 int AccumulatedFrames = 0;
 struct { int QuadPart = 0; } LastPresentTime;
};
struct resource_t {
 using pointer = int *;
 pointer value;
 explicit operator bool() const { return value != nullptr; }
};
struct duplication_t {
 int wait_count = 0, released = 0, desktop_frame_at = 0;
 capture_e status = capture_e::ok;
 capture_e probe_capture_ready(std::stop_token stop);
 capture_e next_frame(DXGI_OUTDUPL_FRAME_INFO &info, std::chrono::milliseconds timeout, resource_t::pointer *frame) {
  assert(timeout == std::chrono::milliseconds(50));
  ++wait_count;
  info.AccumulatedFrames = desktop_frame_at != 0 && wait_count >= desktop_frame_at;
  info.LastPresentTime.QuadPart = info.AccumulatedFrames ? 1 : 0;
  *frame = &desktop_frame_at;
  return status;
 }
 capture_e release_frame() { ++released; return capture_e::ok; }
};
''' + function((root / 'src/platform/windows/display_base.cpp').read_text(), '  capture_e duplication_t::probe_capture_ready(') + r'''
int main() {
 duplication_t duplication;
 assert(duplication.probe_capture_ready({}) == capture_e::timeout && duplication.released == 1); // Cursor-only update.
 std::stop_source stop;
 duplication.desktop_frame_at = 3;
 assert(duplication.probe_capture_ready(stop.get_token()) == capture_e::ok && duplication.released == 3);
 stop.request_stop();
 assert(duplication.probe_capture_ready(stop.get_token()) == capture_e::interrupted && duplication.wait_count == 3);
}
'''

frame_push_readiness = common + r'''
#include <cstdint>
enum class Status { Ready, Timeout, NoFrame, Stopped };
struct Frame { Status status; int metadata{}; int pixels{}; };
constexpr std::uint32_t max_frame_wait_ms = 100;
struct Session {
 bool stopped = false;
 unsigned wait_ms = 0;
 std::stop_source *stop_during_next = nullptr;
 bool active() const { return !stopped; }
 void stop() { stopped = true; }
 Frame next(unsigned timeout) {
  wait_ms = timeout;
  if (stop_during_next) stop_during_next->request_stop();
  return {Status::Ready, 1, 1};
 }
};
''' + function((root / 'src/platform/windows/frame_push_transport.cpp').read_text(), '  Frame wait_for_first_frame(') + r'''
int main() {
 Session cancelled_before_wait;
 std::stop_source stop;
 stop.request_stop();
 assert(wait_for_first_frame(cancelled_before_wait, 2000, stop.get_token()).status == Status::Stopped);
 assert(cancelled_before_wait.stopped && cancelled_before_wait.wait_ms == 0);
 Session cancelled_during_wait;
 std::stop_source request;
 cancelled_during_wait.stop_during_next = &request;
 assert(wait_for_first_frame(cancelled_during_wait, 2000, request.get_token()).status == Status::Stopped);
 assert(cancelled_during_wait.stopped && cancelled_during_wait.wait_ms == 25);
 Session live;
 assert(wait_for_first_frame(live, 2000, {}).status == Status::Ready);
 assert(!live.stopped && live.wait_ms == max_frame_wait_ms);
}
'''

duplication = common + r'''
#include <condition_variable>
#include <cstdint>
#include "src/platform/windows/capture_initialization.h"
using namespace std::literals;
using D3D_FEATURE_LEVEL = int;
using IUnknown = void;
constexpr int D3D_FEATURE_LEVEL_11_1 = 1, D3D_FEATURE_LEVEL_11_0 = 1,
 D3D_FEATURE_LEVEL_10_1 = 1, D3D_FEATURE_LEVEL_10_0 = 1,
 D3D_FEATURE_LEVEL_9_3 = 1, D3D_FEATURE_LEVEL_9_2 = 1, D3D_FEATURE_LEVEL_9_1 = 1,
 D3D_DRIVER_TYPE_UNKNOWN = 0, D3D11_CREATE_DEVICE_FLAGS = 0, D3D11_SDK_VERSION = 0,
 IID_IDXGIOutput1 = 0;
constexpr int DXGI_ERROR_UNSUPPORTED = -10, DXGI_ERROR_NOT_CURRENTLY_AVAILABLE = -11,
 E_ACCESSDENIED = -12, E_DEVICE_FAILED = -13;
bool FAILED(int value) { return value < 0; }
bool SUCCEEDED(int value) { return value >= 0; }
namespace util { struct hex_t { auto to_string_view() const { return "error"; } }; hex_t hex(int) { return {}; } }
void test_sleep_for(std::chrono::milliseconds) {}
void syncThreadDesktop() {}
int device_result = 0, query_result = 0, duplication_result = 0, duplicate_attempts = 0;
std::stop_source *cancel_duplication = nullptr;
struct adapter_t { void *get() { return this; } };
struct device_t { void *get() { return this; } };
struct dup_t {};
struct native_output_t {
 int QueryInterface(int, void **) { return query_result; }
 int DuplicateOutput(void *, dup_t *) {
  ++duplicate_attempts;
  if (cancel_duplication) cancel_duplication->request_stop();
  return duplication_result;
 }
} native_output;
struct output_t { auto operator->() { return &native_output; } };
using output1_t = output_t;
template<class... Args> int D3D11CreateDevice(Args...) { return device_result; }
namespace platf::dxgi {
''' + (function((root / 'src/platform/windows/display_base.cpp').read_text(), '  static bool wait_for_capture_retry(') + '\n' + function((root / 'src/platform/windows/display_base.cpp').read_text(), '  bool test_dxgi_duplication(')).replace('std::this_thread::sleep_for', 'test_sleep_for') + r'''
}
int main() {
 adapter_t adapter; output_t output;
 for (bool enumeration : {false, true}) {
  for (int status : {0, DXGI_ERROR_UNSUPPORTED, DXGI_ERROR_NOT_CURRENTLY_AVAILABLE, E_ACCESSDENIED, E_DEVICE_FAILED}) {
   duplication_result = status;
   platf::dxgi::capture_initialization_display_unavailable = true; // Every open clears stale reasons.
   assert(platf::dxgi::test_dxgi_duplication(adapter, output, enumeration, {}) == (status == 0));
   assert(!platf::dxgi::capture_initialization_display_unavailable);
  }
 }
 duplication_result = DXGI_ERROR_UNSUPPORTED;
 device_result = E_DEVICE_FAILED;
 assert(!platf::dxgi::test_dxgi_duplication(adapter, output, false, {}));
 assert(!platf::dxgi::capture_initialization_display_unavailable);
 device_result = 0; query_result = E_DEVICE_FAILED;
 assert(!platf::dxgi::test_dxgi_duplication(adapter, output, false, {}));
 assert(!platf::dxgi::capture_initialization_display_unavailable);
 query_result = 0;
 for (int status : {0, DXGI_ERROR_UNSUPPORTED, E_DEVICE_FAILED}) {
  duplication_result = status;
  std::stop_source stop;
  cancel_duplication = &stop;
  const int attempts_before_cancel = duplicate_attempts;
  assert(!platf::dxgi::test_dxgi_duplication(adapter, output, false, stop.get_token()));
  assert(stop.stop_requested() && duplicate_attempts == attempts_before_cancel + 1);
  assert(!platf::dxgi::capture_initialization_display_unavailable);
 }
 cancel_duplication = nullptr;
}
'''

recovery = common + r'''
#include <array>
#include <cstring>
#include "src/framegen_policy.h"
#include "src/platform/windows/virtual_display_policy.h"
struct GUID { unsigned char bytes[16]; };
int StringFromGUID2(GUID guid, wchar_t *text, int length) {
 assert(guid.bytes[0] == 7 && length == 39);
 const wchar_t canonical[] = L"{00000007-0000-0000-0000-000000000000}";
 std::copy(std::begin(canonical), std::end(canonical), text);
 return length;
}
namespace VDISPLAY {
void cancel_virtual_display_recovery_monitor(GUID) {}
std::optional<std::string> late_device;
std::optional<std::string> resolveActiveVirtualDisplayDeviceIdForStableId(
 const std::string &stable_id, const std::string &preferred, const std::string &client, bool allow_any) {
 assert(stable_id == "00000007-0000-0000-0000-000000000000" && preferred.empty() && client.empty() && !allow_any);
 return late_device;
}
bool is_virtual_display_selection(const std::string &s) { return s == "virtual-selection"; }
std::optional<bool> is_any_managed_virtual_display_output(const std::string &id) {
 if (id == "unknown") return std::nullopt;
 return id == "selected-virtual" || id == "other-vdd";
}
}
namespace boost { bool iequals(const std::string &a, const std::string &b) { return a == b; } }
namespace config {
struct video_t {
 enum class virtual_display_mode_e { disabled, per_client };
 virtual_display_mode_e virtual_display_mode = virtual_display_mode_e::disabled;
 bool virtual_display_fast_fallback = true;
 std::string output_name, adapter_name, adapter_pnp_id;
 enum class virtual_display_layout_e { extended, exclusive };
 struct dd_t { enum class config_option_e { verify_only, ensure_only_display }; };
} video;
std::optional<std::string> output = "physical";
std::optional<std::string> physical_pin;
auto runtime_output_name_override() { return output; }
void set_runtime_output_name_override(std::optional<std::string> v) { output = v; }
void set_runtime_physical_capture_output(std::string id) { physical_pin = output = std::move(id); }
}
namespace rtsp_stream {
struct launch_session_t {
 bool input_only = false, secondary_game_client = false, requested_resolution_only = false;
 int width = 3840, height = 2160, fps = 60000;
 std::array<unsigned char, 16> virtual_display_guid_bytes {};
 bool capture_display_recovery = false, normal_vdd_identity_newly_reserved = false;
 std::string client_uuid = "client", client_name = "test"; unsigned normal_vdd_identity_token = 0;
 std::optional<std::string> hdr_profile = "test-hdr";
 std::string virtual_display_device_id;
 std::optional<int> virtual_display_ready_since;
 std::optional<bool> virtual_display_hdr_enabled;
 bool virtual_display = false, client_requests_virtual_display = false;
 std::optional<bool> client_virtual_display_override, display_preparation_client_virtual_override;
 std::optional<config::video_t::virtual_display_mode_e> virtual_display_mode_override;
 std::optional<config::video_t::virtual_display_layout_e> virtual_display_layout_override;
 std::optional<config::video_t::dd_t::config_option_e> dd_config_option_override;
 std::optional<std::string> output_name_override = "physical";
 bool virtual_display_preparation_override = false, display_config_preapplied = true;
 bool virtual_display_failed = false, normal_vdd_capacity_rejected = false;
 std::string virtual_display_catalog_error;
};
bool hdr_capture_required(const launch_session_t &, const config::video_t &) { return true; }
}
namespace audio { struct display_change_hold_t {}; }
namespace mail {
constexpr int shutdown = 0;
struct event_t { bool peek() { return false; } };
struct man_t { template<class T> event_t *event(int) { static event_t e; return &e; } };
man_t *man = nullptr;
}
bool active = false, protected_peer = false;
bool has_stream_session_activity() { return active; }
bool selected_display_active = true, recovery_display_active = true, lose_display_during_open = false;
bool lose_display_during_encoder = false;
bool rename_virtual_during_probe = false, selected_display_renamed = false;
bool physical_active = false, topology_applied = true, restoring = false;
bool desktop_encoder_ok = true;
int sampled_encoder_calls = 0;
bool second_physical_active = false, desktop_can_capture = true, restore_clears_on_disarm = false;
bool restore_accepts_disarm = false;
bool restore_starts_after_sample = false, restore_starts_during_sample = false;
bool attach_unknown_after_sample = false, display_apply_may_mutate = false;
bool lose_topology_after_sample = false, first_sample_stalls = false;
bool recovery_at_capacity = false, recovery_catalog_rejected = false;
bool lose_physical_after_sample = false;
bool restore_physical_during_recovery = false;
bool prior_virtual_layout_applied = false, clear_guid_on_failed_recovery = false;
bool initial_display_apply_attempted = true;
bool activate_monitor_after_sample = false;
bool attach_second_after_sample = false;
bool merge_live_clones_after_sample = false;
bool split_saved_clones_after_sample = false;
bool disable_monitor_after_sample = false;
bool finish_probe_at_deadline = false;
bool expire_first_physical_apply = false;
bool physical_apply_may_have_written = false;
bool sampling_desktop = false;
struct capture_clock : std::chrono::steady_clock {
 static inline time_point time;
 static inline std::chrono::milliseconds advance_after_read {};
 static time_point now() {
  const auto current = time;
  time += advance_after_read;
  advance_after_read = {};
  return current;
 }
};
std::chrono::milliseconds creation_time {0};
std::chrono::milliseconds startup_elapsed {0};
std::chrono::milliseconds next_encoder_elapsed {0};
std::chrono::milliseconds restore_check_elapsed {0};
std::chrono::milliseconds selected_output_lookup_delay {0};
bool selected_output_probed = false;
std::vector<std::chrono::milliseconds> physical_probe_times;
capture_clock::time_point last_recovery_deadline;
capture_clock::time_point last_physical_apply_deadline;
capture_clock::time_point readiness_deadline;
bool capture_shutdown_requested() { return false; }
class capture_deadline_stop_t {
public:
 explicit capture_deadline_stop_t(capture_clock::time_point deadline) {
  readiness_deadline = deadline;
  if (capture_clock::now() >= deadline) source.request_stop();
 }
 std::stop_token token() const { return source.get_token(); }
private:
 std::stop_source source;
};
namespace display_helper_integration { bool active_in_topology(const std::string &id); }
namespace display_device {
struct SingleDisplayConfiguration {
 enum class DevicePreparation { EnsureActive };
 std::string m_device_id;
 DevicePreparation m_device_prep;
};
std::optional<std::string> active_display_name_for_device_id(const std::string &device_id) {
 if (device_id == "selected-virtual" && selected_display_active) {
  if (selected_output_probed) {
   capture_clock::time += selected_output_lookup_delay;
   if (finish_probe_at_deadline) capture_clock::advance_after_read = std::chrono::milliseconds(1);
   selected_output_probed = false;
  }
  return selected_display_renamed ? "renamed-display" : "selected-display";
 }
 if (device_id == "virtual" && recovery_display_active) return "virtual";
 if (device_id == "physical-2" && physical_active) return "physical-name-2";
 if (device_id == "physical-3" && display_helper_integration::active_in_topology(device_id)) return "physical-name-3";
 if (device_id == "physical-1" && second_physical_active) return "physical-name-1";
 return std::nullopt;
}
}
struct remote_display_topology {
 static remote_display_topology &instance() { static remote_display_topology t; return t; }
 void rollback_normal_game_identity(const std::string &, unsigned) {}
 auto protected_remote_monitor_client_ids() { return protected_peer ? std::vector<int>{1} : std::vector<int>{}; }
};
std::vector<std::string> calls, hdr_outputs;
namespace VDISPLAY {
void applyHdrProfileToOutput(const char *, const char *profile, const char *id) {
 assert(std::string(profile) == "test-hdr");
 assert(config::physical_pin == id && calls.back() == "capture");
 hdr_outputs.push_back(id);
}
}
int creation_failures_remaining = 0;
bool creation_ok = true, apply_ok = true, cache_ok = true, encoder_ok = true;
bool pending_virtual_guid = false, delay_recovery_device = false;
bool lose_encoder_cache_during_probe = false;
bool finish_recovery_probe_at_deadline = false;
bool unlock_during_physical_probe = false;
bool unlock_during_revalidated_virtual_probe = false;
int change_locked_target_during_cache_check = 0;
bool physical_probe_invalidates_virtual_cache = false;
bool virtual_encoder_after_physical_ok = true;
void apply_rtsp_framegen_refresh_policy(rtsp_stream::launch_session_t &, bool, bool) {}
namespace platf {
namespace dxgi { bool secure = false; bool is_secure_desktop_active() { return secure; } }
std::string to_utf8(const std::wstring &text) { return {text.begin(), text.end()}; }
struct fake_luid { int HighPart; unsigned LowPart; };
struct fake_adapter {
 std::optional<fake_luid> luid;
 explicit operator bool() const { return luid.has_value(); }
};
fake_adapter resolve_preferred_render_adapter(const std::string &name, const std::string &pnp) {
 if (name == "other-gpu" || pnp == "other-pnp") return {fake_luid{9,9}};
 if (name == "missing") return {};
 return {fake_luid{1,2}};
}
fake_adapter resolve_output_adapter(const std::string &name) {
 assert(name == "physical-name-2" || name == "physical-name-1" || name == "physical-name-3");
 return {fake_luid{1, static_cast<unsigned>(name.back() - '0')}};
}
}
namespace video {
std::vector<capture_probe_result_e> results;
std::optional<std::string> first_probed_output;
capture_probe_result_e probe_capture(const config_t &config, std::optional<platf::adapter_id_t> adapter = std::nullopt,
                                    std::optional<std::stop_token> stop = std::nullopt,
                                    std::optional<std::string> device_id = std::nullopt,
                                    std::string *verified_output = nullptr) {
 if (adapter) {
  assert(config.capture_source == capture_source_e::exact_output && config.capture_output && !config.capture_output->empty());
  const auto expected = "physical-" + config.capture_output->substr(config.capture_output->size() - 1);
  assert(device_id == expected);
 }
 assert(config.framerate == 60 && config.framerateX100 == 6000);
 assert(config.width == 3840 && config.height == 2160 && config.dynamicRange == 1);
 if (sampling_desktop) {
  assert(::config::video.virtual_display_fast_fallback);
  assert(stop && adapter && config.capture_source == capture_source_e::exact_output);
  if (first_sample_stalls && config.capture_output == "physical-name-2") {
   capture_clock::time = readiness_deadline;
   return capture_probe_result_e::no_frame;
  }
  if (desktop_can_capture && verified_output) *verified_output = *config.capture_output;
  return desktop_can_capture ? capture_probe_result_e::ready : capture_probe_result_e::capture_failed;
 }
 calls.push_back("capture"); assert(!results.empty());
 if (adapter) {
  assert((adapter == platf::adapter_id_t{1, static_cast<unsigned>(config.capture_output->back() - '0')}));
  assert(stop.has_value());
  if (unlock_during_physical_probe) platf::dxgi::secure = false;
  if (!physical_probe_times.empty()) {
   capture_clock::time += physical_probe_times.front();
   physical_probe_times.erase(physical_probe_times.begin());
  }
 } else if (std::count(calls.begin(), calls.end(), "capture") > 1) {
  assert(config.capture_source == capture_source_e::exact_output &&
    (config.capture_output == "virtual" || config.capture_output == "selected-display"));
 } else {
  first_probed_output = config.capture_source == capture_source_e::exact_output ? config.capture_output : std::nullopt;
 }
 if (config.capture_output == "selected-display" && lose_display_during_open) selected_display_active = false;
 if (config.capture_output == "selected-display" && (selected_output_lookup_delay.count() > 0 || finish_probe_at_deadline)) {
  selected_output_probed = true;
 }
 if (config.capture_output == "virtual" && finish_recovery_probe_at_deadline) capture_clock::time = readiness_deadline;
 auto result = results.front(); results.erase(results.begin());
 if (unlock_during_revalidated_virtual_probe && config.capture_output == "selected-display" &&
     std::count(calls.begin(), calls.end(), "encoder") != 0) platf::dxgi::secure = false;
 if (std::exchange(lose_encoder_cache_during_probe, false)) cache_ok = false;
 if (result == capture_probe_result_e::ready && rename_virtual_during_probe &&
     config.capture_output == "selected-display") selected_display_renamed = true;
 if (result == capture_probe_result_e::ready && verified_output) {
  *verified_output = selected_display_renamed ? "renamed-display" : *config.capture_output;
 }
 return result;
}
bool clear_pending_virtual_display_adapter_hint(unsigned) { calls.push_back("clear_hint"); return true; }
bool mark_pending_virtual_display_adapter_hint_ready_for_verification(unsigned hint) { assert(hint == 7); return true; }
bool has_successful_encoder_probe() {
 if (change_locked_target_during_cache_check && !calls.empty() && calls.back() == "capture") {
  if (std::exchange(change_locked_target_during_cache_check, 0) == 1) platf::dxgi::secure = false;
  else selected_display_active = false;
 }
 return cache_ok;
}
int probe_encoders() {
 calls.push_back("encoder");
 capture_clock::time += std::exchange(next_encoder_elapsed, std::chrono::milliseconds(0));
 if (std::exchange(lose_display_during_encoder, false)) selected_display_active = false;
 if (physical_probe_invalidates_virtual_cache && !cache_ok) {
  cache_ok = encoder_ok && virtual_encoder_after_physical_ok;
  return !cache_ok;
 }
 return !encoder_ok;
}
int probe_startup_encoder(std::stop_token stop, std::optional<platf::adapter_id_t> adapter = std::nullopt) {
 if (stop.stop_requested()) return -1;
 if (sampling_desktop) { ++sampled_encoder_calls; assert(adapter); return !desktop_encoder_ok; }
 if (!adapter) return probe_encoders();
 calls.push_back("physical_encoder");
 if (physical_probe_invalidates_virtual_cache) cache_ok = false;
 return !encoder_ok;
}
}
namespace display_helper_integration {
constexpr auto kStreamStartApplyVerificationTimeout = std::chrono::seconds(8);
bool snapshot_completed = true, snapshot_times_out_once = false;
bool snapshot_current_display_state(const std::function<bool()> &cancelled, std::chrono::steady_clock::time_point deadline, bool require_completion) {
 assert(require_completion);
 if (std::exchange(snapshot_times_out_once, false)) { capture_clock::time = deadline; return false; }
 return !cancelled() && snapshot_completed;
}
enum class ApplyRetryPolicy { StreamStart };
struct ApplyVerificationTicket { bool mutation_possible = false; };
enum class DisplayApplyAction { Apply };
using topology_t = std::vector<std::vector<std::string>>;
std::optional<topology_t> desktop = topology_t{{"physical-1", "selected-virtual"}, {"other-vdd"}, {"physical-2"}};
topology_t applied_physical_topology;
bool active_in_topology(const std::string &id) {
 return desktop && std::any_of(desktop->begin(), desktop->end(), [&](const auto &group) {
  return std::find(group.begin(), group.end(), id) != group.end();
 });
}
auto capture_current_topology() {
 if (sampling_desktop && restore_starts_during_sample) restoring = true;
 return desktop;
}
struct device_t { std::string m_device_id, m_display_name; };
bool unplug_saved_physical_after_sample = false;
bool reconnect_saved_physical_before_retry = false;
bool activate_physical_during_candidate_query = false;
std::optional<std::vector<device_t>> enumerate_devices() {
 if (!sampling_desktop && std::exchange(activate_physical_during_candidate_query, false)) {
  desktop->push_back({"physical-3"});
 }
 if (reconnect_saved_physical_before_retry && !sampling_desktop) {
  if (std::count(calls.begin(), calls.end(), "physical_apply") == 0) {
   return std::vector<device_t>{{"physical-2", ""}};
  }
  return std::vector<device_t>{{"physical-1", ""}, {"physical-2", ""}};
 }
 if (unplug_saved_physical_after_sample && !sampling_desktop) {
  return std::vector<device_t>{{"physical-1", second_physical_active ? "physical-name-1" : ""}};
 }
 std::vector<device_t> outputs{{"selected-virtual", "selected-display"}, {"unknown", active_in_topology("unknown") ? "unclassified" : ""}};
 // The native QueryType::All catalog includes connected inactive targets.
 outputs.push_back({"physical-1", second_physical_active ? "physical-name-1" : ""});
 outputs.push_back({"physical-3", active_in_topology("physical-3") ? "physical-name-3" : ""});
 outputs.push_back({"physical-2", physical_active ? "physical-name-2" : ""});
 return outputs;
}
struct DisplayApplyRequest {
 DisplayApplyAction action;
 std::optional<display_device::SingleDisplayConfiguration> configuration;
 struct { topology_t topology; } topology;
};
bool restore_in_progress(const std::function<bool()> &, std::chrono::steady_clock::time_point) {
 if (restoring) {
  capture_clock::time += restore_check_elapsed;
  restore_check_elapsed = std::chrono::milliseconds(0);
 }
 return restoring;
}
bool disarm_pending_restore(const std::function<bool()> &cancelled, std::chrono::steady_clock::time_point, bool reconnect) {
 assert(reconnect);
 if (cancelled() || !restore_accepts_disarm) return false;
 calls.push_back("disarm_physical_restore");
 restoring = false;
 return true;
}
bool apply(const DisplayApplyRequest &request, ApplyVerificationTicket *ticket, const std::function<bool()> &, ApplyRetryPolicy, std::chrono::steady_clock::time_point deadline) {
 assert(request.configuration->m_device_id == "physical-2" || request.configuration->m_device_id == "physical-1" ||
        request.configuration->m_device_id == "physical-3");
 assert(request.configuration->m_device_prep == display_device::SingleDisplayConfiguration::DevicePreparation::EnsureActive);
 last_physical_apply_deadline = deadline;
 applied_physical_topology = request.topology.topology;
 calls.push_back("physical_apply");
 if (reconnect_saved_physical_before_retry) {
  if (std::count(calls.begin(), calls.end(), "physical_apply") == 1) return false;
  assert((request.topology.topology == topology_t{{"physical-1", "physical-2"}}));
 }
 if (unplug_saved_physical_after_sample) {
  const auto devices = enumerate_devices();
  if (request.topology.topology.empty()) return false;
  for (const auto &group : request.topology.topology) {
   for (const auto &id : group) {
    if (std::none_of(devices->begin(), devices->end(), [&](const auto &device) { return device.m_device_id == id; })) return false;
   }
  }
 }
 if (expire_first_physical_apply) {
  expire_first_physical_apply = false;
  capture_clock::time = deadline;
  if (physical_apply_may_have_written) {
   ticket->mutation_possible = true;
   desktop = request.topology.topology;
  }
  return false;
 }
 if (request.configuration->m_device_id == "physical-1") {
  second_physical_active = topology_applied;
 } else if (request.configuration->m_device_id == "physical-2") {
  physical_active = topology_applied;
 }
 if (topology_applied) desktop = request.topology.topology;
 return topology_applied;
}
namespace helpers {
bool request_available = true;
std::optional<int> build_request_from_session(const config::video_t &, const rtsp_stream::launch_session_t &s, bool) {
 if (!request_available) return std::nullopt;
 if (s.capture_display_recovery) assert(s.virtual_display_layout_override == config::video_t::virtual_display_layout_e::exclusive);
 assert(s.dd_config_option_override == config::video_t::dd_t::config_option_e::ensure_only_display);
 calls.push_back("request"); return 1;
}
}
bool apply(int, ApplyVerificationTicket *ticket, const std::function<bool()> &, ApplyRetryPolicy, std::chrono::steady_clock::time_point) {
 calls.push_back("apply"); ticket->mutation_possible = true; return apply_ok;
}
}
auto make_stream_start_restore_disarm(std::function<bool()> c, std::chrono::steady_clock::time_point) {
 return [c] {
  assert(!c()); calls.push_back("disarm");
  if (restore_clears_on_disarm) restoring = false;
 };
}
''' + function((root / 'src/nvhttp.cpp').read_text(), '    video::config_t make_rtsp_capture_probe_config(') + '\n' + function((root / 'src/nvhttp.cpp').read_text(), '    struct rtsp_physical_fallback_t {') + ';\n' + function((root / 'src/nvhttp.cpp').read_text(), '    std::optional<int> probe_rtsp_startup_encoder(') + r'''
void prepare_virtual_display_for_session(
 const std::shared_ptr<rtsp_stream::launch_session_t> &s, audio::display_change_hold_t &,
 bool idle, bool changes, bool input_only, std::optional<std::string> &output,
 std::optional<unsigned> &, void *, const std::function<void()> &disarm,
 const std::function<bool()> &cancelled, std::chrono::steady_clock::time_point deadline,
 bool preserve, bool, bool skip_snapshot, bool reserve_normal_identity, rtsp_physical_fallback_t *fallback) {
 assert(skip_snapshot);
 assert(idle && changes && !input_only && !preserve && !cancelled());
 assert(!s->output_name_override && !config::output && !output);
 assert(s->virtual_display && s->client_requests_virtual_display && s->client_virtual_display_override == true);
 assert(s->virtual_display_mode_override == config::video_t::virtual_display_mode_e::per_client);
 disarm(); calls.push_back("create");
 if (recovery_at_capacity || recovery_catalog_rejected) {
  s->normal_vdd_capacity_rejected = recovery_at_capacity;
  if (recovery_catalog_rejected) s->virtual_display_catalog_error = "catalog rejected";
  return;
 }
 last_recovery_deadline = fallback ? fallback->limit_virtual_deadline(deadline) : deadline;
 capture_clock::time += creation_time;
 if (restore_physical_during_recovery) physical_active = true;
 s->normal_vdd_identity_token = reserve_normal_identity ? 7 : 0;
 const bool transient_failure = creation_failures_remaining > 0;
 if (transient_failure) --creation_failures_remaining;
 s->virtual_display_failed = !creation_ok || transient_failure || capture_clock::now() >= last_recovery_deadline;
 if (s->virtual_display_failed && clear_guid_on_failed_recovery) s->virtual_display_guid_bytes.fill(0);
 if (!s->virtual_display_failed) {
  if (delay_recovery_device) {
   s->virtual_display_guid_bytes[0] = 7;
   s->virtual_display_device_id.clear();
  } else {
   s->virtual_display_device_id = "virtual";
   output = config::output = "virtual";
  }
 }
}
namespace util {
template<class F> struct guard_t { F callback; ~guard_t() { callback(); } };
template<class F> auto fail_guard(F callback) { return guard_t<F>{callback}; }
}
''' + function((root / 'src/nvhttp.cpp').read_text(), '    bool recover_failed_capture_for_session(') + r'''
namespace platf::virtual_display_cleanup {
int cleanups = 0;
bool run(const char *, bool restore) { assert(restore); ++cleanups; return true; }
}
''' + function((root / 'src/nvhttp.cpp').read_text(), '  bool recover_capture_display_for_webrtc(') + '\n' + function((root / 'src/nvhttp.cpp').read_text(), '  void rollback_capture_display_recovery(') + r'''
void exercise_initial_resume_apply(std::optional<int> request, bool already_armed, bool expected_revert) {
 auto launch_session = std::make_shared<rtsp_stream::launch_session_t>();
 launch_session->virtual_display = true;
 const bool previously_preapplied = !apply_ok;
 launch_session->display_config_preapplied = previously_preapplied;
 rtsp_physical_fallback_t physical_fallback{capture_clock::now() + std::chrono::seconds(8)};
 const auto display_startup_cancelled = [] { return false; };
 bool revert_display_configuration = already_armed;
''' + function((root / 'src/nvhttp.cpp').read_text(), '        if (request) {\n          // Display setup is best effort; a locked desktop must remain reachable.') + r'''
 assert(revert_display_configuration == expected_revert);
 assert(physical_fallback.display_apply_attempted == request.has_value());
 assert(launch_session->display_config_preapplied == (request ? apply_ok : previously_preapplied));
 if (request) assert(physical_fallback.virtual_layout_applied == apply_ok);
}
int main() {
 exercise_initial_resume_apply(std::nullopt, false, false);
 exercise_initial_resume_apply(1, false, true); // Confirmed mutation arms abort restoration.
 exercise_initial_resume_apply(1, true, true);
 apply_ok = false;
 exercise_initial_resume_apply(1, false, true); // An uncertain dispatched APPLY also arms it.
 apply_ok = true;
 using enum video::capture_probe_result_e;
 using namespace std::chrono_literals;
 config::video.virtual_display_fast_fallback = true;
 for (bool succeeds : {false, true}) {
  rtsp_stream::launch_session_t encoder_session;
  encoder_session.virtual_display = true;
  rtsp_physical_fallback_t fallback {capture_clock::time_point{8s}};
  fallback.sampled = fallback.physical_capture_ready = true;
  for (auto elapsed : {4999ms, 5000ms, 5001ms}) {
   capture_clock::time = {}; calls.clear(); encoder_ok = succeeds;
   next_encoder_elapsed = elapsed;
   const auto result = probe_rtsp_startup_encoder(encoder_session, fallback);
   assert(result.has_value() == (elapsed < 5000ms));
   if (result) assert(*result == !succeeds);
   assert(calls == std::vector<std::string>{"encoder"});
  }
 }
 encoder_ok = true; capture_clock::time = {}; calls.clear();
 audio::display_change_hold_t audio;
 bool last_preapplied = false, last_physical_fallback = false, last_encoder_failed = false, last_revert_requested = false;
 unsigned last_identity_token = 0;
 auto run = [&](std::vector<video::capture_probe_result_e> results, bool may_change = true, bool input = false, bool secondary = false, bool use_pin = true, std::optional<std::string> virtual_id = std::nullopt, bool sample = false, bool encoder_failed = false, bool virtual_creation_failed = false, bool encoder_deferred = false) {
  calls.clear(); hdr_outputs.clear(); video::results = std::move(results); config::physical_pin.reset();
  auto session = std::make_shared<rtsp_stream::launch_session_t>();
  session->input_only = input; session->secondary_game_client = secondary;
  std::optional<std::string> output = use_pin ? std::optional<std::string>{"physical"} : std::nullopt; config::output = output;
  if (virtual_id) {
   session->virtual_display = true;
   session->virtual_display_device_id = *virtual_id;
   if (pending_virtual_guid) session->virtual_display_guid_bytes[0] = 7;
   session->display_config_preapplied = false;
   output = *virtual_id;
   config::output = output;
  }
  if (!initial_display_apply_attempted) {
   session->virtual_display_layout_override = config::video_t::virtual_display_layout_e::exclusive;
   session->dd_config_option_override = config::video_t::dd_t::config_option_e::ensure_only_display;
  }
  session->virtual_display_failed = virtual_creation_failed;
  std::optional<unsigned> hint = 7;
  bool revert = false;
  VDISPLAY::policy::retained_resume_recovery_rearm_t rearm;
  rearm.stage(VDISPLAY::policy::retained_resume_reuse_path_e::prepared_existing_display, [] {});
  capture_clock::time = {};
  last_recovery_deadline = {};
  rtsp_physical_fallback_t fallback {capture_clock::now() + display_helper_integration::kStreamStartApplyVerificationTimeout};
  fallback.start_recovery_monitor = [] {};
  if (sample) {
   if (restore_starts_after_sample) restoring = false;
   sampling_desktop = true;
   fallback.remember_desktop(*session);
   sampling_desktop = false;
   if (restore_starts_after_sample) restoring = true;
  }
  if (activate_monitor_after_sample) display_helper_integration::desktop->back().push_back("physical-3");
  if (attach_second_after_sample) display_helper_integration::desktop->push_back({"physical-1"});
  if (merge_live_clones_after_sample) {
   auto &topology = *display_helper_integration::desktop;
   topology.front().insert(topology.front().end(), topology.back().begin(), topology.back().end());
   topology.front().push_back("physical-3");
   topology.pop_back();
  }
  if (split_saved_clones_after_sample) {
   display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-1"}, {"physical-2", "physical-3"}};
  }
  if (disable_monitor_after_sample) {
   display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-1"}};
   physical_active = false;
  }
  if (attach_unknown_after_sample) display_helper_integration::desktop->back().push_back("unknown");
  if (lose_topology_after_sample) display_helper_integration::desktop.reset();
  fallback.display_apply_pending = display_apply_may_mutate;
  fallback.display_apply_attempted = initial_display_apply_attempted;
  fallback.virtual_layout_applied = prior_virtual_layout_applied;
  if (lose_physical_after_sample) physical_active = false;
  if (display_helper_integration::unplug_saved_physical_after_sample ||
      display_helper_integration::reconnect_saved_physical_before_retry) {
   physical_active = second_physical_active = false;
   display_helper_integration::desktop = display_helper_integration::topology_t{{"selected-virtual"}};
  }
  capture_clock::time += startup_elapsed;
  const auto result = recover_failed_capture_for_session(session, audio, output, hint, may_change, false, revert, &rearm, true, sample ? &fallback : nullptr, &encoder_failed, encoder_deferred);
  if (!initial_display_apply_attempted && fallback.display_apply_pending) assert(revert);
  if (session->capture_display_recovery) assert(revert || fallback.used);
  if (fallback.used) assert(!rearm.pending() && !fallback.start_recovery_monitor);
  if (result && session->virtual_display && !fallback.used &&
      std::count(calls.begin(), calls.end(), "create") == 0) assert(rearm.pending() && fallback.start_recovery_monitor);
  if (fallback.used) {
   assert(!session->virtual_display && session->virtual_display_failed && output);
   assert(config::physical_pin == output && !hint && !encoder_failed);
  }
  last_physical_fallback = fallback.used;
  last_encoder_failed = encoder_failed;
  last_preapplied = session->display_config_preapplied;
  last_revert_requested = revert;
  last_identity_token = session->normal_vdd_identity_token;
  return result;
 };
 active = true; cache_ok = false;
 assert(!run({}, true, false, false, true, std::nullopt, true, false, false, true));
 assert(last_encoder_failed && calls.empty());
 cache_ok = true;
 assert(run({}, true, false, false, true, std::nullopt, true, false, false, true));
 active = false; cache_ok = false;
 assert(!run({}, false, false, false, true, std::nullopt, true, false, false, true) && last_encoder_failed);
 assert(run({}, true, true, false, true, std::nullopt, true, false, false, true)); // Input-only admission has no encoder.
 cache_ok = true;
 assert(run({ready})); assert((calls == std::vector<std::string>{"capture"}));
 assert(run({capture_failed})); assert((calls == std::vector<std::string>{"capture"}));
 auto run_virtual = [&](std::vector<video::capture_probe_result_e> results, std::string device_id = "selected-virtual") {
  video::first_probed_output.reset();
  return run(std::move(results), true, false, false, true, device_id);
 };
 assert(run_virtual({ready}));
 assert(video::first_probed_output == "selected-display" && calls.size() == 1);
 selected_output_lookup_delay = std::chrono::seconds(8);
 assert(run({ready, ready}, true, false, false, true, "selected-virtual", true));
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 config::video.virtual_display_fast_fallback = false;
 platf::dxgi::secure = true;
 assert(run({ready}, true, false, false, true, "selected-virtual", true));
 assert((calls == std::vector<std::string>{"capture"}) && config::output == "selected-virtual");
 platf::dxgi::secure = false;
 config::video.virtual_display_fast_fallback = true;
 selected_output_lookup_delay = std::chrono::milliseconds(0);
 rename_virtual_during_probe = true;
 assert(run_virtual({ready}));
 assert(selected_display_renamed && (calls == std::vector<std::string>{"capture"}));
 rename_virtual_during_probe = selected_display_renamed = false;
 assert(run_virtual({capture_failed})); // An active virtual display may be on the secure desktop.
 assert(video::first_probed_output == "selected-display" && calls.size() == 1);
 lose_display_during_open = true;
 assert(run_virtual({ready, ready})); // A successful open can race the output disappearing.
 assert(video::first_probed_output == "selected-display" && std::count(calls.begin(), calls.end(), "create") == 1);
 lose_display_during_open = false;
 assert(run_virtual({ready})); // A physical fallback must never satisfy the missing virtual target.
 assert(video::first_probed_output == "virtual" && std::count(calls.begin(), calls.end(), "create") == 1);
 assert(run_virtual({ready}, "")); // An unpublished identity must also go through recovery.
 assert(video::first_probed_output == "virtual" && std::count(calls.begin(), calls.end(), "create") == 1);
 selected_display_active = pending_virtual_guid = true;
 VDISPLAY::late_device = "selected-virtual";
 initial_display_apply_attempted = false;
 assert(run({ready}, true, false, false, true, "", true) && last_preapplied && last_revert_requested);
 assert((calls == std::vector<std::string>{"request", "apply", "capture"}));
 apply_ok = false;
 assert(run({ready}, true, false, false, true, "", true) && !last_preapplied && last_revert_requested);
 apply_ok = true;
 display_helper_integration::helpers::request_available = false;
 assert(run({ready}, true, false, false, true, "", true) && !last_preapplied && !last_revert_requested);
 assert((calls == std::vector<std::string>{"capture"}));
 display_helper_integration::helpers::request_available = true;
 initial_display_apply_attempted = true;
 lose_encoder_cache_during_probe = true;
 assert(run({ready, ready}, true, false, false, true, "", true) && !last_encoder_failed);
 assert((calls == std::vector<std::string>{"capture", "encoder", "capture"}));
 cache_ok = true; encoder_ok = false;
 lose_encoder_cache_during_probe = true;
 assert(!run({ready}, true, false, false, true, "", true) && last_encoder_failed);
 cache_ok = encoder_ok = true;
 assert(run_virtual({ready}, ""));
 assert(video::first_probed_output == "selected-display" && config::output == "selected-virtual" && calls.size() == 1);
 selected_display_active = pending_virtual_guid = false;
 delay_recovery_device = true;
 VDISPLAY::late_device = "virtual";
 assert(run_virtual({ready}, ""));
 assert(video::first_probed_output == "virtual" && config::output == "virtual" && std::count(calls.begin(), calls.end(), "create") == 1);
 VDISPLAY::late_device.reset();
 assert(!run_virtual({}, "") && std::count(calls.begin(), calls.end(), "capture") == 0);
 delay_recovery_device = false;
 recovery_display_active = false;
 assert(!run_virtual({}));
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 assert(std::count(calls.begin(), calls.end(), "capture") == 0);
 recovery_display_active = selected_display_active = true;
 config::video.output_name = "missing-configured-display";
 assert(run({display_unavailable, ready}, true, false, false, false));
 assert(video::first_probed_output == "missing-configured-display" && last_identity_token == 7);
 assert(run({ready}));
 assert(!video::first_probed_output); // Session pin retains normal fallback semantics.
 config::video.output_name = "virtual-selection";
 assert(run({ready}, true, false, false, false));
 assert(!video::first_probed_output);
 config::video.output_name.clear();
 assert(run({display_unavailable, ready}));
 assert((calls == std::vector<std::string>{"capture", "clear_hint", "disarm", "create", "request", "apply", "capture"}));
 assert(!run({display_unavailable, display_unavailable}));
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 assert(run({}, false)); assert(calls.empty());
 protected_peer = true; assert(!run({display_unavailable})); assert(calls.size() == 1); protected_peer = false;
 assert(run({}, true, false, true)); assert(calls.empty());
 assert(run({}, true, true)); assert(calls.empty());
 active = true; assert(run({})); assert(calls.empty()); active = false;
 creation_ok = false; assert(!run({display_unavailable})); assert(calls.back() == "create"); creation_ok = true;
 apply_ok = false; assert(run({display_unavailable, ready}));
 assert(calls.back() == "capture" && !last_preapplied);
 assert(run({display_unavailable, capture_failed})); // A secure desktop keeps its ordinary runtime retries.
 assert(calls.back() == "capture" && !last_preapplied);
 assert(!run({display_unavailable, display_unavailable}));
 assert(calls.back() == "capture" && !last_preapplied); apply_ok = true;
 cache_ok = false; encoder_ok = false; assert(!run({display_unavailable})); assert(calls.back() == "encoder");
 assert(!run({ready}, true, false, false, true, "selected-virtual", true, true) && last_encoder_failed);
 assert(std::count(calls.begin(), calls.end(), "create") == 0); // Encoder-only failure cannot start exclusive VDD setup.
 selected_display_active = recovery_display_active = false;
 assert(!run({}, true, false, false, true, "selected-virtual", true, true) && !last_encoder_failed);
 selected_display_active = recovery_display_active = true;
 encoder_ok = true; assert(run({display_unavailable, ready}));
 assert(std::count(calls.begin(), calls.end(), "encoder") == 1);
 config::video.output_name = "physical-name-2";
 physical_active = true;
 auto run_with_desktop = [&](std::vector<video::capture_probe_result_e> results, bool encoder_failed = false, bool encoder_deferred = false) {
  return run(std::move(results), true, false, false, true, "selected-virtual", true, encoder_failed, false, encoder_deferred);
 };
 desktop_encoder_ok = false;
 sampled_encoder_calls = 0;
 rtsp_physical_fallback_t no_physical_encoder {capture_clock::now() + std::chrono::seconds(8)};
 sampling_desktop = true;
 no_physical_encoder.remember_desktop(rtsp_stream::launch_session_t {});
 sampling_desktop = false;
 assert(sampled_encoder_calls > 0 && !no_physical_encoder.physical_capture_ready && no_physical_encoder.virtual_deadline() == no_physical_encoder.normal_deadline);
 desktop_encoder_ok = true;
 display_helper_integration::snapshot_completed = false;
 rtsp_physical_fallback_t unconfirmed {capture_clock::now() + std::chrono::seconds(8)};
 unconfirmed.remember_desktop(rtsp_stream::launch_session_t {});
 assert(unconfirmed.topology.empty() && !unconfirmed.physical_capture_ready);
 display_helper_integration::snapshot_completed = true;
 sampling_desktop = true;
 unconfirmed.remember_desktop(rtsp_stream::launch_session_t {});
 assert(unconfirmed.topology.empty()); // Later callers cannot silently resample after creation.
 unconfirmed.remember_desktop(rtsp_stream::launch_session_t {}, true);
 assert(!unconfirmed.topology.empty());
 rtsp_physical_fallback_t transient_snapshot {capture_clock::now() + std::chrono::seconds(8)};
 display_helper_integration::snapshot_times_out_once = true;
 {
  auto launch_session = std::make_shared<rtsp_stream::launch_session_t>();
  auto *physical_fallback = &transient_snapshot;
  const bool sample_before_creation = true;
''' + function((root / 'src/nvhttp.cpp').read_text(), '            if (sample_before_creation) {') + r'''
 }
 assert(!transient_snapshot.topology.empty() && transient_snapshot.physical_capture_ready);
 sampling_desktop = false;
 const auto desktop_before_encoder_timeout = display_helper_integration::desktop;
 display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-2"}, {"selected-virtual"}};
 next_encoder_elapsed = std::chrono::seconds(5);
 assert(!run_with_desktop({ready, capture_failed}, false, true) && !last_physical_fallback && last_encoder_failed);
 assert(std::count(calls.begin(), calls.end(), "create") == 0 && video::results.empty());
 assert(last_recovery_deadline == capture_clock::time_point{});
 next_encoder_elapsed = std::chrono::seconds(8);
 assert(!run_with_desktop({ready}, false, true) && last_encoder_failed);
 assert(std::count(calls.begin(), calls.end(), "create") == 0);
 display_helper_integration::desktop = desktop_before_encoder_timeout;
 cache_ok = true;
 for (int transition : {1, 2}) {
  platf::dxgi::secure = selected_display_active = true;
  change_locked_target_during_cache_check = transition;
  assert(run_with_desktop({no_frame, ready}) && !last_physical_fallback);
  assert(std::count(calls.begin(), calls.end(), "create") == 1 && video::results.empty());
 }
 platf::dxgi::secure = selected_display_active = true;
 change_locked_target_during_cache_check = 2;
 assert(run_with_desktop({ready, ready}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 1 && video::results.empty());
 platf::dxgi::secure = selected_display_active = true;
 change_locked_target_during_cache_check = 1;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(!platf::dxgi::secure && std::count(calls.begin(), calls.end(), "create") == 0 && video::results.empty());
 selected_display_active = true;
 platf::dxgi::secure = true;
 finish_probe_at_deadline = true;
 startup_elapsed = std::chrono::milliseconds(4999);
 assert(run_with_desktop({no_frame, ready}) && last_physical_fallback);
 assert(config::physical_pin == "physical-2");
 unlock_during_physical_probe = true;
 assert(run_with_desktop({no_frame, capture_failed, capture_failed, ready}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 1 && video::results.empty());
 unlock_during_physical_probe = false;
 platf::dxgi::secure = true;
 physical_probe_invalidates_virtual_cache = true;
 assert(run_with_desktop({no_frame, capture_failed, capture_failed, no_frame}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "encoder") == 1 && video::results.empty() && cache_ok);
 unlock_during_revalidated_virtual_probe = true;
 assert(run_with_desktop({no_frame, capture_failed, capture_failed, ready}) && !last_physical_fallback && !last_encoder_failed);
 assert(!platf::dxgi::secure && video::results.empty() && std::count(calls.begin(), calls.end(), "create") == 0);
 unlock_during_revalidated_virtual_probe = false;
 platf::dxgi::secure = true;
 virtual_encoder_after_physical_ok = false;
 assert(!run_with_desktop({no_frame, capture_failed, capture_failed, capture_failed, capture_failed}) && last_encoder_failed);
 virtual_encoder_after_physical_ok = cache_ok = true;
 physical_probe_invalidates_virtual_cache = false;
 lose_physical_after_sample = true;
 second_physical_active = false;
 physical_active = true;
 assert(run_with_desktop({no_frame}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "clear_hint") == 1);
 lose_physical_after_sample = false;
 physical_active = true;
 platf::dxgi::secure = false;
 finish_probe_at_deadline = true;
 startup_elapsed = std::chrono::milliseconds(4999);
 assert(run_with_desktop({ready, ready}) && !last_physical_fallback);
 assert((calls == std::vector<std::string>{"capture"}));
 finish_probe_at_deadline = false;
 startup_elapsed = std::chrono::milliseconds(0);
 second_physical_active = first_sample_stalls = true;
 assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-1");
 first_sample_stalls = second_physical_active = false;
 display_apply_may_mutate = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert((calls == std::vector<std::string>{"clear_hint", "physical_apply", "physical_encoder", "capture"}));
 using display_helper_integration::topology_t;
 assert((display_helper_integration::applied_physical_topology == topology_t{{"physical-1"}, {"physical-2"}}));
 display_apply_may_mutate = false;
 second_physical_active = physical_active = true;
 creation_ok = false;
 disable_monitor_after_sample = true;
 const auto saved_desktop_before_user_change = display_helper_integration::desktop;
 assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-1");
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 assert((display_helper_integration::desktop == topology_t{{"physical-1"}}));
 disable_monitor_after_sample = false;
 creation_ok = true;
 display_helper_integration::desktop = saved_desktop_before_user_change;
 second_physical_active = false;
 physical_active = false;
 display_apply_may_mutate = true;
 config::video.output_name = "physical-1";
 assert(run_with_desktop({ready, ready}, true) && !last_physical_fallback);
 creation_ok = false;
 assert(run_with_desktop({display_unavailable, ready}) && config::physical_pin == "physical-1");
 creation_ok = true;
 assert(second_physical_active && !physical_active);
 physical_active = true;
 second_physical_active = false;
 const auto desktop_before_late_preference = display_helper_integration::desktop;
 display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-2"}};
 second_physical_active = attach_second_after_sample = true;
 for (const auto &preferred : {"physical-name-1", "physical-1", "missing"}) {
  config::video.output_name = preferred;
  assert(run_with_desktop({ready}, true) && last_physical_fallback);
  assert(config::physical_pin == (std::string(preferred) == "missing" ? "physical-2" : "physical-1"));
 }
 second_physical_active = attach_second_after_sample = false;
 display_helper_integration::desktop = desktop_before_late_preference;
 config::video.output_name = "physical-name-2";
 activate_monitor_after_sample = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert((display_helper_integration::applied_physical_topology == topology_t{{"physical-1"}, {"physical-2", "physical-3"}}));
 display_helper_integration::desktop = topology_t{{"physical-1"}, {"physical-2"}};
 assert(run_with_desktop({capture_failed, ready}, true) && config::physical_pin == "physical-3");
 assert(video::results.empty());
 display_apply_may_mutate = false;
 display_helper_integration::desktop = topology_t{{"physical-1"}, {"physical-2"}};
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 activate_monitor_after_sample = false;
 display_helper_integration::desktop = topology_t{{"physical-1", "selected-virtual"}, {"other-vdd"}, {"physical-2"}};
 merge_live_clones_after_sample = true;
 display_apply_may_mutate = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert((display_helper_integration::applied_physical_topology == topology_t{{"physical-1", "physical-2", "physical-3"}}));
 merge_live_clones_after_sample = false;
 display_helper_integration::desktop = topology_t{{"physical-1", "physical-2", "selected-virtual"}, {"other-vdd"}};
 split_saved_clones_after_sample = true;
 display_apply_may_mutate = false;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 split_saved_clones_after_sample = false;
 display_helper_integration::desktop = topology_t{{"physical-1", "selected-virtual"}, {"other-vdd"}, {"physical-2"}};
 assert(run_with_desktop({no_frame, no_frame, ready}) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 selected_display_active = false;
 recovery_at_capacity = true;
 assert(!run_with_desktop({ready}) && !config::physical_pin);
 recovery_at_capacity = false;
 recovery_catalog_rejected = true;
 assert(!run_with_desktop({ready}) && !config::physical_pin);
 recovery_catalog_rejected = false;
 creation_ok = false;
 assert(run_with_desktop({ready}) && last_physical_fallback);
 assert(!run_with_desktop({capture_failed, capture_failed}) && !config::physical_pin);
 attach_unknown_after_sample = true;
 display_apply_may_mutate = true;
 assert(!run_with_desktop({}, true) && !config::physical_pin);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 attach_unknown_after_sample = display_apply_may_mutate = false;
 display_helper_integration::desktop->back().pop_back();
 second_physical_active = true;
 assert(run_with_desktop({capture_failed, ready}) && config::physical_pin == "physical-1");
 display_apply_may_mutate = true;
 expire_first_physical_apply = true;
 assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-1");
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 2);
 second_physical_active = false;
 const auto desktop_before_timed_apply = display_helper_integration::desktop;
 display_helper_integration::desktop = topology_t{{"physical-2", "selected-virtual"}};
 expire_first_physical_apply = physical_apply_may_have_written = true;
 assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-2");
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 2);
 physical_apply_may_have_written = false;
 display_helper_integration::desktop = desktop_before_timed_apply;
 const auto desktop_before_unplug = display_helper_integration::desktop;
 const bool physical_before_unplug = physical_active, second_before_unplug = second_physical_active;
 const bool pending_before_unplug = std::exchange(display_apply_may_mutate, true);
 display_helper_integration::unplug_saved_physical_after_sample = true;
 for (bool cloned : {false, true}) {
  display_helper_integration::desktop = cloned ? topology_t{{"physical-1", "physical-2"}} :
                                                               topology_t{{"physical-1"}, {"physical-2"}};
  physical_active = second_physical_active = true;
  assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-1");
  assert(std::count(calls.begin(), calls.end(), "physical_apply") == 1);
  assert((display_helper_integration::applied_physical_topology == topology_t{{"physical-1"}}));
 }
 display_helper_integration::unplug_saved_physical_after_sample = false;
 display_helper_integration::reconnect_saved_physical_before_retry = true;
 display_helper_integration::desktop = topology_t{{"physical-1", "physical-2"}};
 physical_active = second_physical_active = true;
 assert(run_with_desktop({ready}, true) && config::physical_pin == "physical-1");
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 2);
 assert((display_helper_integration::applied_physical_topology == topology_t{{"physical-1", "physical-2"}}));
 display_helper_integration::reconnect_saved_physical_before_retry = false;
 display_helper_integration::desktop = topology_t{{"physical-1"}, {"physical-2"}};
 physical_active = second_physical_active = true;
 const bool selected_before_late_output = std::exchange(selected_display_active, true);
 display_helper_integration::activate_physical_during_candidate_query = true;
 assert(run_with_desktop({ready, ready}, true) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0 && std::count(calls.begin(), calls.end(), "create") == 0);
 assert(display_helper_integration::desktop->back() == std::vector<std::string>{"physical-3"});
 selected_display_active = selected_before_late_output;
 display_helper_integration::desktop = desktop_before_unplug;
 physical_active = physical_before_unplug; second_physical_active = second_before_unplug;
 display_apply_may_mutate = pending_before_unplug;
 topology_applied = false; physical_active = true;
 assert(!run_with_desktop({}) && std::count(calls.begin(), calls.end(), "physical_apply") == 4);
 topology_applied = true; physical_active = true; encoder_ok = false;
 assert(!run_with_desktop({}) && std::count(calls.begin(), calls.end(), "physical_encoder") > 0);
 encoder_ok = true; restore_starts_after_sample = true;
 assert(!run_with_desktop({}) && std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 restore_accepts_disarm = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "disarm_physical_restore") == 1);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 1);
 restore_accepts_disarm = false;
 restoring = true;
 restore_clears_on_disarm = true;
 restore_check_elapsed = std::chrono::milliseconds(1400);
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(last_physical_apply_deadline == capture_clock::time_point{std::chrono::milliseconds(1550)});
 restore_starts_after_sample = false;
 restore_starts_during_sample = true;
 display_apply_may_mutate = false;
 restoring = false;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 restore_starts_during_sample = false;
 restore_clears_on_disarm = false;
 restoring = false;
 const auto saved_desktop = display_helper_integration::desktop;
 lose_topology_after_sample = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 display_helper_integration::desktop = saved_desktop;
 display_apply_may_mutate = true;
 assert(!run_with_desktop({}, true) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 display_helper_integration::desktop = saved_desktop;
 lose_topology_after_sample = display_apply_may_mutate = false;
 selected_display_active = true;
 assert(!run_with_desktop({capture_failed, capture_failed, capture_failed, capture_failed}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 2);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 assert(!run_with_desktop({capture_failed, capture_failed, capture_failed, capture_failed}, true) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 using namespace std::chrono_literals;
 capture_clock::time = {};
 assert(rtsp_physical_fallback_t::restore_deadline(true) == capture_clock::time_point{4s});
 capture_clock::time += 3s; // Time spent clearing the old restore precedes virtual setup.
 rtsp_physical_fallback_t after_restore {capture_clock::now() + display_helper_integration::kStreamStartApplyVerificationTimeout};
 after_restore.physical_capture_ready = true;
 assert(after_restore.virtual_deadline() == capture_clock::time_point{8s});
 const bool creation_before_secure_retry = std::exchange(creation_ok, true);
 platf::dxgi::secure = true;
 assert(run_with_desktop({capture_failed, no_frame, no_frame}, true) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 0); // Locked target keeps runtime retry after encoder validation.
 platf::dxgi::secure = false;
 creation_ok = creation_before_secure_retry;
 display_apply_may_mutate = true;
 physical_probe_times = {1500ms, 200ms};
 assert(run_with_desktop({capture_failed, capture_failed, ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 1);
 creation_ok = true;
 assert(!run_with_desktop({capture_failed, capture_failed, capture_failed, capture_failed, capture_failed, capture_failed}, true) && !last_physical_fallback);
 assert(run_with_desktop({capture_failed, capture_failed, capture_failed, ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 2);
 creation_time = 2500ms;
 physical_probe_times = {1500ms, 200ms};
 assert(run_with_desktop({capture_failed, capture_failed, capture_failed, ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 2);
 creation_time = std::chrono::milliseconds(0);
 assert(run_with_desktop({capture_failed, ready, ready}, true) && !last_physical_fallback);
 selected_display_active = false;
 display_apply_may_mutate = false;
 protected_peer = true;
 assert(!run_with_desktop({}) && calls.empty());
 protected_peer = false;
 creation_ok = true; physical_active = true; cache_ok = true;
 // Configured adapter selection applies to both sampling and final fallback.
 config::video.adapter_name = "other-gpu";
 creation_ok = false;
 assert(!run({}, true, false, false, true, std::nullopt, true, false, true));
 assert(!last_physical_fallback);
 config::video.adapter_name = "missing";
 assert(!rtsp_physical_fallback_t::adapter_allowed(platf::adapter_id_t{1,2}));
 config::video.adapter_name.clear();
 config::video.adapter_pnp_id = "other-pnp";
 assert(!run({}, true, false, false, true, std::nullopt, true, false, true));
 config::video.adapter_pnp_id.clear();
 creation_ok = true;
 const auto desktop_before_monitor_fence = display_helper_integration::desktop;
 display_helper_integration::desktop = topology_t{{"physical-2"}};
 pending_virtual_guid = true;
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 1);
 pending_virtual_guid = false;
 display_helper_integration::desktop = desktop_before_monitor_fence;
 // An inconclusive desktop sample permits full virtual recovery even in fast
 // mode. A working physical output must still get a bounded check after 12.6s.
 const auto original_topology = display_helper_integration::desktop;
 display_helper_integration::desktop = topology_t{{"physical-2"}};
 desktop_can_capture = creation_ok = false;
 startup_elapsed = 7s;
 creation_time = 5600ms;
 physical_probe_times = {400ms};
 assert(run_with_desktop({ready}) && last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{15s});
 assert(capture_clock::now() == capture_clock::time_point{13s} && config::physical_pin == "physical-2");
 physical_probe_times = {2000ms};
 assert(!run_with_desktop({ready}) && !config::physical_pin);
 assert(physical_probe_times.empty());
 // An inconclusive preflight gets one physical attempt after virtual recovery.
 physical_probe_times = {400ms};
 assert(!run({capture_failed}, true, false, false, true, std::nullopt, true, false, true));
 assert(!config::physical_pin && physical_probe_times.empty());
 assert(std::count(calls.begin(), calls.end(), "physical_encoder") == 1);
 desktop_can_capture = creation_ok = true;
 display_helper_integration::desktop = original_topology;
 // Even with a working monitor, slow mode gives virtual recovery its own
 // full window after startup. Reproduce a successful 12.6-second startup.
 config::video.virtual_display_fast_fallback = false;
 rtsp_physical_fallback_t slow {capture_clock::now() + 8s};
 slow.sampled = true;
 rtsp_stream::launch_session_t failed_creation {};
 failed_creation.virtual_display_failed = true;
 calls.clear();
 assert(!probe_rtsp_startup_encoder(failed_creation, slow) && calls.empty());
 startup_elapsed = 7s;
 creation_time = 5600ms;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{15s});
 assert(capture_clock::now() == capture_clock::time_point{12600ms} && !config::physical_pin);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 startup_elapsed = 8s;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{16s});
 // An inconclusive physical sample must not bypass virtual recovery.
 startup_elapsed = creation_time = 0ms;
 desktop_encoder_ok = false;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(!last_physical_fallback && std::count(calls.begin(), calls.end(), "create") == 1);
 desktop_encoder_ok = true;
 startup_elapsed = creation_time = 8s;
 // Only after recovery times out does the bounded physical probe start.
 creation_time = 8s;
 physical_probe_times = {400ms};
 assert(run_with_desktop({ready}) && last_physical_fallback);
 assert(capture_clock::now() == capture_clock::time_point{16400ms});
 assert(hdr_outputs == std::vector<std::string>{"physical-2"});
 assert(std::find(calls.begin(), calls.end(), "physical_encoder") != calls.end());
 assert(std::find(calls.begin(), calls.end(), "create") < std::find(calls.begin(), calls.end(), "physical_encoder"));
 assert(calls.back() == "capture");
 physical_probe_times = {2000ms};
 assert(!run_with_desktop({ready}) && !last_physical_fallback);
 assert(hdr_outputs.empty());
 startup_elapsed = creation_time = 0ms;
 // Normal recovery tries virtual creation or encoder validation before physical fallback.
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(!last_physical_fallback && config::output == "virtual");
 selected_display_active = true;
 assert(run_with_desktop({ready, ready}, true) && !last_physical_fallback && !last_encoder_failed);
 assert(std::count(calls.begin(), calls.end(), "create") == 0); // Retry on the existing virtual target.
 cache_ok = false;
 next_encoder_elapsed = 8s;
 assert(run_with_desktop({ready, ready}, false, true) && last_physical_fallback && !last_encoder_failed);
 assert(std::count(calls.begin(), calls.end(), "create") == 0); // Failed encoding may use physical fallback, not exclusive VDD setup.
 cache_ok = true;
 assert(run_with_desktop({no_frame, no_frame, ready}) && last_physical_fallback);
 assert(std::find(calls.begin(), calls.end(), "physical_encoder") != calls.end());
 assert(std::find(calls.begin(), calls.end(), "apply") < std::find(calls.begin(), calls.end(), "physical_encoder"));
 selected_display_active = false;
 creation_ok = false;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(last_physical_fallback && config::physical_pin == "physical-2");
 assert(std::find(calls.begin(), calls.end(), "physical_encoder") != calls.end());
 assert(std::find(calls.begin(), calls.end(), "create") < std::find(calls.begin(), calls.end(), "physical_encoder"));
 protected_peer = true;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(last_physical_fallback && std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 assert(hdr_outputs.empty());
 protected_peer = false;
 creation_ok = true;
 selected_display_active = true;
 assert(run({ready}) && calls.size() == 1); // An explicit physical stream still works.
 for (bool fast : {false, true}) {
  config::video.virtual_display_fast_fallback = fast;
  // Outside a secure desktop, an RTSP virtual capture error is not a frame.
  assert(run_with_desktop({capture_failed, ready}) && !last_physical_fallback);
  assert(std::count(calls.begin(), calls.end(), "create") == 1 && config::output == "virtual");
  for (const auto initial : {capture_failed, no_frame}) {
   assert(run_with_desktop({initial, capture_failed, ready}) && last_physical_fallback);
   assert(config::physical_pin == "physical-2" && video::results.empty());
  }
  platf::dxgi::secure = true;
  startup_elapsed = fast ? 5s : 8s;
  for (const auto result : {no_frame, capture_failed}) {
   if (fast) {
    assert(run_with_desktop({result, ready}) && last_physical_fallback);
    assert(config::physical_pin == "physical-2" && video::results.empty());
   } else {
    assert(run_with_desktop({result}) && !last_physical_fallback);
    assert(video::first_probed_output == "selected-display" && config::output == "selected-virtual");
    assert((calls == std::vector<std::string>{"capture"}));
   }
  }
  cache_ok = false;
  if (fast) {
   assert(run_with_desktop({no_frame, no_frame, ready}, false, true) && last_physical_fallback);
   assert(config::physical_pin == "physical-2" && video::results.empty());
  } else {
   assert(run_with_desktop({no_frame, no_frame}, false, true) && !last_physical_fallback);
   assert((calls == std::vector<std::string>{"capture", "encoder", "capture"}));
  }
  // Losing the exact target after capture but during deferred encoder validation
  // invalidates the lock-screen retry. Fast mode is out of time, slow mode can recover.
  lose_display_during_encoder = true;
  next_encoder_elapsed = 500ms;
  assert(run_with_desktop({no_frame, ready}, false, true));
  assert(!selected_display_active && !last_encoder_failed && last_physical_fallback == fast);
  assert(config::output == (fast ? "physical-2" : "virtual") && video::results.empty());
  selected_display_active = true;
  encoder_ok = false;
  assert(!run_with_desktop({no_frame}, false, true) && last_encoder_failed);
  encoder_ok = cache_ok = true;
  startup_elapsed = 0ms;
  lose_display_during_open = true;
  assert(run_with_desktop({no_frame, ready}) && !last_physical_fallback);
  assert(std::count(calls.begin(), calls.end(), "create") == 1);
  selected_display_active = true;
  lose_display_during_open = platf::dxgi::secure = false;
 }
 selected_display_active = false;
 platf::dxgi::secure = finish_recovery_probe_at_deadline = true;
 physical_probe_invalidates_virtual_cache = true;
 assert(run_with_desktop({no_frame, capture_failed, no_frame}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "encoder") == 1 && video::results.empty() && cache_ok);
 physical_probe_invalidates_virtual_cache = false;
 assert(run_with_desktop({no_frame, ready}) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 1 && video::results.empty());
 unlock_during_physical_probe = true;
 assert(!run_with_desktop({no_frame, capture_failed, no_frame, capture_failed}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 2 && video::results.empty());
 unlock_during_physical_probe = false;
 platf::dxgi::secure = true;
 config::video.virtual_display_fast_fallback = false;
 assert(run_with_desktop({no_frame}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{8s} && video::results.empty());
 config::video.virtual_display_fast_fallback = true;
 desktop_can_capture = false;
 assert(run_with_desktop({no_frame}) && !last_physical_fallback);
 desktop_can_capture = true;
 platf::dxgi::secure = finish_recovery_probe_at_deadline = false;
 creation_time = 4500ms;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{5s});
 creation_time = 6s;
 assert(run_with_desktop({ready}) && last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{5s});
 // A transient failure before the short cutoff still has the normal window.
 lose_physical_after_sample = true;
 topology_applied = false;
 startup_elapsed = 4500ms;
 creation_time = 0ms;
 creation_failures_remaining = 1;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 2);
 assert(last_recovery_deadline == capture_clock::time_point{8s});
 physical_active = true;
 lose_physical_after_sample = true;
 topology_applied = false;
 startup_elapsed = 6s;
 creation_time = 1s;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{8s});
 physical_active = true;
 startup_elapsed = 4500ms;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 2);
 assert(last_recovery_deadline == capture_clock::time_point{8s});
 lose_physical_after_sample = false;
 topology_applied = true;
 startup_elapsed = 0ms;
 creation_time = 6s;
 physical_active = false;
 display_helper_integration::desktop.reset();
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{8s});
 startup_elapsed = 8s;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(last_recovery_deadline == capture_clock::time_point{16s});
 selected_display_active = true;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert((calls == std::vector<std::string>{"capture"}));
 rtsp_physical_fallback_t expired {capture_clock::now()};
 rtsp_stream::launch_session_t virtual_session {};
 virtual_session.virtual_display = true;
 assert(!probe_rtsp_startup_encoder(virtual_session, expired));
 assert((calls == std::vector<std::string>{"capture"}));
 cache_ok = false;
 assert(run_with_desktop({ready, ready}, false, true) && !last_encoder_failed && !last_physical_fallback);
 assert((calls == std::vector<std::string>{"capture", "encoder", "capture"}));
 cache_ok = true;
 selected_display_active = false;
 startup_elapsed = 0ms;
 creation_time = 0ms;
 physical_active = true;
 selected_display_active = true;
 creation_ok = false;
 lose_physical_after_sample = restore_physical_during_recovery = true;
 assert(run_with_desktop({capture_failed, ready}) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") >= 1);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 lose_physical_after_sample = restore_physical_during_recovery = false;
 const auto desktop_before_guid_loss = display_helper_integration::desktop;
 display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-2"}, {"selected-virtual"}};
 config::video.virtual_display_fast_fallback = false;
 pending_virtual_guid = prior_virtual_layout_applied = clear_guid_on_failed_recovery = true;
 lose_physical_after_sample = true;
 physical_active = true;
 assert(run_with_desktop({capture_failed, ready}) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 1);
 pending_virtual_guid = prior_virtual_layout_applied = clear_guid_on_failed_recovery = false;
 display_helper_integration::desktop = desktop_before_guid_loss;
 lose_physical_after_sample = false;
 config::video.virtual_display_fast_fallback = true;
 assert(run_with_desktop({no_frame, ready}) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 creation_ok = true;
 assert(!run_with_desktop({no_frame, no_frame}) && !last_physical_fallback); // Unknown baseline cannot replace a verified virtual layout.
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 assert(!run_with_desktop({no_frame, no_frame, capture_failed}) && !last_physical_fallback);
 selected_display_active = false;
 second_physical_active = true;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(!last_physical_fallback && std::count(calls.begin(), calls.end(), "create") == 1);
 creation_ok = false;
 protected_peer = true;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(last_physical_fallback && config::physical_pin == "physical-2");
 assert((calls == std::vector<std::string>{"clear_hint", "physical_encoder", "capture"}));
 display_apply_may_mutate = true;
 assert(!run({}, true, false, false, true, std::nullopt, true, false, true) && calls.empty());
 display_apply_may_mutate = protected_peer = false;
 second_physical_active = false;
 display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-1"}, {"physical-2"}};
 topology_applied = false;
 assert(run({ready}, true, false, false, true, std::nullopt, true, false, true));
 assert(last_physical_fallback && std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 assert(run_with_desktop({ready}, true) && last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "physical_apply") == 0);
 topology_applied = creation_ok = true;
 display_helper_integration::desktop = display_helper_integration::topology_t{{"physical-1", "selected-virtual"}};
 display_helper_integration::desktop->front().push_back("unknown");
 cache_ok = true;
 assert(run_with_desktop({ready}) && !last_physical_fallback);
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 config::video.output_name.clear();
 // A disabled normal VDD mode must never veto actual display-failure recovery.
 assert(config::video.virtual_display_mode == config::video_t::virtual_display_mode_e::disabled);
 auto browser_physical = std::make_shared<rtsp_stream::launch_session_t>();
 browser_physical->virtual_display_failed = true;
 restoring = true;
 calls.clear(); config::output.reset(); video::results = {ready};
 assert(recover_capture_display_for_webrtc(browser_physical, audio));
 assert(!browser_physical->capture_display_recovery && calls == std::vector<std::string>{"capture"});
 restoring = false;
 auto browser = std::make_shared<rtsp_stream::launch_session_t>();
 calls.clear(); config::output.reset(); video::results = {display_unavailable, ready};
 assert(recover_capture_display_for_webrtc(browser, audio));
 assert(browser->capture_display_recovery && browser->virtual_display && browser->normal_vdd_identity_token == 0);
 rollback_capture_display_recovery(browser);
 assert(platf::virtual_display_cleanup::cleanups == 1);
 auto failed_browser = std::make_shared<rtsp_stream::launch_session_t>();
 calls.clear(); config::output.reset(); video::results = {display_unavailable, display_unavailable};
 assert(!recover_capture_display_for_webrtc(failed_browser, audio));
 assert(!config::output);
 rollback_capture_display_recovery(failed_browser);
 assert(platf::virtual_display_cleanup::cleanups == 2);
 auto normal = std::make_shared<rtsp_stream::launch_session_t>();
 rollback_capture_display_recovery(normal);
 assert(platf::virtual_display_cleanup::cleanups == 2);

 rtsp_physical_fallback_t fallback {capture_clock::time_point{}};
 rtsp_stream::launch_session_t catalog_session {};
 catalog_session.requested_resolution_only = true;
 assert(!fallback.can_sample_desktop(catalog_session));
 bool monitor_started = false;
 fallback.start_recovery_monitor = [&] {
  monitor_started = true;
  throw std::bad_alloc{};
 };
 fallback.start_monitor_after_admission();
 assert(monitor_started);
}
'''

abort_cleanup = common + r'''
namespace stream::session { struct cleanup_reservation_t { cleanup_reservation_t() {} }; }
namespace config { struct { struct { bool config_revert_on_disconnect = true; } dd; } video; }
struct abort_session_t { bool virtual_display = false; std::string virtual_display_catalog_error; };
auto launch_session = std::make_shared<abort_session_t>();
struct { bool created_virtual_display = false, used = false; } physical_fallback;
bool streaming = false;
bool has_stream_session_activity() { return streaming; }
namespace platf::virtual_display_cleanup {
int calls = 0;
bool run(const char *, bool) { ++calls; return true; }
}
namespace util {
template<class F> struct guard_t { F action; ~guard_t() { action(); } };
template<class F> auto fail_guard(F action) { return guard_t<F>{action}; }
}
'''
abort_source = (root / 'src/nvhttp.cpp').read_text()
abort_marker = 'auto virtual_display_teardown_guard = util::fail_guard([&]() {'
for abort_name in ('launch', 'resume'):
    declaration = re.search(r'(?m)^( *)void ' + abort_name + r'\([^;\n]*\)\s*\{', abort_source)
    assert declaration, abort_name + ' handler missing'
    following = re.search(r'(?m)^ {0,' + str(len(declaration[1])) +
                          r'}(?:void|bool|int|auto|std::[\w:<>]+)\s+\w+\s*\(', abort_source[declaration.end():])
    abort_end = declaration.end() + following.start() if following else len(abort_source)
    abort_handler = abort_source[declaration.start():abort_end]
    abort_log = '"' + abort_name.capitalize() + ' aborted before session start; removing virtual displays."'
    abort_position = abort_handler.rfind(abort_marker, 0, abort_handler.index(abort_log))
    assert abort_position >= 0, abort_name + ' teardown guard missing'
    abort_cleanup += 'void abort_' + abort_name + '() {\n' + function(abort_handler[abort_position:], abort_marker) + ');\n}\n'
abort_cleanup += r'''
int main() {
 for (auto abort : {abort_launch, abort_resume}) {
  launch_session->virtual_display = false;
  launch_session->virtual_display_catalog_error.clear();
  physical_fallback = {false, true};
  platf::virtual_display_cleanup::calls = 0;
  abort();
  assert(platf::virtual_display_cleanup::calls == 0); // Physical fallback did not create this retained VDD.
  physical_fallback.created_virtual_display = true;
  abort();
  assert(platf::virtual_display_cleanup::calls == 1);
  streaming = true;
  abort();
  assert(platf::virtual_display_cleanup::calls == 1);
  streaming = false;
  physical_fallback.created_virtual_display = false;
  launch_session->virtual_display = true;
  abort();
  assert(platf::virtual_display_cleanup::calls == 2); // Preserve upstream idle-virtual abort cleanup.
 }
}
'''

preservation = common + r'''
namespace display_helper_integration {
int snapshots = 0;
std::chrono::steady_clock::time_point snapshot_deadline;
bool snapshot_current_display_state(const std::function<bool()> &, std::chrono::steady_clock::time_point deadline) {
 ++snapshots;
 snapshot_deadline = deadline;
 return true;
}
}
void prepare_snapshot(bool no_active_sessions, bool capture_display_recovery, bool sample_physical_desktop = false) {
 std::function<bool()> display_startup_cancelled = [] { return false; };
 const std::chrono::steady_clock::time_point display_startup_deadline {std::chrono::seconds(8)};
''' + function((root / 'src/nvhttp.cpp').read_text(), '      if (no_active_sessions && !capture_display_recovery && !sample_physical_desktop) {') + r'''
}
int main() {
 prepare_snapshot(true, false);
 assert(display_helper_integration::snapshots == 1);
 assert(display_helper_integration::snapshot_deadline.time_since_epoch() == std::chrono::seconds(8));
 prepare_snapshot(true, true);
 assert(display_helper_integration::snapshots == 1); // Retry keeps the original restore baseline.
 prepare_snapshot(true, false, true);
 assert(display_helper_integration::snapshots == 1); // Physical sampling waits for its post-DISARM snapshot.

}
'''

# Execute each backend's actual early guards. The driver mutation boundary is
# represented by a return value after those guards, so unknown topology is
# exercised for both backends without a Windows desktop or installed driver.
startup = r'''
#include <cassert>
#include <mutex>
#include <optional>
#include <sstream>
#include <string>
#include <vector>
#include "src/platform/windows/virtual_display_policy.h"
#define BOOST_LOG(level) std::ostringstream()
struct LUID {};
struct snapshot_t { bool enumeration_available = false; std::vector<std::string> display_names; } physical;
auto active_physical_displays() { return physical; }
std::mutex g_ensure_display_acquire_mutex;
namespace platf {
enum class adapter_output_match_e { no_match };
auto adapter_drives_any_output(LUID, const std::vector<std::string> &) { return adapter_output_match_e::no_match; }
}
enum class ensure_display_readiness_e { existing_display };
struct ensure_display_result { ensure_display_readiness_e readiness{}; bool create = false; };
'''
for backend in ('SUNSHINE', 'SUDOVDA'):
    source = (root / f'src/platform/windows/virtual_display_{backend.lower()}.cpp').read_text()
    signature = f'VDISPLAY_{backend}::ensure_display_result VDISPLAY_{backend}::ensure_display('
    body = function(source, signature)
    body = body[:body.index('  if (required_adapter_luid) {')]
    body = body.replace(signature, f'ensure_display_result probe_{backend}(')
    startup += body + '  result.create = true; return result;\n}\n'
startup += r'''
int main() {
 for (auto probe : {&probe_SUNSHINE, &probe_SUDOVDA}) {
  physical = {false, {}};
  assert(probe(std::nullopt, true).create);
  assert(!probe(std::nullopt, false).create);
  physical = {true, {}};
  assert(probe(std::nullopt, true).create);
  assert(!probe(std::nullopt, false).create);
  physical = {true, {"physical"}};
  assert(!probe(std::nullopt, true).create);
 }
}
'''

http_source = (root / 'src/nvhttp.cpp').read_text()
call_marker = '      if (!launch_session->input_only && !recover_failed_capture_for_session('
resume_argument = http_source.index('!joining_existing_game_output, dispatch::include_request_identity_log_fields(trace_id),')
resume_start = http_source.rfind(call_marker, 0, resume_argument)
assert resume_start >= 0
resume_statement = function(http_source[resume_start:], call_marker)
base_source = (root / 'src/platform/windows/display_base.cpp').read_text()
classification_start = base_source.index('      if (enumeration_failed) {')
classification_end = base_source.index('      BOOST_LOG(error) << "Failed to locate an output device"', classification_start)
classification_body = base_source[classification_start:classification_end]

call_sites = common + r'''
#include <map>
namespace audio { struct display_change_hold_t {}; }
namespace rtsp_stream { struct launch_session_t { bool input_only=false, normal_vdd_capacity_rejected=false; std::string virtual_display_catalog_error; }; }
namespace dispatch { bool include_request_identity_log_fields(int) { return false; } }
struct Tree {
 std::map<std::string, int> numbers;
 std::map<std::string, std::string> strings;
 void put(const char *name, int value) { numbers[name] = value; }
 void put(const char *name, const char *value) { strings[name] = value; }
 void put(const char *name, const std::string &value) { strings[name] = value; }
};
std::string catalog_error;
int probes=0, continuations=0; bool may_change_seen=true, recovery_succeeded=true, capacity_rejected=false;
bool recover_failed_capture_for_session(const std::shared_ptr<rtsp_stream::launch_session_t> &session, audio::display_change_hold_t &, std::optional<std::string> &, std::optional<unsigned> &, bool may_change, bool, bool &, int *, bool, int *, bool *, bool) { ++probes;may_change_seen=may_change;session->normal_vdd_capacity_rejected=capacity_rejected;session->virtual_display_catalog_error=catalog_error;return recovery_succeeded; }
void launch_call(bool input, Tree &tree) {
 auto launch_session=std::make_shared<rtsp_stream::launch_session_t>();launch_session->input_only=input;
 audio::display_change_hold_t request_audio_hold;
 std::optional<std::string> pending_output_override;std::optional<unsigned> pending_adapter_hint;
 bool revert_display_configuration=false, encoder_probe_failed=false;int trace_id=0, physical_fallback=0;
 const std::optional<int> encoder_probe_result {0};
''' + function((root/'src/nvhttp.cpp').read_text(), '      if (!launch_session->input_only && !recover_failed_capture_for_session(') + r'''
 ++continuations;
}
void resume_call(bool input, bool joining_existing_game_output, Tree &tree) {
 auto launch_session=std::make_shared<rtsp_stream::launch_session_t>();launch_session->input_only=input;
 audio::display_change_hold_t request_audio_hold;
 std::optional<std::string> pending_output_override;std::optional<unsigned> pending_adapter_hint;
 bool revert_display_configuration=false, encoder_probe_failed=false;int trace_id=0,retained_resume_recovery_rearm=0, physical_fallback=0;
 const std::optional<int> encoder_probe_result {0};
''' + resume_statement + r'''
 ++continuations;
}
int main() {
 Tree launch, resume;
 launch_call(true,launch);resume_call(true,false,resume);assert(probes==0);
 launch_call(false,launch);assert(probes==1 && may_change_seen);
 resume_call(false,true,resume);assert(probes==2 && !may_change_seen);
 resume_call(false,false,resume);assert(probes==3 && may_change_seen);
 assert(continuations==5);
 continuations=0;
 recovery_succeeded = false;
 launch_call(false,launch);
 resume_call(false,false,resume);
 assert(launch.numbers.at("root.gamesession") == 0);
 assert(resume.numbers.at("root.resume") == 0);
 for (const auto &response : {launch, resume}) {
  assert(response.numbers.size() == 2 && response.numbers.at("root.<xmlattr>.status_code") == 503);
  assert(response.strings.size() == 1);
  assert(response.strings.at("root.<xmlattr>.status_message") == "The requested display is unavailable for capture. Try again.");
 }
 capacity_rejected = true;
 launch = {}; resume = {};
 launch_call(false,launch);
 resume_call(false,false,resume);
 assert(launch.numbers.at("root.gamesession") == 0);
 assert(resume.numbers.at("root.resume") == 0);
 for (const auto &response : {launch, resume}) {
  assert(response.numbers.at("root.<xmlattr>.status_code") == 409);
  assert(response.strings.at("root.<xmlattr>.status_message") == "Virtual display client limit reached");
 }
 catalog_error = "Catalog inspection failed";
 for (bool capacity : {false,true}) {
  capacity_rejected = capacity;
  launch = {}; resume = {};
  launch_call(false,launch); resume_call(false,false,resume);
  for (const auto &response : {launch,resume}) {
   assert(response.numbers.at("root.<xmlattr>.status_code") == 503);
   assert(response.strings.at("root.<xmlattr>.status_message") == catalog_error);
  }
 }

 assert(continuations==0); // Every rejection exits before the handler continuation.
}
'''

classification_init = common + r'''
#include "src/platform/windows/capture_initialization.h"
void classify(bool enumeration_failed,bool matched_attached_output,bool configured_adapter_present) {
 using platf::dxgi::capture_initialization_display_unavailable;
''' + classification_body + r'''
}
int main() {
 for(bool failed : {false,true}) for(bool attached : {false,true}) for(bool present : {false,true}) {
  platf::dxgi::capture_initialization_display_unavailable=false;
  classify(failed,attached,present);
  assert(platf::dxgi::capture_initialization_display_unavailable==(!failed && !attached && present));
 }
}
'''

filter_start = base_source.index('        if (selected_adapter_luid && !luid_equal(adapter_desc.AdapterLuid, *selected_adapter_luid))')
filter_end = base_source.index('        dxgi::output_t::pointer output_p;', filter_start)
adapter_filters = common + r'''
bool adapter_present(std::optional<int> selected_adapter_luid, bool use_legacy_adapter_name, std::wstring adapter_name, bool devices=true) {
 bool configured_adapter_present=false;
 struct Desc {int AdapterLuid;std::wstring Description;};
 auto luid_equal=[](int a,int b){return a==b;};
 std::vector<Desc> adapters;
 if(devices) adapters.push_back({7,L"GPU"});
 for(const auto &adapter_desc:adapters) {
''' + base_source[filter_start:filter_end] + r'''
 }
 return configured_adapter_present;
}
int main() {
 assert(adapter_present(std::nullopt,false,L"")); // Default adapter, even with zero outputs.
 assert(!adapter_present(std::nullopt,false,L"",false));
 assert(adapter_present(7,false,L""));assert(!adapter_present(8,false,L""));
 assert(adapter_present(std::nullopt,true,L"GPU"));assert(!adapter_present(std::nullopt,true,L"missing"));
}
'''

browser = (root/'src/webrtc_stream.cpp').read_text()
browser = browser[browser.index('    std::optional<std::string> start_webrtc_capture('):]
def guard_statement(marker):
    begin = browser.index(marker)
    return begin, browser[begin:browser.index('});', begin) + 3]
recovery_guard = guard_statement('auto recovery_display_guard = util::fail_guard(')
output_guard = guard_statement('auto output_override_guard = util::fail_guard(')
lease_start = browser.index('std::optional<config::runtime_output_override_lease_t> pending_output_override_lease;')
lease_statement = (lease_start, browser[lease_start:browser.index(';', lease_start) + 1])
guard_order = common + r'''
std::vector<std::string> events;
namespace config {using runtime_output_override_lease_t=int;bool clear_runtime_output_name_override_if_lease(int){events.push_back("clear");return true;}}
namespace nvhttp {void rollback_capture_display_recovery(const auto &){assert(events==std::vector<std::string>{"clear"});events.push_back("rollback");}}
namespace util {
template<class F> struct guard_t {F callback;~guard_t(){callback();}};
template<class F> auto fail_guard(F callback){return guard_t<F>{callback};}
}
void fail_browser_start() {
 auto launch_session=std::make_shared<int>(1);
''' + '\n'.join(body for _,body in sorted([recovery_guard,lease_statement,output_guard])) + r'''
 pending_output_override_lease=7;
}
int main(){fail_browser_start();assert(events==std::vector<std::string>({"clear","rollback"}));}
'''

http = function((root / 'src/nvhttp.cpp').read_text(), '    http_encoder_capabilities_t advertised_encoder_capabilities_for_http()')
assert 'VDISPLAY::ensure_display(' not in http
assert (root / 'src/main.cpp').read_text().count('VDISPLAY::ensure_display(required_adapter_luid, true)') == 1



sudovda = (root / 'src/platform/windows/virtual_display_sudovda.cpp').read_text()
watchdog_begin = sudovda.index('      const bool watchdog_running = [] {')
watchdog_end = sudovda.index('      auto result = create_virtual_display_once(', watchdog_begin)
watchdog_admission = common + r'''
#include <atomic>
struct FakeThread { bool active = false; bool joinable() const { return active; } } g_watchdog_thread;
std::mutex g_watchdog_thread_mutex;
std::atomic_bool g_watchdog_running {false}, g_watchdog_failure_callback_pending {false}, g_watchdog_disabled {false};
constexpr int INVALID_HANDLE_VALUE = -1;
int SUDOVDA_DRIVER_HANDLE = 1, opens = 0;
bool can_open = true;
std::optional<int> create() {
 auto open_driver = [] { ++opens; g_watchdog_thread.active = can_open; g_watchdog_running.store(can_open); return can_open; };
''' + sudovda[watchdog_begin:watchdog_end] + r'''
 return 1;
}
bool configure_disabled_watchdog(std::stop_token stop_token) {
 struct { int Timeout=0; } watchdogOut;
 const int ping_handle=7;
 auto CloseHandle=[](int handle){assert(handle==7);};
''' + function(sudovda, '    if (!watchdogOut.Timeout) {') + r'''
 return false;
}
int main() {
 assert(create() && opens == 1 && g_watchdog_thread.active);
 assert(create() && opens == 1);
 g_watchdog_running.store(false);
 g_watchdog_failure_callback_pending.store(true);
 assert(!create() && opens == 1); // A queued old failure must settle before reopening.
 g_watchdog_failure_callback_pending.store(false);
 assert(create() && opens == 2 && g_watchdog_running.load()); // Joinable but exited worker is replaced.
 g_watchdog_thread.active = false;
 can_open = false;
 assert(!create() && opens == 3);
 std::stop_source disabled;
 assert(configure_disabled_watchdog(disabled.get_token()));
 assert(create() && opens == 3); // Disabled watchdog is valid; never reopen a peer's handle.
 disabled.request_stop();
 g_watchdog_disabled.store(false);
 assert(!configure_disabled_watchdog(disabled.get_token()) && !g_watchdog_disabled.load());
}
'''



sudovda_ping = function(sudovda, '  static bool start_ping_thread_impl(std::function<void()> failCb, std::stop_token stop_token) {')
sudovda_worker = sudovda_ping[sudovda_ping.index('    // The startup token bounds setup.'):]
# Observe the actual worker-exit guard while publication remains blocked.
worker_exit_guard = 'auto mark_stopped = util::fail_guard([] { g_watchdog_running.store(false, std::memory_order_release); });'
assert sudovda_worker.count(worker_exit_guard) == 1, 'Missing or ambiguous watchdog exit guard'
sudovda_worker = sudovda_worker.replace(
    worker_exit_guard,
    'auto mark_stopped = util::fail_guard([] { g_watchdog_running.store(false, std::memory_order_release); worker_exited.set_value(); });')
watchdog_worker = common + r'''
#include <atomic>
#include <cstdint>
#include <future>
namespace util {
template<class F> struct Guard {
 F fn; bool active=true;
 ~Guard(){if(active)fn();}
 void disable(){active=false;}
};
template<class F> auto fail_guard(F fn){return Guard<F>{std::move(fn)};}
}
std::thread g_watchdog_thread;
std::mutex g_watchdog_thread_mutex;
std::atomic_bool g_watchdog_running{false},g_watchdog_stop_requested{false},g_watchdog_feed_requested{true};
std::atomic<std::uint64_t> g_watchdog_feed_recovery_epoch{0};
std::atomic_int closed{0},pings{0};
std::promise<void> worker_exited;
constexpr int INVALID_HANDLE_VALUE=-1;
bool within_grace_period(std::chrono::steady_clock::time_point){return true;}
void CloseHandle(int handle){assert(handle==7);++closed;}
bool PingDriver(int handle){assert(handle==7&&g_watchdog_running.load());++pings;g_watchdog_stop_requested.store(true);return true;}
template<class... T> bool dispatch_watchdog_fail_cb(T&&...){return true;}
bool start_feeder(){
 auto failure_cb=std::make_shared<std::function<void()>>([]{});
 const int ping_handle=7;
 [[maybe_unused]] const std::uint64_t watchdog_generation=1;
 const auto sleep_duration=std::chrono::milliseconds(0);
''' + sudovda_worker + r'''
int main(){
 std::unique_lock publication_lock(g_watchdog_thread_mutex);
 auto start=std::async(std::launch::async,[]{return start_feeder();});
 worker_exited.get_future().wait();
 assert(closed.load()==1&&!g_watchdog_running.load());
 publication_lock.unlock();
 assert(!start.get()&&g_watchdog_thread.joinable());
 g_watchdog_thread.join();
 assert(pings==1&&closed==1&&!g_watchdog_running.load());
}
'''


sunshine = (root / 'src/platform/windows/virtual_display_sunshine.cpp').read_text(encoding='utf-8')
reclaim_start = sunshine.index('      // Reclaim changes the lease,')
reclaim_end = sunshine.index('      recovery->phase =', reclaim_start)
lease_identity = common + r'''
struct Capability { int bytes; Capability(int value):bytes(value) {} };
struct DriverLeaseInfo {
 unsigned display_id, lease_id;
 std::optional<std::wstring> display_name;
 std::optional<std::string> device_id;
 std::optional<std::wstring> monitor_device_path;
 std::optional<Capability> owner_capability;
};
struct Tracker {
 std::optional<DriverLeaseInfo> saved;
 auto get(int) { return saved; }
 void put(int, DriverLeaseInfo info) { saved=info; }
} tracker;
Tracker &driver_lease_tracker() { return tracker; }
void reclaim(unsigned id, int capability) {
 int guid=1;
 struct { struct { unsigned display_id,lease_id; } value; } reclaimed {{id,9}};
 struct Recovery { Capability owner_capability; } entry{capability};
 auto *recovery=&entry;
 std::optional<std::wstring> display_name,monitor_device_path;
 std::optional<std::string> device_id;
''' + sunshine[reclaim_start:reclaim_end] + r'''
}
int main() {
 tracker.saved=DriverLeaseInfo{5,7,L"name","device",L"path",1};
 reclaim(5,1);
 assert(tracker.saved->lease_id==9 && tracker.saved->device_id=="device");
 tracker.saved=DriverLeaseInfo{5,7,L"name","device",L"path",1};
 reclaim(5,2);
 assert(tracker.saved->lease_id==9 && !tracker.saved->device_id);
 tracker.saved=DriverLeaseInfo{5,7,L"name","device",L"path",1};
 reclaim(6,1);
 assert(!tracker.saved->device_id);
}
'''


config = (root / 'src/config.cpp').read_text(encoding='utf-8')
override_guard = common + r'''
#include <shared_mutex>
#define _WIN32 1
using runtime_output_override_lease_t = std::uint64_t;
std::shared_mutex g_output_override_mutex;
bool g_runtime_output_is_pinned_physical = true;
std::optional<std::string> g_exclusive_private_capture;
std::optional<std::string> g_runtime_output_name_override = "physical";
std::optional<std::string> g_deferred_virtual_output_name_override;
std::uint64_t g_runtime_output_override_lease = 5, g_next_runtime_output_override_lease = 40;
std::uint64_t g_deferred_virtual_output_override_lease = 0;
namespace boost {bool iequals(const std::string &a,const std::string &b){return a==b;}}
namespace platf {bool locked=false;bool is_lock_screen_active(){return locked;}}
namespace VDISPLAY {bool has_active_physical_display(){return true;}}
bool is_virtual_output_override(const std::optional<std::string> &){return true;}
int deferred_schedules=0;
void schedule_deferred_virtual_output_reapply(){++deferred_schedules;}
''' + function(config, '    std::uint64_t set_runtime_output_name_override_impl(') + r'''
int main() {
 assert(set_runtime_output_name_override_impl("virtual",{},false,false,0,true)==0);
 assert(g_runtime_output_override_lease==5&&g_next_runtime_output_override_lease==40&&
        g_runtime_output_name_override=="physical");
 g_runtime_output_is_pinned_physical=false;
 assert(set_runtime_output_name_override_impl("virtual",{},false,false,0,true)==41);
 assert(g_runtime_output_override_lease==41&&g_next_runtime_output_override_lease==41&&
        g_runtime_output_name_override=="virtual");
 assert(set_runtime_output_name_override_impl("virtual",{},false,false,0,true)==42);
 assert(g_runtime_output_override_lease==42&&g_next_runtime_output_override_lease==42);
 platf::locked=true;
 assert(set_runtime_output_name_override_impl("virtual",{},false,false,0,true)==43);
 assert(!g_runtime_output_name_override&&g_runtime_output_override_lease==0&&
        g_deferred_virtual_output_name_override=="virtual"&&g_deferred_virtual_output_override_lease==43&&deferred_schedules==1);
 assert(set_runtime_output_name_override_impl("physical-2",{},false,true)==44);
 assert(g_runtime_output_is_pinned_physical&&g_runtime_output_name_override=="physical-2"&&
        g_runtime_output_override_lease==44&&!g_deferred_virtual_output_name_override&&g_deferred_virtual_output_override_lease==0);
 assert(set_runtime_output_name_override_impl("virtual",{},false,false,0,true)==0);
 assert(g_runtime_output_override_lease==44&&g_next_runtime_output_override_lease==44&&deferred_schedules==1);
}
'''


timer_source = function((root / 'src/nvhttp.cpp').read_text(), '    class capture_deadline_stop_t {')
# Replace only the clock/wait boundaries; preserve the production timer logic.
timer_source = timer_source.replace('std::condition_variable_any wake;', 'ControlledWake wake;')
timer = common + r'''
#include <condition_variable>
#include <future>
namespace mail {
constexpr int shutdown=0;
struct Event { bool peek() const { return false; } };
struct Manager { template<class T> Event *event(int) { return nullptr; } } *man=nullptr;
}
struct capture_clock {
 using time_point=std::chrono::steady_clock::time_point;
 static inline std::mutex mutex;
 static inline std::condition_variable changed;
 static inline time_point current{};
 static inline std::promise<void> entered, before_expiry;
 static inline bool entered_seen=false, before_seen=false;
 static time_point now(){std::lock_guard lock(mutex);return current;}
 static void advance(std::chrono::milliseconds time){
  {std::lock_guard lock(mutex);current=time_point{time};}
  changed.notify_all();
 }
};
struct ControlledWake {
 template<class Lock,class Predicate>
 bool wait_until(Lock &,std::stop_token stop,capture_clock::time_point deadline,Predicate predicate){
  assert(deadline==capture_clock::time_point{std::chrono::milliseconds(100)});
  const std::stop_callback interrupt{stop,[]{capture_clock::changed.notify_all();}};
  std::unique_lock lock(capture_clock::mutex);
  if(!capture_clock::entered_seen){capture_clock::entered_seen=true;capture_clock::entered.set_value();}
  capture_clock::changed.wait(lock,[&]{
   if(capture_clock::current==capture_clock::time_point{std::chrono::milliseconds(99)}&&!capture_clock::before_seen){
    capture_clock::before_seen=true;capture_clock::before_expiry.set_value();
   }
   return stop.stop_requested()||predicate()||capture_clock::current>=deadline;
  });
  return predicate();
 }
};
''' + timer_source + r''';
int main() {
 const auto deadline=capture_clock::time_point{std::chrono::milliseconds(100)};
 capture_deadline_stop_t stop{deadline};
 const auto token=stop.token();
 assert(!token.stop_requested());
 std::promise<capture_clock::time_point> stopped;
 const std::stop_callback record{token,[&]{stopped.set_value(capture_clock::now());}};
 capture_clock::entered.get_future().wait();
 capture_clock::advance(std::chrono::milliseconds(99));
 capture_clock::before_expiry.get_future().wait();
 assert(!token.stop_requested());
 capture_clock::advance(std::chrono::milliseconds(100));
 assert(stopped.get_future().get()==deadline&&token.stop_requested());
 capture_deadline_stop_t expired{deadline-std::chrono::milliseconds(1)};
 assert(expired.token().stop_requested());
}
'''


persistence_start = sudovda.index('      const auto name_utf8 = result->display_name')
persistence_end = sudovda.index('      if (!open_driver()) {', persistence_start)
persistence_failure = sudovda[persistence_start:persistence_end]
sunshine_persistence_start = sunshine.index('      const auto name_utf8 = result->display_name')
sunshine_persistence_end = sunshine.index('      closeVDisplayDevice();', sunshine_persistence_start)
sunshine_persistence_failure = sunshine[sunshine_persistence_start:sunshine_persistence_end]
reuse_wait_start = sudovda.index('        const auto exact_identity =')
reuse_wait_end = sudovda.index('        if (!render_adapter_request_provenance_matches(', reuse_wait_start)
reuse_identity_wait = sudovda[reuse_wait_start:reuse_wait_end]
create_signature = '  std::optional<VirtualDisplayCreationResult> createVirtualDisplay('
sudo_create = function(sudovda[sudovda.rindex(create_signature):], create_signature)
router_source = (root / 'src/platform/windows/virtual_display.cpp').read_text()
driver_create_router = function(router_source[router_source.rindex(create_signature):], create_signature)
prepare_source = (root / 'src/nvhttp.cpp').read_text()
repair_policy_start = prepare_source.index('          const bool allow_driver_reinstall = ')
startup_reinstall_policy = prepare_source[repair_policy_start:prepare_source.index(';', repair_policy_start) + 1]
peer_open = common + r'''
using GUID=unsigned;
enum class DRIVER_STATUS {OK,UNKNOWN,WATCHDOG_FAILED};
namespace VDISPLAY {enum class DRIVER_SELECTION {SUDOVDA};}
namespace proc {
 int foreign_closes=0;
 DRIVER_STATUS status=DRIVER_STATUS::UNKNOWN;
 void onVDisplayWatchdogFailed(){++foreign_closes;}
 void setVDisplayDriverStatus(DRIVER_STATUS value,VDISPLAY::DRIVER_SELECTION){status=value;}
}
bool reinstall=false,recover=false,feeding=false,can_start=true,missing_device_node=false;
constexpr int INVALID_HANDLE_VALUE=-1;
int SUDOVDA_DRIVER_HANDLE=7;
std::uint64_t g_driver_handle_generation=1;
bool replace_handle=false;
std::stop_source *cancel_watchdog_start=nullptr;
DRIVER_STATUS open_vdisplay_device_with_status(std::stop_token,bool install,bool recovery){
 reinstall=install;recover=recovery;
 if(missing_device_node&&!install) return DRIVER_STATUS::UNKNOWN;
 if(SUDOVDA_DRIVER_HANDLE==INVALID_HANDLE_VALUE||replace_handle) {SUDOVDA_DRIVER_HANDLE=7;++g_driver_handle_generation;}
 return DRIVER_STATUS::OK;
}
bool start_ping_thread_impl(std::function<void()>,std::stop_token){
 if(cancel_watchdog_start) cancel_watchdog_start->request_stop();
 return can_start;
}
int closed=0;
void closeVDisplayDevice(){++closed;SUDOVDA_DRIVER_HANDLE=INVALID_HANDLE_VALUE;}
void setWatchdogFeedingEnabled(bool enabled){feeding=enabled;}
bool open(bool preserve_peer_displays, bool allow_reinstall=true, std::stop_token stop_token={}) {
''' + function(sudovda, '    const auto open_driver = [&]') + r''';
 return open_driver();
}
enum class RestartCooldownBehavior { wait };
int repairs=0,removed=0,untracked=0,teardowns=0;
bool remove_ok=true;
using DWORD=unsigned;
constexpr DWORD ERROR_SUCCESS=0,ERROR_FILE_NOT_FOUND=2,ERROR_INVALID_PARAMETER=87;
unsigned remove_error=5;
unsigned GetLastError(){return remove_error;}
bool ensure_driver_is_ready_impl(RestartCooldownBehavior,std::stop_token,bool){++repairs;return false;}
bool RemoveVirtualDisplay(int handle,unsigned guid){assert(handle==7&&guid==42);++removed;return remove_ok;}
void track_virtual_display_removed(unsigned guid){assert(guid==42);++untracked;}
void note_virtual_display_teardown(){++teardowns;}
struct cleanup_uuid_t {
 unsigned value;
 operator unsigned() const{return value;}
 std::string string() const{assert(value==42);return "target";}
};
cleanup_uuid_t guid_to_uuid(GUID guid){return {guid};}
int profile_stops=0;
struct ProfileWorkers {void request_stop(const std::string &key){assert(key=="target");++profile_stops;}};
ProfileWorkers &deferred_hdr_profile_workers(){static ProfileWorkers workers;return workers;}
int cleanup_delegates=0;
bool remove_virtual_display_impl(const GUID &guid,bool cancel_monitor,std::stop_token) {
 assert(guid==42&&!cancel_monitor);++cleanup_delegates;++closed;++repairs;return false;
}
''' + function(sudovda, '    bool remove_creation_target(') + r'''
namespace platf { std::string to_utf8(const std::wstring &){return "target";} }
std::optional<int> persistence(bool preserve_peer_displays,bool reused_existing=false) {
 struct Result {std::optional<std::wstring> display_name; bool reused_existing;};
 auto result=std::make_unique<Result>(Result{{},reused_existing});
 const unsigned guid=42,requested_uuid=42;
 (void)guid;(void)requested_uuid;(void)preserve_peer_displays;
 constexpr int kMaxInitializationAttempts=3;
 const bool allow_reinstall=true;
 std::stop_token stop_token;
 for(int attempt=1;attempt<=kMaxInitializationAttempts;++attempt) {
''' + persistence_failure + r'''
  return 1;
 }
 return std::nullopt;
}
std::stop_source *cancel_identity_wait=nullptr;
std::optional<int> wait_for_exact_active_device_id(const std::string &,unsigned,unsigned,std::stop_token) {
 if(cancel_identity_wait) cancel_identity_wait->request_stop();
 return std::nullopt;
}
std::optional<int> reuse_identity(bool preserve_peer_displays,std::stop_token stop_token) {
 struct Identity {std::string device_id;};
 const auto owned_identity=std::make_optional(Identity{"target"});
 const unsigned width=1920,height=1080,guid=42;
''' + reuse_identity_wait + r'''
 return exact_identity;
}
int sunshine_removals=0;
bool sunshine_remove_ok=true;
bool remove_virtual_display_impl(const GUID &guid,bool cancel_monitor,std::stop_token,bool preserve) {
 assert(guid==42&&!cancel_monitor&&preserve);++sunshine_removals;return sunshine_remove_ok;
}
std::optional<int> sunshine_persistence(bool preserve_peer_displays,bool reused_existing=false) {
 struct Result {std::optional<std::wstring> display_name;bool reused_existing;};
 const auto result=std::make_unique<Result>(Result{{},reused_existing});
 const unsigned guid=42;
 const std::stop_token stop_token;
 constexpr int kMaxInitializationAttempts=3;
 for(int attempt=1;attempt<=kMaxInitializationAttempts;++attempt) {
''' + sunshine_persistence_failure + r'''
  return 1; // Reaching this boundary would close the shared transport and recover the driver.
 }
 return std::nullopt;
}
using VirtualDisplayCreationResult=int;
namespace display_helper::borrow {
 struct process_t { bool load(std::memory_order = std::memory_order_seq_cst) const{return false;} };
 process_t helper_process(){return {};}
 struct native_mutation_scope_t {
  template<class Cancel> static bool enter(bool,Cancel cancelled){return !cancelled();}
 };
}
bool release_retained_ensure_display_for_stream(const char *,std::stop_token stop){return !stop.stop_requested();}
int create_attempts=0;
std::optional<int> create_virtual_display_with_stop(
 const char *,const char *,const char *,uint32_t,uint32_t,uint32_t,const GUID &,uint32_t,
 bool,int,std::optional<bool>,bool,bool,bool preserve,bool install,std::stop_token stop) {
 ++create_attempts;
 return open(preserve,install,stop)?std::optional<int>{1}:std::nullopt;
}
''' + sudo_create.replace('createVirtualDisplay(', 'create_sudo_display(', 1) + r'''
namespace VDISPLAY_SUDOVDA {constexpr auto createVirtualDisplay=&create_sudo_display;}
namespace VDISPLAY_SUNSHINE {template<class... Args> std::optional<int> createVirtualDisplay(Args...){return 2;}}
bool sunshine_selected=false;
bool use_sunshine_driver(){return sunshine_selected;}
''' + driver_create_router + r'''
int main() {
 std::stop_source cancelled_create;
 cancelled_create.request_stop();
 remove_ok=false;
 assert(!remove_creation_target(42,true,cancelled_create.get_token()));
 assert(removed==1&&closed==0&&repairs==0&&cleanup_delegates==0&&untracked==0&&profile_stops==1);
 remove_ok=true;
 assert(remove_creation_target(42,true,cancelled_create.get_token()));
 assert(removed==2&&untracked==1&&teardowns==1&&closed==0&&repairs==0&&cleanup_delegates==0&&profile_stops==2);
 remove_ok=false;
 for (unsigned error : {ERROR_FILE_NOT_FOUND,ERROR_INVALID_PARAMETER,5u}) {
  remove_error=error;
  const auto before_untracked=untracked,before_teardowns=teardowns;
  assert(!remove_creation_target(42,true,cancelled_create.get_token()));
  const int absent=error==ERROR_FILE_NOT_FOUND||error==ERROR_INVALID_PARAMETER;
  assert(untracked==before_untracked+absent&&teardowns==before_teardowns+absent);
  assert(closed==0&&repairs==0&&cleanup_delegates==0);
 }
 assert(!remove_creation_target(42,false,cancelled_create.get_token())&&cleanup_delegates==1);
 removed=untracked=teardowns=closed=repairs=cleanup_delegates=profile_stops=0;
 remove_ok=true;remove_error=5;
 missing_device_node=true;
 std::stop_source startup;
 auto attempt=[&](bool fast,bool verified,bool preserve=false) {
  struct fallback_t {bool fast_fallback,physical_capture_ready;} fallback{fast,verified};
  const auto *physical_fallback=&fallback;
''' + startup_reinstall_policy + r'''
  return createVirtualDisplay("client","client",nullptr,1920,1080,60,GUID{42},0,false,1,
                             std::nullopt,false,true,preserve,false,startup.get_token(),allow_driver_reinstall);
 };
 assert(!attempt(true,true)&&!reinstall); // Verified fast fallback avoids missing-device reinstall.
 assert(attempt(false,true)&&reinstall&&recover); // Normal recovery keeps repair despite a token.
 assert(attempt(true,false)&&reinstall); // Unverified physical capture cannot shorten virtual recovery.
 assert(!attempt(false,true,true)&&!reinstall&&!recover); // Peers prohibit shared-adapter repair.
 const auto before_cancel=create_attempts;
 startup.request_stop();
 assert(!attempt(false,true)&&create_attempts==before_cancel);
 missing_device_node=false;
 assert(open(true)&&!reinstall&&!recover&&feeding);
 assert(open(false)&&reinstall&&recover&&feeding);
 can_start=false;
 assert(!open(true));
 assert(closed==0&&SUDOVDA_DRIVER_HANDLE==7&&proc::foreign_closes==0&&proc::status==DRIVER_STATUS::WATCHDOG_FAILED);
 std::stop_source cancelled_watchdog;
 cancel_watchdog_start=&cancelled_watchdog;
 assert(!open(true,true,cancelled_watchdog.get_token())&&cancelled_watchdog.stop_requested());
 assert(closed==0&&SUDOVDA_DRIVER_HANDLE==7&&proc::status==DRIVER_STATUS::UNKNOWN);
 cancel_watchdog_start=nullptr;
 replace_handle=true;
 assert(!open(true)&&closed==1&&SUDOVDA_DRIVER_HANDLE==INVALID_HANDLE_VALUE);
 replace_handle=false;
 assert(!open(true)&&closed==2&&SUDOVDA_DRIVER_HANDLE==INVALID_HANDLE_VALUE);
 SUDOVDA_DRIVER_HANDLE=7;
 assert(!open(false)&&closed==3&&SUDOVDA_DRIVER_HANDLE==INVALID_HANDLE_VALUE);
 SUDOVDA_DRIVER_HANDLE=7;
 closed=0;can_start=true;
 std::stop_source reuse_stop;
 cancel_identity_wait=&reuse_stop;
 assert(!reuse_identity(true,reuse_stop.get_token())&&reuse_stop.stop_requested());
 assert(removed==0&&profile_stops==0);
 cancel_identity_wait=nullptr;
 assert(!reuse_identity(true,{})&&removed==1&&profile_stops==1);
 removed=untracked=teardowns=profile_stops=0;
 assert(!persistence(true));
 assert(closed==0&&repairs==0&&removed==1&&untracked==1&&teardowns==1&&profile_stops==1);
 assert(!persistence(true,true));
 assert(closed==0&&repairs==0&&removed==1&&profile_stops==1);
 remove_ok=false;
 assert(!persistence(true));
 assert(closed==0&&repairs==0&&removed==2&&untracked==1&&profile_stops==2);
 assert(!persistence(false));
 assert(closed==1&&repairs==1&&removed==2);
 assert(!sunshine_persistence(true)&&sunshine_removals==1);
 assert(!sunshine_persistence(true,true)&&sunshine_removals==1);
 sunshine_remove_ok=false;
 assert(!sunshine_persistence(true)&&sunshine_removals==2);
 assert(sunshine_persistence(false)==1&&sunshine_removals==2);
}
'''

# Exercise the actual file parser and the narrow preference loading boundary.
config_source = (root / 'src/config.cpp').read_text()
host_fallback_default = next(line.split(',', 1)[0].strip() for line in config_source.splitlines()
                             if '// virtual_display_fast_fallback' in line)
assert host_fallback_default in ('true', 'false')
config_start = config_source.index('    if (auto value = vars.find("virtual_display_fast_fallback")')
config_end = config_source.index('    bool_f(vars, "virtual_display_keep_while_paused"', config_start)
fallback_preference = common + r'''
#include <unordered_map>
#define KITTY_WHILE_LOOP(x,y,z) {x; while(y) z}
using namespace std::literals;
''' + '\n'.join(function(config_source, signature) for signature in (
    '  bool endline(', '  bool space_tab(', '  bool whitespace(',
    '  std::string to_string(const char *',)) + r'''
''' + config_source[config_source.index('  template<class It>\n  It skip_list('):config_source.index('  std::unordered_map<std::string, std::string> parse_config(')] + '\n' + function(config_source, '  void string_f(') + '\n' + function(config_source, '  bool to_bool(') + '\n' + function(config_source, '  void bool_f(') + r'''
bool preference(std::string_view text, std::optional<bool> initial = std::nullopt) {
 auto parsed = parse_option(text.begin(), text.end()).second;
 std::unordered_map<std::string,std::string> vars;
 if(parsed) vars.emplace(*parsed);
 struct { bool virtual_display_fast_fallback = ''' + host_fallback_default + r'''; } video;
 if(initial) video.virtual_display_fast_fallback = *initial;
''' + config_source[config_start:config_end] + r'''
 return video.virtual_display_fast_fallback;
}
int main() {
 assert(preference("virtual_display_fast_fallback = true # use fast startup\n", false));
 assert(!preference("virtual_display_fast_fallback = false # use recovery\n"));
 assert(preference("virtual_display_fast_fallback = true\t  \r\n", false));
 assert(!preference("virtual_display_fast_fallback = false\n"));
 for (const auto &value : {"ON ", "TrUe", "ENABLED"}) {
  assert(preference(std::string("virtual_display_fast_fallback = ") + value + "\n", false));
 }
 for (const auto &value : {"OFF ", "FaLsE", "DISABLED"}) {
  assert(!preference(std::string("virtual_display_fast_fallback = ") + value + "\n", true));
 }
 assert(preference("# preference absent\n"));
}
'''

with tempfile.TemporaryDirectory(prefix='capture-launch-recovery-') as directory:
    directory = Path(directory)
    for name, program in [('peer driver policy', peer_open), ('deadline timer', timer), ('override guard', override_guard), ('lease identity', lease_identity), ('watchdog admission', watchdog_admission), ('watchdog worker', watchdog_worker), ('fallback preference', fallback_preference), ('classification', classification), ('WGC readiness', wgc_readiness), ('DXGI readiness', dxgi_readiness), ('frame-push readiness', frame_push_readiness), ('manual switch', manual_switch), ('duplication', duplication), ('recovery', recovery), ('abort cleanup', abort_cleanup), ('preservation', preservation), ('startup', startup), ('call-sites', call_sites), ('native-classification', classification_init), ('default-adapter', adapter_filters), ('browser-rollback-order', guard_order)]:
        source = directory / f'{name}.cpp'
        binary = directory / name
        source.write_text(program)
        subprocess.run([args.compiler, '-std=c++23', '-pthread', '-Wall', '-Wextra', '-Werror', '-I', str(root), str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True, timeout=10)
        print(f'{name}: production behavior passed')
