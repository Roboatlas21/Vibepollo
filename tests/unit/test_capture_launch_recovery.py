#!/usr/bin/env python3
"""Execute production capture classification and launch recovery at inert OS seams."""
import argparse
from pathlib import Path
import subprocess
import tempfile

parser = argparse.ArgumentParser()
parser.add_argument('--compiler', default='g++')
args = parser.parse_args()
root = Path(__file__).resolve().parents[2]
http_source = (root / 'src/nvhttp.cpp').read_text()


def function(source, signature):
    start = source.index(signature)
    body_search = start
    if signature.endswith('('):
        depth, body_search = 1, start + len(signature)
        while depth:
            depth += (source[body_search] == '(') - (source[body_search] == ')')
            body_search += 1
    brace = source.index('{', body_search)
    depth, end = 1, brace + 1
    while depth:
        depth += (source[end] == '{') - (source[end] == '}')
        end += 1
    return source[start:end]


common = r'''
#include <algorithm>
#include <atomic>
#include <cassert>
#include <chrono>
#include <condition_variable>
#include <cstdint>
#include <functional>
#include <future>
#include <memory>
#include <mutex>
#include <optional>
#include <sstream>
#include <stop_token>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>
#define BOOST_LOG(level) std::ostringstream()
namespace video {
enum class capture_probe_result_e { ready, display_unavailable, capture_failed, source_not_ready, encoder_unavailable };
enum class capture_source_e { active_output, exact_output };
struct config_t { int width{}, height{}, framerate{}, framerateX100{}, dynamicRange{};
 capture_source_e capture_source = capture_source_e::active_output; std::optional<std::string> capture_output; };
using encoder_probe_adapter_hint_lease_t = unsigned;
}
'''
classification = common + r'''
#include "src/platform/windows/capture_initialization.h"
#include "src/amf/amf_lifecycle.h"
namespace config {
struct video_t { int generation = 1; } video;
struct { int min_log_level = 0; } sunshine;
}
namespace util {
template<class F> struct guard_t {
 F callback;
 bool active = true;
 ~guard_t() { if (active) callback(); }
 void disable() { active = false; }
};
template<class F> auto fail_guard(F callback) { return guard_t<F>{callback}; }
}
namespace display_device {
enum class DisplayRecoveryBehavior { Skip };
struct DisplayRecoveryBehaviorGuard { explicit DisplayRecoveryBehaviorGuard(DisplayRecoveryBehavior) {} };
auto map_output_name(const std::string &output) { return output; }
}
namespace platf {
using mem_type_e = int;
using adapter_id_t = int;
struct display_t {
 static inline std::atomic_int live = 0;
 display_t() { ++live; }
 virtual ~display_t() { --live; }
 std::optional<adapter_id_t> capture_adapter_id() { return 42; }
};
bool backend_ready = false;
namespace dxgi {
struct display_base_t : display_t {
 bool probe_capture_ready(std::stop_token) { return backend_ready; }
};
}
bool capture_opens = false, missing = true;
std::stop_source *stop_on_open = nullptr;
std::promise<void> open_entered, release_open, open_finished;
auto can_finish_open = release_open.get_future();
int attempts = 0;
std::string attempted_output;
auto display(int, const std::string &output, const video::config_t &) {
  ++attempts;
  attempted_output = output;
  dxgi::capture_initialization_display_unavailable = missing || output == "missing";
  auto display = capture_opens && output != "missing" ? std::make_shared<dxgi::display_base_t>() : std::shared_ptr<display_t>{};
  if (output == "blocked") {
    open_entered.set_value();
    can_finish_open.wait();
    assert(dxgi::capture_probe_settings && dxgi::capture_probe_settings->video.generation == 1);
    open_finished.set_value();
  }
  if (stop_on_open) stop_on_open->request_stop();
  return display;
}
}
namespace video {
struct probe_mutex_t {
 std::mutex mutex;
 std::promise<void> *first_contended_attempt = nullptr;
 void lock() { mutex.lock(); }
 void unlock() { mutex.unlock(); }
 bool try_lock() {
  const bool acquired = mutex.try_lock();
  if (!acquired && first_contended_attempt) std::exchange(first_contended_attempt, nullptr)->set_value();
  return acquired;
 }
} encoder_probe_mutex;
struct formats_t { int dev_type = 1; } formats;
struct encoder_t { formats_t *platform_formats = &formats; } encoder;
encoder_t *chosen_encoder = &encoder;
int enumerations = 0;
bool refresh_displays(int, std::vector<std::string> &outputs, int &selected,
                      const std::optional<std::string> &required_output, std::size_t, const config_t *, bool exact) {
  if (exact) {
    if (required_output) { outputs = {*required_output}; selected = 0; }
    return true;
  }
  ++enumerations;
  // Normal capture's refresh supplies an automatic open when no names exist.
  outputs = {""}; selected = 0;
  return true;
}
capture_probe_result_e probe_capture(const config_t &, std::optional<std::stop_token> = std::nullopt, bool = true,
                                     std::optional<platf::adapter_id_t> * = nullptr);
'''
video_source = (root / 'src/video.cpp').read_text()
wgc_source = (root / 'src/platform/windows/display_wgc.cpp').read_text()
idle_wgc = common + r'''
enum class capture_e { ok, timeout };
struct frame_t {
 std::uint64_t id = 0;
 bool read(std::uint64_t &frame_id, std::uint64_t &frame_qpc) {
  frame_id = id;
  frame_qpc = 1;
  return true;
 }
};
struct ipc_session_t {
 std::shared_ptr<frame_t> record = std::make_shared<frame_t>();
 bool stopped = false;
 bool reinit = false, swap_to_dxgi = false;
 int waits = 0;
 capture_e result = capture_e::timeout;
 void request_stop() { stopped = true; }
 void initialize_if_needed() {}
 bool is_initialized() const { return !stopped; }
 bool should_reinit() const { return reinit; }
 bool should_swap_to_dxgi() const { return swap_to_dxgi; }
 auto frame_record() const { return record; }
 capture_e wait_for_frame(std::chrono::milliseconds) { ++waits; return result; }
};
''' + function(wgc_source, '  static bool probe_wgc_capture(') + r'''
int main() {
 ipc_session_t idle;
 idle.record->id = 7;
 assert(probe_wgc_capture(&idle, {}) && idle.waits == 0);
 idle.reinit = true;
 assert(!probe_wgc_capture(&idle, {}) && idle.waits == 0);
 idle.reinit = false;
 idle.swap_to_dxgi = true;
 assert(!probe_wgc_capture(&idle, {}) && idle.waits == 0);
 idle.swap_to_dxgi = false;
 ipc_session_t blank;
 assert(!probe_wgc_capture(&blank, {}) && blank.waits == 1);
 blank.result = capture_e::ok;
 assert(probe_wgc_capture(&blank, {}) && blank.waits == 2);
 std::stop_source stopped;
 stopped.request_stop();
 assert(!probe_wgc_capture(&idle, stopped.get_token()) && idle.waits == 0);
}
'''
capture_probe_types_start = video_source.index('  struct capture_probe_outcome_t {')
capture_probe_open_start = video_source.index('  static capture_probe_outcome_t probe_display(')
classification += video_source[capture_probe_types_start:capture_probe_open_start]
classification += function(video_source, '  static capture_probe_outcome_t probe_display(')
classification += function(video_source, '  capture_probe_result_e probe_capture(') + r'''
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
  assert(video::probe_capture(exact) == ready);
  assert(video::probe_capture(exact, std::stop_token {}) == source_not_ready);
  assert(video::probe_capture(exact, std::stop_token {}, false) == ready);
  platf::backend_ready = true;
  assert(video::probe_capture(exact, std::stop_token {}) == ready);
  std::stop_source timeout;
  timeout.request_stop();
  assert(video::probe_capture(exact, timeout.get_token()) == source_not_ready);
  std::stop_source stopping;
  platf::stop_on_open = &stopping;
  assert(video::probe_capture(exact, stopping.get_token()) == source_not_ready);
  platf::stop_on_open = nullptr;
  const auto worker_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(1);
  auto worker_status = source_not_ready;
  while (worker_status == source_not_ready && std::chrono::steady_clock::now() < worker_deadline) {
    worker_status = video::probe_capture(exact);
    std::this_thread::yield();
  }
  assert(worker_status == ready);
  std::stop_source stopping_failed_open;
  platf::capture_opens = false;
  platf::stop_on_open = &stopping_failed_open;
  assert(video::probe_capture(exact, stopping_failed_open.get_token()) == source_not_ready);
  assert(stopping_failed_open.stop_requested());
  platf::capture_opens = true;
  platf::stop_on_open = nullptr;
  const auto failed_open_cleanup_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(1);
  worker_status = source_not_ready;
  while (worker_status == source_not_ready && std::chrono::steady_clock::now() < failed_open_cleanup_deadline) {
    worker_status = video::probe_capture(exact);
    std::this_thread::yield();
  }
  assert(worker_status == ready);
  std::promise<void> lock_held;
  auto acquired = lock_held.get_future();
  std::promise<void> release_lock;
  auto released = release_lock.get_future();
  std::jthread competing_probe([&] {
    std::lock_guard lock(video::encoder_probe_mutex);
    lock_held.set_value();
    released.wait();
  });
  acquired.wait();
  std::promise<void> first_contended_attempt;
  auto contended = first_contended_attempt.get_future();
  video::encoder_probe_mutex.first_contended_attempt = &first_contended_attempt;
  std::stop_source contested;
  auto capture = std::async(std::launch::async, [&] { return video::probe_capture(exact, contested.get_token(), false); });
  const auto while_contended = contended.wait_for(std::chrono::seconds(1));
  contested.request_stop();
  const auto promptly = capture.wait_for(std::chrono::seconds(1));
  release_lock.set_value();
  competing_probe.join();
  assert(while_contended == std::future_status::ready);
  assert(promptly == std::future_status::ready && capture.get() == source_not_ready);
  exact.capture_output = "blocked";
  auto entered = platf::open_entered.get_future();
  auto finished = platf::open_finished.get_future();
  std::stop_source stop_blocked_open;
  auto blocked = std::async(std::launch::async, [&] { return video::probe_capture(exact, stop_blocked_open.get_token()); });
  assert(entered.wait_for(std::chrono::seconds(1)) == std::future_status::ready);
  assert(video::encoder_probe_mutex.try_lock());
  video::encoder_probe_mutex.unlock();
  stop_blocked_open.request_stop();
  assert(blocked.wait_for(std::chrono::seconds(1)) == std::future_status::ready && blocked.get() == source_not_ready);
  config::video.generation = 2;
  platf::release_open.set_value();
  assert(finished.wait_for(std::chrono::seconds(1)) == std::future_status::ready);
  exact.capture_output = "virtual";
  std::optional<int> adapter;
  const auto cleanup_deadline = std::chrono::steady_clock::now() + std::chrono::seconds(1);
  while (video::probe_capture(exact, std::nullopt, false, &adapter) == source_not_ready &&
         std::chrono::steady_clock::now() < cleanup_deadline) {
    std::this_thread::yield();
  }
  assert(adapter == 42);
  const auto enumerations = video::enumerations;
  platf::capture_opens = false;
  assert(video::probe_capture(exact) == capture_failed); // Locked target absent from DDX enumeration is opened directly.
  assert(video::enumerations == enumerations && platf::attempted_output == "virtual");
  video::chosen_encoder = nullptr;
  assert(video::probe_capture({}) == encoder_unavailable);
}
'''

config_source = (root / 'src/config.cpp').read_text()
pin_start = video_source.index('    if (!require_exact_output && !required_output) {', video_source.index('  bool refresh_displays('))
pin_end = video_source.index('#endif', pin_start)
shared_physical_capture = common + r'''
#include <shared_mutex>
#ifndef _WIN32
#define _WIN32
#endif
namespace platf {
bool is_lock_screen_active() { return false; }
}
namespace VDISPLAY {
bool has_active_physical_display() { return true; }
}
namespace boost {
bool iequals(const std::string &left, const std::string &right) { return left == right; }
}
namespace config {
std::shared_mutex g_output_override_mutex;
std::optional<std::string> g_runtime_output_name_override, g_exclusive_private_capture, g_deferred_virtual_output_name_override;
std::uint64_t g_next_runtime_output_override_lease {}, g_runtime_output_override_lease {}, g_deferred_virtual_output_override_lease {};
bool g_runtime_output_is_pinned_physical = false;
bool is_virtual_output_override(const std::optional<std::string> &) { return false; }
void schedule_deferred_virtual_output_reapply() {}
''' + '\n'.join(function(config_source, signature) for signature in [
    'std::uint64_t set_runtime_output_name_override_impl(',
    'void set_runtime_output_name_override(',
    'void set_runtime_physical_capture_output(',
    'std::optional<std::string> runtime_physical_capture_output()',
]) + r'''
}
namespace display_device {
std::optional<std::string> active_name = "DISPLAY2";
auto active_display_name_for_device_id(const std::string &id) {
 assert(id == "physical-id");
 return active_name;
}
}
namespace platf {
std::vector<std::string> display_names(int) { return {"late virtual display", "DISPLAY2", "DISPLAY3"}; }
}
namespace policy {
std::optional<int> resolve_display_output(const std::string &name, const std::vector<std::string> &outputs) {
 const auto found = std::find(outputs.begin(), outputs.end(), name);
 if (found == outputs.end()) return std::nullopt;
 return static_cast<int>(found - outputs.begin());
}
}
bool select([[maybe_unused]] int dev_type, std::vector<std::string> &display_names, int &current_display_index,
            bool require_exact_output = false, std::optional<std::string> required_output = std::nullopt,
            std::size_t consecutive_failures = 0) {
''' + video_source[pin_start:pin_end] + r'''
 return false; // The existing Remote Monitor or ordinary selection path owns the request.
}
int main() {
 std::vector<std::string> names;
 int selected = -1;
 config::set_runtime_physical_capture_output("physical-id");
 config::set_runtime_output_name_override("physical-id");
 assert(select(0, names, selected) && names == std::vector<std::string>{"DISPLAY2"} && selected == 0);
 display_device::active_name = "DISPLAY3"; // The same physical device acquired a new Windows name.
 assert(select(0, names, selected) && names == std::vector<std::string>{"DISPLAY3"} && selected == 0);
 assert(!select(0, names, selected, true, "remote-monitor"));
 display_device::active_name.reset();
 assert(select(0, names, selected) && names.empty() && selected == -1);
 assert(!select(0, names, selected, false, std::nullopt, 7));
 config::set_runtime_output_name_override("other-output");
 assert(!config::runtime_physical_capture_output());
 assert(!select(0, names, selected));
 config::set_runtime_physical_capture_output("physical-id");
 config::set_runtime_output_name_override(std::nullopt);
 assert(!config::runtime_physical_capture_output());
}
'''

integration_source = (root / 'src/platform/windows/display_helper_integration.cpp').read_text()
pending_virtual_apply = common + r'''
std::mutex execution, state;
std::mutex &pending_apply_execution_mutex() { return execution; }
std::mutex &pending_apply_mutex() { return state; }
bool lock_pending_apply_execution(std::unique_lock<std::mutex> &lock, const std::function<bool()> &cancelled,
                                  std::chrono::steady_clock::time_point deadline) {
 return !cancelled() && std::chrono::steady_clock::now() < deadline && lock.try_lock();
}
struct Pending {
 bool has_session;
 std::uint32_t session_id;
 struct { bool virtual_display; } session_snapshot;
 struct { struct { std::optional<bool> virtual_display_override; } session_overrides; } request {};
};
std::optional<Pending> pending;
auto &pending_apply_state() { return pending; }
''' + function(integration_source, '  bool clear_pending_virtual_apply(') + r'''
int main() {
 const auto cancelled = [] { return false; };
 const auto deadline = std::chrono::steady_clock::time_point::max();
 pending = Pending{true, 7, {true}};
 assert(!clear_pending_virtual_apply(cancelled, std::chrono::steady_clock::time_point {}));
 assert(pending);
 assert(clear_pending_virtual_apply(cancelled, deadline));
 assert(!pending);
 pending = Pending{true, 7, {false}};
 assert(clear_pending_virtual_apply(cancelled, deadline));
 assert(pending);
 pending->request.session_overrides.virtual_display_override = true;
 assert(clear_pending_virtual_apply(cancelled, deadline));
 assert(!pending);
}
'''

interruptible_encoder = common + r'''
#include <shared_mutex>
#include "src/amf/amf_lifecycle.h"
using namespace std::chrono_literals;
namespace config {
struct video_t { int nv = 0; } video;
}
namespace util {
template<class F> struct guard {
 F action;
 bool active = true;
 ~guard() { if (active) action(); }
 void disable() { active = false; }
};
template<class F> auto fail_guard(F action) { return guard<F>{action}; }
template<class T> using optional_t = std::optional<T>;
template<class T> const T false_v {};
}
namespace platf {
enum class mem_type_e { system, dxgi };
using adapter_id_t = int;
struct display_t { int width = 1920, height = 1080; virtual ~display_t() = default; };
struct encode_device_t { virtual ~encode_device_t() = default; };
struct nvenc_encode_device_t : encode_device_t { int initialization_settings = -1; };
}
using initialization_cancel_t = std::function<bool()>;
using video::config_t;
std::promise<void> d3d_entered, unblock_d3d, d3d_released;
auto d3d_unblocked = unblock_d3d.get_future();
struct synthetic_display_t : platf::display_t {
 std::optional<platf::adapter_id_t> adapter;
 bool was_blocked = false;
 ~synthetic_display_t() override { if (was_blocked) d3d_released.set_value(); }
};
std::shared_ptr<platf::display_t> make_synthetic_probe_display(
 platf::mem_type_e type, const config_t &, const std::optional<platf::adapter_id_t> &adapter) {
 auto display = std::make_shared<synthetic_display_t>();
 display->adapter = adapter;
 if (type == platf::mem_type_e::dxgi && adapter == 7) {
  d3d_entered.set_value();
  d3d_unblocked.wait();
  display->was_blocked = true;
 }
 return display;
}
''' + function(video_source, '  static std::shared_ptr<platf::display_t> open_synthetic_probe_display(') + r'''
struct encoder_t {
 using codec_flags_t = int;
 mutable std::atomic_flag probe_initialization_active {};
 bool stalls = true;
};
struct avcodec_settings_t {};
avcodec_settings_t snapshot_avcodec_settings(const encoder_t &, const config_t &) { return {}; }
thread_local const int *capture_probe_hevc_mode = nullptr;
int hevc_mode_for_capture() { return capture_probe_hevc_mode ? *capture_probe_hevc_mode : 7; }
std::promise<void> entered, release_vendor, destroyed;
auto released = release_vendor.get_future();
thread_local bool teardown_locked = false;
struct teardown_mutex_t {
 std::mutex mutex;
 void lock() { mutex.lock(); teardown_locked = true; }
 void unlock() { teardown_locked = false; mutex.unlock(); }
} encode_session_teardown_mutex;
struct encode_session_t {
 bool tracked = true;
 ~encode_session_t() {
  if (tracked) {
   assert(teardown_locked);
   destroyed.set_value();
  }
 }
};
std::unique_ptr<platf::encode_device_t> make_encode_device(platf::display_t &, const encoder_t &, const video::config_t &) {
 assert(capture_probe_hevc_mode && *capture_probe_hevc_mode == 7);
 return std::make_unique<platf::encode_device_t>();
}
auto make_encode_session(platf::display_t *, const encoder_t &encoder, const video::config_t &, int, int,
 std::unique_ptr<platf::encode_device_t>, std::chrono::steady_clock::time_point, initialization_cancel_t,
 void *, void *, void *, int, const avcodec_settings_t *) {
 if (!encoder.stalls) {
  auto session = std::make_unique<encode_session_t>();
  session->tracked = false;
  return session;
 }
 entered.set_value();
 released.wait();
 return std::make_unique<encode_session_t>();
}
''' + function(video_source, '  static std::unique_ptr<encode_session_t> make_interruptible_probe_session(') + '\n' + \
    'template<class Work, class Teardown>\n' + function(video_source, '  static util::optional_t<int> validate_probe_frames_until(') + r'''
int main() {
 using namespace std::chrono_literals;
 encoder_t frame_encoder;
 std::promise<void> submission_started, finish_submission, frame_session_destroyed;
 auto submitting = submission_started.get_future();
 auto encoder_can_return = finish_submission.get_future();
 auto frame_cleaned = frame_session_destroyed.get_future();
 std::stop_source stop_submission;
 auto validation = std::async(std::launch::async, [&] {
  auto session = std::make_unique<encode_session_t>();
  session->tracked = false;
  return validate_probe_frames_until(
    std::move(session), frame_encoder, std::chrono::steady_clock::now() + 5s,
    [&] { return stop_submission.stop_requested(); },
    [&](encode_session_t &, const initialization_cancel_t &) -> util::optional_t<int> {
      submission_started.set_value();
      encoder_can_return.wait();
      return 0;
    },
    [&](std::unique_ptr<encode_session_t> &owned) {
      owned.reset();
      frame_session_destroyed.set_value();
    }
  );
 });
 assert(submitting.wait_for(1s) == std::future_status::ready);
 stop_submission.request_stop();
 assert(validation.wait_for(1s) == std::future_status::ready && !validation.get());
 assert(frame_encoder.probe_initialization_active.test(std::memory_order_acquire));
 assert(frame_cleaned.wait_for(0s) == std::future_status::timeout);
 finish_submission.set_value();
 assert(frame_cleaned.wait_for(1s) == std::future_status::ready);
 const auto frame_deadline = std::chrono::steady_clock::now() + 1s;
 while (frame_encoder.probe_initialization_active.test(std::memory_order_acquire) &&
        std::chrono::steady_clock::now() < frame_deadline) {
  std::this_thread::yield();
 }
 assert(!frame_encoder.probe_initialization_active.test(std::memory_order_acquire));

 auto hardware_entered = d3d_entered.get_future();
 auto hardware_released = d3d_released.get_future();
 std::stop_source d3d_stop;
 auto hardware = std::async(std::launch::async, [&] {
  return open_synthetic_probe_display(platf::mem_type_e::dxgi, {}, 7, [&] { return d3d_stop.stop_requested(); });
 });
 assert(hardware_entered.wait_for(2s) == std::future_status::ready);
 d3d_stop.request_stop();
 assert(hardware.wait_for(1s) == std::future_status::ready && !hardware.get());
 assert(!open_synthetic_probe_display(platf::mem_type_e::dxgi, {}, 8, {}));
 assert(open_synthetic_probe_display(platf::mem_type_e::system, {}, 8, {}));
 unblock_d3d.set_value();
 assert(hardware_released.wait_for(1s) == std::future_status::ready);
 std::shared_ptr<platf::display_t> reopened;
 const auto open_deadline = std::chrono::steady_clock::now() + 1s;
 while (!reopened && std::chrono::steady_clock::now() < open_deadline) {
  reopened = open_synthetic_probe_display(platf::mem_type_e::dxgi, {}, 8, [] { return false; });
  std::this_thread::yield();
 }
 assert(reopened && static_cast<synthetic_display_t &>(*reopened).adapter == 8);

 auto started = entered.get_future();
 auto reaped = destroyed.get_future();
 std::stop_source stop;
 auto display = std::make_shared<platf::display_t>();
 encoder_t encoder;
 auto probe = std::async(std::launch::async, [&] {
  return make_interruptible_probe_session(display, encoder, {}, std::chrono::steady_clock::now() + 3s,
    [&] { return stop.stop_requested(); }, 0);
 });
 assert(started.wait_for(2s) == std::future_status::ready);
 stop.request_stop();
 assert(probe.wait_for(1s) == std::future_status::ready && !probe.get());
 assert(reaped.wait_for(0s) == std::future_status::timeout);
 encoder_t fallback;
 fallback.stalls = false;
 auto independent = make_interruptible_probe_session(
   display, fallback, {}, std::chrono::steady_clock::now() + 1s, [] { return false; }, 0
 );
 assert(independent);
 release_vendor.set_value();
 assert(reaped.wait_for(1s) == std::future_status::ready);
 const auto deadline = std::chrono::steady_clock::now() + 1s;
 while (encoder.probe_initialization_active.test(std::memory_order_acquire) &&
        std::chrono::steady_clock::now() < deadline) {
  std::this_thread::yield();
 }
 assert(!encoder.probe_initialization_active.test(std::memory_order_acquire));
}
'''

duplication = common + r'''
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
namespace std::this_thread { void sleep_for(std::chrono::milliseconds) {} }
void syncThreadDesktop() {}
int device_result = 0, query_result = 0, duplication_result = 0;
struct adapter_t { void *get() { return this; } };
struct device_t { void *get() { return this; } };
struct dup_t {};
struct native_output_t {
 int QueryInterface(int, void **) { return query_result; }
 int DuplicateOutput(void *, dup_t *) { return duplication_result; }
} native_output;
struct output_t { auto operator->() { return &native_output; } };
using output1_t = output_t;
template<class... Args> int D3D11CreateDevice(Args...) { return device_result; }
namespace platf::dxgi {
''' + function((root / 'src/platform/windows/display_base.cpp').read_text(), '  bool test_dxgi_duplication(') + r'''
}
int main() {
 adapter_t adapter; output_t output;
 for (bool enumeration : {false, true}) {
  for (int status : {0, DXGI_ERROR_UNSUPPORTED, DXGI_ERROR_NOT_CURRENTLY_AVAILABLE, E_ACCESSDENIED, E_DEVICE_FAILED}) {
   duplication_result = status;
   platf::dxgi::capture_initialization_display_unavailable = true; // Every open clears stale reasons.
   assert(platf::dxgi::test_dxgi_duplication(adapter, output, enumeration) == (status == 0));
   assert(!platf::dxgi::capture_initialization_display_unavailable);
  }
 }
 duplication_result = DXGI_ERROR_UNSUPPORTED;
 device_result = E_DEVICE_FAILED;
 assert(!platf::dxgi::test_dxgi_duplication(adapter, output, false));
 assert(!platf::dxgi::capture_initialization_display_unavailable);
 device_result = 0; query_result = E_DEVICE_FAILED;
 assert(!platf::dxgi::test_dxgi_duplication(adapter, output, false));
 assert(!platf::dxgi::capture_initialization_display_unavailable);
}
'''

recovery_helpers = http_source[
    http_source.index('    using capture_clock ='):
    http_source.index('    void prepare_virtual_display_for_session(')
].replace('using capture_clock = std::chrono::steady_clock;', 'using capture_clock = TestClock;')

recovery = common + r'''
#include <array>
#include <cstring>
#include "src/framegen_policy.h"
#include "src/platform/windows/capture_initialization.h"
#include "src/platform/windows/virtual_display_policy.h"
using namespace std::chrono_literals;
struct TestClock {
 using time_point = std::chrono::steady_clock::time_point;
 using duration = std::chrono::steady_clock::duration;
 static inline time_point current = std::chrono::steady_clock::now();
 static time_point now() { return current; }
};
namespace boost {
bool iequals(const std::string &a, const std::string &b) { return a == b; }
namespace algorithm {
std::string trim_copy(const std::string &value) {
 const auto first = value.find_first_not_of(' ');
 return first == std::string::npos ? "" : value.substr(first, value.find_last_not_of(' ') - first + 1);
}
}
}
struct GUID { unsigned char bytes[16]; };
namespace VDISPLAY {
int cancellations = 0;
void cancel_virtual_display_recovery_monitor(GUID) { ++cancellations; }
bool is_virtual_display_selection(const std::string &s) { return s == "virtual-selection"; }
bool is_virtual_display_output(const std::string &s) { return s == "virtual"; }
bool is_sunshine_virtual_display_output(const std::string &) { return false; }
std::optional<bool> is_any_managed_virtual_display_output(const std::string &s) {
 if (s == "unknown-output") return std::nullopt;
 return s == "virtual" || s == "retained-legacy";
}
}
namespace config {
struct { int min_log_level = 0; } sunshine;
struct video_t {
 enum class virtual_display_mode_e { disabled, per_client };
 virtual_display_mode_e virtual_display_mode = virtual_display_mode_e::disabled;
 std::string output_name;
 enum class virtual_display_layout_e { extended, exclusive };
 struct dd_t { enum class config_option_e { verify_only, ensure_only_display }; };
} video;
std::optional<std::string> output = "physical";
auto runtime_output_name_override() { return output; }
void set_runtime_output_name_override(std::optional<std::string> v) { output = v; }
void set_runtime_physical_capture_output(std::string id) { output = std::move(id); }
}
namespace rtsp_stream {
struct launch_session_t {
 std::uint32_t id = 42;
 bool input_only = false, secondary_game_client = false;
 int width = 1920, height = 1080, fps = 60000;
 std::array<unsigned char, 16> virtual_display_guid_bytes {};
 bool capture_display_recovery = false, normal_vdd_identity_newly_reserved = false;
 std::string client_uuid = "client"; unsigned normal_vdd_identity_token = 0;
 std::string virtual_display_device_id;
 bool virtual_display = false, client_requests_virtual_display = false;
 std::optional<bool> client_virtual_display_override, display_preparation_client_virtual_override;
 std::optional<config::video_t::virtual_display_mode_e> virtual_display_mode_override;
 std::optional<config::video_t::virtual_display_layout_e> virtual_display_layout_override;
 std::optional<config::video_t::dd_t::config_option_e> dd_config_option_override;
 std::optional<std::string> output_name_override = "physical";
 bool virtual_display_preparation_override = false, display_config_preapplied = true;
 bool virtual_display_failed = false, normal_vdd_capacity_rejected = false;
 std::string virtual_display_catalog_error;
 bool requested_resolution_only = false;
 std::optional<std::string> physical_fallback_output;
 std::optional<int> virtual_display_ready_since, virtual_display_hdr_enabled;
 struct app_metadata_t { bool virtual_screen; };
 std::optional<app_metadata_t> app_metadata;
};
bool hdr_capture_required(const launch_session_t &, const config::video_t &) { return false; }
}
namespace audio { struct display_change_hold_t {}; }
namespace mail {
constexpr int shutdown = 0;
struct event_t {
 std::atomic_bool active = false;
 bool peek() { return active.load(); }
};
struct man_t { event_t shutdown_event; template<class T> event_t *event(int) { return &shutdown_event; } };
man_t *man = nullptr;
}
bool active = false, protected_peer = false;
bool has_stream_session_activity() { return active; }
namespace platf {
struct adapter_id_t {
 int high_part, low_part;
 bool operator==(const adapter_id_t &) const = default;
};
struct output_adapter_t {
 struct luid_t { int HighPart, LowPart; };
 std::optional<luid_t> luid;
 explicit operator bool() const { return luid.has_value(); }
};
output_adapter_t resolve_output_adapter(const std::string &name) {
 assert(name == "physical-out");
 return {output_adapter_t::luid_t {0, 29}};
}
}
bool selected_display_active = true, recovery_display_active = true, lose_display_during_open = false;
bool physical_active = false, physical_capture_ready = false;
bool wrong_physical_adapter = false;
bool can_restore_topology = true, shutdown_during_capture = false;
bool snapshot_saved = true;
bool deactivate_virtual_on_restore = false, encoder_uses_stop_token = false, encoder_deadline_expired = false;
std::chrono::milliseconds creation_delay {};
std::chrono::milliseconds selected_capture_delay {};
TestClock::time_point last_creation_deadline;
int identity_rollbacks = 0, restored_topologies = 0, scheduled_monitors = 0;
namespace display_device {
std::optional<std::string> active_display_name_for_device_id(const std::string &device_id) {
 if (device_id == "selected-virtual" && selected_display_active) return "selected-display";
 if (device_id == "virtual" && recovery_display_active) return "virtual";
 if (device_id == "physical-id" && physical_active) return "physical-out";
 if (device_id == "retained-legacy" || device_id == "unknown-output") return "unverified-output";
 return std::nullopt;
}
}
struct remote_display_topology {
 static remote_display_topology &instance() { static remote_display_topology t; return t; }
 void rollback_normal_game_identity(const std::string &, unsigned) { ++identity_rollbacks; }
 auto protected_remote_monitor_client_ids() { return protected_peer ? std::vector<int>{1} : std::vector<int>{}; }
};
std::vector<std::string> calls;
bool creation_ok = true, apply_ok = true, cache_ok = true, encoder_ok = true;
namespace video {
std::vector<capture_probe_result_e> results;
std::optional<std::string> first_probed_output;
capture_probe_result_e probe_capture(const config_t &config, std::optional<std::stop_token> backend_probe = std::nullopt,
                                     bool wait_for_backend_ready = true, std::optional<platf::adapter_id_t> *adapter = nullptr) {
 assert(config.framerate == 60 && config.framerateX100 == 6000);
 if (backend_probe && backend_probe->stop_requested()) return capture_probe_result_e::source_not_ready;
 if (config.capture_output == "physical-out") {
  assert(backend_probe && wait_for_backend_ready && config.capture_source == capture_source_e::exact_output && adapter);
  *adapter = platf::adapter_id_t {0, wrong_physical_adapter ? 30 : 29};
  calls.push_back("physical capture");
  return physical_capture_ready ? capture_probe_result_e::ready : capture_probe_result_e::source_not_ready;
 }
 calls.push_back("capture"); assert(!results.empty());
 if (std::count(calls.begin(), calls.end(), "capture") > 1) {
  assert(config.capture_source == capture_source_e::exact_output && config.capture_output == "virtual");
 } else {
  first_probed_output = config.capture_source == capture_source_e::exact_output ? config.capture_output : std::nullopt;
 }
 if (config.capture_output == "selected-display" && lose_display_during_open) selected_display_active = false;
 if (config.capture_output == "selected-display") TestClock::current += selected_capture_delay;
 if (shutdown_during_capture && mail::man) mail::man->shutdown_event.active = true;
 auto result = results.front(); results.erase(results.begin()); return result;
}
bool clear_pending_virtual_display_adapter_hint(unsigned) { calls.push_back("clear_hint"); return true; }
bool has_successful_encoder_probe() { return cache_ok; }
int probe_encoders(std::stop_token stop = {}, std::optional<platf::adapter_id_t> required_adapter = std::nullopt) {
 if (required_adapter) assert((required_adapter == platf::adapter_id_t {0, 29}));
 calls.push_back("encoder");
 encoder_uses_stop_token = stop.stop_possible();
 encoder_deadline_expired = stop.stop_requested();
 return !encoder_ok;
}
}
namespace display_helper_integration {
constexpr auto kStreamStartApplyVerificationTimeout = 8s;
std::optional<std::uint32_t> pending_virtual_apply;
bool clear_pending_virtual_apply(const std::function<bool()> &cancelled, TestClock::time_point) {
 if (cancelled()) return false;
 pending_virtual_apply.reset();
 return true;
}
bool snapshot_current_display_state(const std::function<bool()> &cancelled, TestClock::time_point, bool require_saved_snapshot) {
 assert(require_saved_snapshot);
 return snapshot_saved && !cancelled();
}
std::optional<std::vector<std::vector<std::string>>> capture_physical_topology() {
 if (physical_active) return std::vector<std::vector<std::string>>{{"physical-id"}};
 return std::vector<std::vector<std::string>>{};
}
bool restore_physical_capture_topology(const std::vector<std::vector<std::string>> &topology,
                                      const std::string &device_id, const std::function<bool()> &cancelled,
                                      TestClock::time_point deadline) {
 assert((topology == std::vector<std::vector<std::string>>{{"physical-id"}}));
 assert(device_id == "physical-id" && !cancelled() && deadline > TestClock::now() && deadline <= TestClock::now() + 1s);
 ++restored_topologies;
 if (!can_restore_topology) return false;
 if (deactivate_virtual_on_restore) selected_display_active = false;
 physical_active = true;
 return true;
}
enum class ApplyRetryPolicy { StreamStart };
namespace helpers {
std::optional<int> build_request_from_session(const config::video_t &, const rtsp_stream::launch_session_t &s, bool) {
 assert(s.virtual_display_layout_override == config::video_t::virtual_display_layout_e::exclusive);
 assert(s.dd_config_option_override == config::video_t::dd_t::config_option_e::ensure_only_display);
 calls.push_back("request"); return 1;
}
}
bool apply(int, void *, const std::function<bool()> &, ApplyRetryPolicy, std::chrono::steady_clock::time_point) {
 calls.push_back("apply"); return apply_ok;
}
bool disarm_pending_restore(const std::function<bool()> &cancelled, std::chrono::steady_clock::time_point, bool retry) {
 assert(!cancelled() && retry);
 calls.push_back("disarm");
 return true;
}
}
''' + function(http_source, '    std::function<void()> make_stream_start_restore_disarm(') + r'''
void prepare_virtual_display_for_session(
 const std::shared_ptr<rtsp_stream::launch_session_t> &s, audio::display_change_hold_t &,
 bool idle, bool changes, bool input_only, std::optional<std::string> &output,
 std::optional<unsigned> &, void *, const std::function<void()> &disarm,
 const std::function<bool()> &cancelled, std::chrono::steady_clock::time_point deadline,
 bool preserve, bool, bool skip_snapshot, bool reserve_normal_identity,
 std::stop_token, std::function<void()> *pending_monitor, bool, bool = false) {
 assert(skip_snapshot);
 assert(idle && changes && !input_only && !preserve && !cancelled());
 assert(!s->output_name_override && !config::output && !output);
 assert(s->virtual_display && s->client_requests_virtual_display && s->client_virtual_display_override == true);
 assert(s->virtual_display_mode_override == config::video_t::virtual_display_mode_e::per_client);
 disarm(); calls.push_back("create");
 last_creation_deadline = deadline;
 TestClock::current += creation_delay;
 if (cancelled()) return;
 s->normal_vdd_identity_token = reserve_normal_identity ? 7 : 0;
 s->normal_vdd_identity_newly_reserved = pending_monitor && reserve_normal_identity;
 s->virtual_display_failed = !creation_ok;
 if (creation_ok) {
  s->virtual_display_device_id = "virtual"; output = "virtual"; config::output = "virtual";
  if (pending_monitor) *pending_monitor = [] { ++scheduled_monitors; };
 }
}
void apply_rtsp_framegen_refresh_policy(rtsp_stream::launch_session_t &, bool, bool) {}
namespace proc::display_policy {
std::optional<bool> virtual_display_override(const rtsp_stream::launch_session_t &session) {
 return session.client_virtual_display_override;
}
}
framegen::stream_start_policy_t make_rtsp_framegen_policy(const rtsp_stream::launch_session_t &, bool) { return {}; }
namespace util {
template<class F> struct guard_t {
 F callback;
 bool active = true;
 ~guard_t() { if (active) callback(); }
 void disable() { active = false; }
};
template<class F> auto fail_guard(F callback) { return guard_t<F>{callback}; }
}
''' + recovery_helpers + function(http_source, '    bool recover_failed_capture_for_session(') + r'''
namespace platf::virtual_display_cleanup {
int cleanups = 0;
bool run(const char *, bool restore) { assert(restore); ++cleanups; return true; }
}
''' + function((root / 'src/nvhttp.cpp').read_text(), '  bool recover_capture_display_for_webrtc(') + '\n' + function((root / 'src/nvhttp.cpp').read_text(), '  void rollback_capture_display_recovery(') + r'''
int main() {
 using enum video::capture_probe_result_e;
 audio::display_change_hold_t audio;
 std::promise<void> native_query_entered, release_native_query, native_query_finished;
 auto query_entered = native_query_entered.get_future();
 auto query_can_finish = release_native_query.get_future();
 auto query_finished = native_query_finished.get_future();
 std::stop_source query_stop;
 auto pending_query = std::async(std::launch::async, [&] {
  return query_capture_display([&](std::stop_token) {
   native_query_entered.set_value();
   query_can_finish.wait();
   native_query_finished.set_value();
   return std::optional<int> {7};
  }, query_stop.get_token());
 });
 assert(query_entered.wait_for(1s) == std::future_status::ready);
 query_stop.request_stop();
 assert(pending_query.wait_for(1s) == std::future_status::ready && !pending_query.get());
 assert(query_finished.wait_for(0s) == std::future_status::timeout);
 release_native_query.set_value();
 assert(query_finished.wait_for(1s) == std::future_status::ready);
 std::stop_source retry_query;
 const auto retry_until = std::chrono::steady_clock::now() + 1s;
 std::optional<int> next_query;
 while (!next_query && std::chrono::steady_clock::now() < retry_until) {
  next_query = query_capture_display([](std::stop_token) { return std::optional<int> {8}; }, retry_query.get_token());
  std::this_thread::yield();
 }
 assert(next_query == 8);

 std::stop_source expired_display;
 expired_display.request_stop();
 rtsp_stream::launch_session_t physical_session;
 assert(!rtsp_startup_encoder_probe_failed(physical_session, expired_display.get_token()));
 assert(encoder_uses_stop_token && !encoder_deadline_expired);
 mail::man_t host;
 mail::man = &host;
 {
  capture_deadline_stop_t startup_stop(TestClock::now() + 5s);
  const auto token = startup_stop.token();
  assert(!token.stop_requested());
  host.shutdown_event.active = true;
  const auto wait_until = std::chrono::steady_clock::now() + 1s;
  while (!token.stop_requested() && std::chrono::steady_clock::now() < wait_until) {
   std::this_thread::sleep_for(5ms);
  }
  assert(token.stop_requested());
 }
 mail::man = nullptr;
 bool last_preapplied = false;
 unsigned last_identity_token = 0;
 auto run = [&](std::vector<video::capture_probe_result_e> results, bool may_change = true, bool input = false, bool secondary = false, bool use_pin = true, std::optional<std::string> virtual_id = std::nullopt) {
  calls.clear(); video::results = std::move(results);
  auto session = std::make_shared<rtsp_stream::launch_session_t>();
  session->input_only = input; session->secondary_game_client = secondary;
  std::optional<std::string> output = use_pin ? std::optional<std::string>{"physical"} : std::nullopt; config::output = output;
  if (virtual_id) {
   session->virtual_display = true;
   session->virtual_display_device_id = *virtual_id;
   session->display_config_preapplied = false;
   output = *virtual_id;
   config::output = output;
  }
  std::optional<unsigned> hint = 7;
  bool revert = false;
  VDISPLAY::policy::retained_resume_recovery_rearm_t rearm;
  rearm.stage(VDISPLAY::policy::retained_resume_reuse_path_e::prepared_existing_display, [] {});
  const auto result = recover_failed_capture_for_session(session, audio, output, hint, may_change, false, revert, &rearm);
  if (session->capture_display_recovery) { assert(revert && !rearm.pending()); }
  last_preapplied = session->display_config_preapplied;
  last_identity_token = session->normal_vdd_identity_token;
  return result;
 };
 assert(run({ready})); assert((calls == std::vector<std::string>{"capture"}));
 assert(run({capture_failed})); assert((calls == std::vector<std::string>{"capture"}));
 for (auto result : {ready, capture_failed}) {
  mail::man = &host;
  host.shutdown_event.active = false;
  shutdown_during_capture = true;
  assert(!run({result}));
  assert((calls == std::vector<std::string>{"capture"}));
 }
 mail::man = nullptr;
 shutdown_during_capture = false;
 auto run_virtual = [&](std::vector<video::capture_probe_result_e> results, std::string device_id = "selected-virtual") {
  video::first_probed_output.reset();
  return run(std::move(results), true, false, false, true, device_id);
 };
 assert(run_virtual({ready}));
 assert(video::first_probed_output == "selected-display" && calls.size() == 1);
 assert(run_virtual({capture_failed})); // An active virtual display may be on the secure desktop.
 assert(video::first_probed_output == "selected-display" && calls.size() == 1);
 lose_display_during_open = true;
 assert(run_virtual({capture_failed, ready}));
 assert(video::first_probed_output == "selected-display" && std::count(calls.begin(), calls.end(), "create") == 1);
 selected_display_active = true;
 assert(run_virtual({ready, ready}));
 assert(std::count(calls.begin(), calls.end(), "create") == 1);
 lose_display_during_open = false;
 assert(run_virtual({ready})); // A physical fallback must never satisfy the missing virtual target.
 assert(video::first_probed_output == "virtual" && std::count(calls.begin(), calls.end(), "create") == 1);
 assert(run_virtual({ready}, "")); // An unpublished identity must also go through recovery.
 assert(video::first_probed_output == "virtual" && std::count(calls.begin(), calls.end(), "create") == 1);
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
 encoder_ok = true; assert(run({display_unavailable, ready}));
 assert(std::count(calls.begin(), calls.end(), "encoder") == 1);
 // A disabled normal VDD mode must never veto actual display-failure recovery.
 assert(config::video.virtual_display_mode == config::video_t::virtual_display_mode_e::disabled);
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

 // Run the same launch/resume recovery code with an absolute startup clock.
 cache_ok = true;
 rtsp_stream::launch_session_t explicit_virtual;
 explicit_virtual.client_virtual_display_override = false;
 explicit_virtual.output_name_override = " virtual-selection ";
 physical_active = physical_capture_ready = true;
 config::output = "physical-id";
 const auto approved_output = probe_physical_capture_output(
   session_capture_probe_config(explicit_virtual),
   {{"retained-legacy"}, {"unknown-output"}, {"physical-id"}},
   "retained-legacy", std::stop_token {}
 );
 assert(approved_output == "physical-id");
 snapshot_saved = false;
 calls.clear();
 auto unconfirmed_snapshot = begin_rtsp_capture_startup(explicit_virtual, true, TestClock::now());
 assert(!unconfirmed_snapshot.physical_output && !unconfirmed_snapshot.snapshot_attempted && calls.empty());
 snapshot_saved = true;
 auto explicit_startup = begin_rtsp_capture_startup(explicit_virtual, true, TestClock::now());
 assert(explicit_startup.physical_output == "physical-id" && explicit_startup.deadline() == TestClock::now() + 5s);
 explicit_virtual.requested_resolution_only = true;
 auto private_startup = begin_rtsp_capture_startup(explicit_virtual, true, TestClock::now());
 assert(!private_startup.physical_output && private_startup.deadline() == TestClock::now() + 8s);

 auto run_rtsp = [&](rtsp_capture_startup_t &startup, std::vector<video::capture_probe_result_e> results,
                     std::string virtual_id = {}, bool use_virtual_display = true, unsigned pending_session_id = 42) {
  calls.clear(); video::results = std::move(results);
  auto session = std::make_shared<rtsp_stream::launch_session_t>();
  session->virtual_display = use_virtual_display;
  session->virtual_display_device_id = std::move(virtual_id);
  session->virtual_display_guid_bytes[0] = 1;
  std::optional<std::string> output = "virtual"; config::output = output;
  std::optional<unsigned> hint = 7;
  bool revert = false;
  VDISPLAY::policy::retained_resume_recovery_rearm_t rearm;
  rearm.stage(VDISPLAY::policy::retained_resume_reuse_path_e::prepared_existing_display, [] { ++scheduled_monitors; });
  display_helper_integration::pending_virtual_apply = pending_session_id;
  const auto disarm = make_stream_start_restore_disarm([] { return false; }, startup.deadline());
  disarm();
  const auto accepted = recover_failed_capture_for_session(session, audio, output, hint, true, false, revert, &rearm, true, &startup, disarm);
  assert(std::count(calls.begin(), calls.end(), "disarm") == 1);
  if (session->physical_fallback_output) {
   assert(!session->virtual_display && output == "physical-id" && config::output == output);
   assert(!startup.pending_recovery_monitor && !rearm.pending() && !hint && session->normal_vdd_identity_token == 0);
   assert(!display_helper_integration::pending_virtual_apply);
  }
  return std::pair {accepted, session->physical_fallback_output};
 };
 auto with_physical = [](std::chrono::milliseconds already_elapsed) {
  return rtsp_capture_startup_t {TestClock::now() - already_elapsed, {{"physical-id"}}, "physical-id", [] { ++scheduled_monitors; }, true};
 };
 auto assert_physical_fallback = [&](rtsp_capture_startup_t &startup, std::vector<video::capture_probe_result_e> results) {
  const auto [accepted, output] = run_rtsp(startup, std::move(results));
  assert(accepted && output == "physical-id");
 };
 physical_active = physical_capture_ready = true;
 creation_delay = 2500ms;
 auto on_time = with_physical(2s);
 assert(run_rtsp(on_time, {ready}).first && on_time.pending_recovery_monitor);
 assert(display_helper_integration::pending_virtual_apply == 42);
 assert(last_creation_deadline == on_time.started + 5s);
 assert(std::count(calls.begin(), calls.end(), "physical capture") == 0);

 auto too_late = with_physical(3500ms);
 assert_physical_fallback(too_late, {});
 assert(last_creation_deadline == too_late.started + 5s);
 assert(std::count(calls.begin(), calls.end(), "capture") == 0);
 assert(std::count(calls.begin(), calls.end(), "physical capture") == 1 && VDISPLAY::cancellations > 0);

 auto recovery_fails = with_physical(1s);
 creation_delay = 0ms;
 physical_active = false;
 const auto rollbacks_before = identity_rollbacks;
 assert_physical_fallback(recovery_fails, {source_not_ready});
 assert(TestClock::now() < recovery_fails.deadline() && restored_topologies == 1);
 assert(identity_rollbacks == rollbacks_before + 1);

 auto pending_apply = with_physical(5s);
 pending_apply.virtual_apply_attempted = true;
 assert_physical_fallback(pending_apply, {});
 assert(restored_topologies == 2 && !pending_apply.virtual_apply_attempted);

 can_restore_topology = false;
 auto restore_fails = with_physical(8s);
 restore_fails.virtual_apply_attempted = true;
 assert(!run_rtsp(restore_fails, {}).first && restored_topologies == 3);
 assert(std::count(calls.begin(), calls.end(), "physical capture") == 0);
 can_restore_topology = true;

 auto encoder_cache_miss = with_physical(5s);
 cache_ok = false;
 assert_physical_fallback(encoder_cache_miss, {});
 assert(encoder_uses_stop_token);
 cache_ok = true;
 auto mismatched_adapter = with_physical(8s);
 wrong_physical_adapter = true;
 assert(!run_rtsp(mismatched_adapter, {}).first);
 assert(std::count(calls.begin(), calls.end(), "physical capture") == 1);
 wrong_physical_adapter = false;

 // A late fallback that changed topology must discard the earlier ready result.
 auto stale_ready = with_physical(4750ms);
 selected_display_active = true;
 selected_capture_delay = 500ms;
 physical_active = physical_capture_ready = false;
 deactivate_virtual_on_restore = true;
 creation_ok = false;
 assert(!run_rtsp(stale_ready, {ready}, "selected-virtual").first);
 assert(!selected_display_active && !display_helper_integration::pending_virtual_apply);
 selected_capture_delay = 0ms;
 deactivate_virtual_on_restore = false;
 creation_ok = true;

 physical_active = physical_capture_ready = false;
 creation_delay = 4s;
 rtsp_capture_startup_t headless {TestClock::now() - 2s, {}, std::nullopt, {}};
 assert(run_rtsp(headless, {ready}).first && headless.pending_recovery_monitor);
 assert(TestClock::now() == headless.started + 6s);
 assert(last_creation_deadline == headless.started + 8s);
 rtsp_capture_startup_t expired_headless {TestClock::now() - 8s, {}, std::nullopt, {}};
 assert(!run_rtsp(expired_headless, {}).first);
 assert(std::count(calls.begin(), calls.end(), "create") == 0);
 rtsp_capture_startup_t expired_physical {TestClock::now() - 8s, {}, std::nullopt, {}};
 assert(run_rtsp(expired_physical, {ready}, {}, false).first);
 assert(std::count(calls.begin(), calls.end(), "capture") == 1);
 assert(std::count(calls.begin(), calls.end(), "create") == 0);
 assert(run_rtsp(expired_physical, {source_not_ready}, {}, false).first);
 assert(std::count(calls.begin(), calls.end(), "create") == 0);
 rtsp_capture_startup_t no_output {TestClock::now(), {}, std::nullopt, {}};
 assert(!run_rtsp(no_output, {display_unavailable}).first);
 assert(scheduled_monitors == 0);

 physical_active = physical_capture_ready = true;
 creation_delay = 0ms;
 rtsp_capture_startup_t no_virtual_preflight {TestClock::now(), {}, std::nullopt, {}};
 const auto recovered_physical = run_rtsp(no_virtual_preflight, {display_unavailable, source_not_ready}, {}, false);
 assert(no_virtual_preflight.snapshot_attempted && no_virtual_preflight.physical_output == "physical-id");
 assert(recovered_physical.first && recovered_physical.second == "physical-id");
 auto paused_resume = with_physical(5s);
 auto resumed = run_rtsp(paused_resume, {}, {}, true, 17);
 assert(resumed.first && resumed.second == "physical-id" && !display_helper_integration::pending_virtual_apply);
}
'''

preservation = common + r'''
namespace display_helper_integration {
int snapshots = 0;
bool snapshot_current_display_state(const std::function<bool()> &, std::chrono::steady_clock::time_point) { ++snapshots; return true; }
}
struct session_t { bool capture_display_recovery = false; std::optional<std::string> output_name_override; };
struct app_t { std::optional<std::string> output_name_override = "physical"; } _app;
void prepare_snapshot(bool no_active_sessions, bool capture_display_recovery) {
 std::function<bool()> display_startup_cancelled = [] { return false; };
 auto display_startup_deadline = std::chrono::steady_clock::now();
 bool startup_snapshot_attempted = false;
''' + function(http_source, '      if (no_active_sessions && !capture_display_recovery && !startup_snapshot_attempted) {') + r'''
}
int main() {
 prepare_snapshot(true, false);
 assert(display_helper_integration::snapshots == 1);
 prepare_snapshot(true, true);
 assert(display_helper_integration::snapshots == 1); // Retry keeps the original restore baseline.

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

call_marker = '      if (!launch_session->input_only &&\n          !recover_failed_capture_for_session('
resume_argument = http_source.index('revert_display_configuration, &retained_resume_recovery_rearm, true, &capture_startup')
resume_start = http_source.rfind(call_marker, 0, resume_argument)
assert resume_start >= 0
launch_start = http_source.index(call_marker)
launch_statement = http_source[launch_start:http_source.index('#endif', launch_start)]
resume_statement = http_source[resume_start:http_source.index('#endif', resume_start)]
base_source = (root / 'src/platform/windows/display_base.cpp').read_text()
classification_start = base_source.index('      if (enumeration_failed) {')
classification_end = base_source.index('      BOOST_LOG(error) << "Failed to locate an output device"', classification_start)
classification_body = base_source[classification_start:classification_end]

call_sites = common + r'''
namespace audio { struct display_change_hold_t {}; }
namespace rtsp_stream {
struct launch_session_t {
 bool input_only = false, normal_vdd_capacity_rejected = false;
 bool capture_display_recovery = false, virtual_display = false;
 std::optional<std::string> physical_fallback_output;
};
}
namespace dispatch { bool include_request_identity_log_fields(int) { return false; } }
namespace video { bool encoder_cache_ok = false; bool has_successful_encoder_probe() { return encoder_cache_ok; } }
struct Tree {
 int status = 0, gamesession = 1, resume = 1;
 bool encoder_probe_failed = false;
 std::string message;
 void put(const char *name, int value) {
  if (std::string_view(name) == "root.<xmlattr>.status_code") status = value;
  else if (std::string_view(name) == "root.gamesession") gamesession = value;
  else if (std::string_view(name) == "root.resume") resume = value;
  else assert(false);
 }
 void put(const char *name, const char *value) {
  assert(std::string_view(name) == "root.<xmlattr>.status_message");
  message = value;
 }
};
int probes=0; bool may_change_seen=true, recovery_succeeded=true;
bool recover_failed_capture_for_session(const std::shared_ptr<rtsp_stream::launch_session_t> &, audio::display_change_hold_t &, std::optional<std::string> &, std::optional<unsigned> &, bool may_change, bool, bool &, int *, bool, int *, const std::function<void()> &) { ++probes;may_change_seen=may_change;return recovery_succeeded; }
void launch_call(bool input, Tree &tree) {
 auto launch_session=std::make_shared<rtsp_stream::launch_session_t>();launch_session->input_only=input;
 audio::display_change_hold_t request_audio_hold;
 std::optional<std::string> pending_output_override;std::optional<unsigned> pending_adapter_hint;
 bool revert_display_configuration=false;int trace_id=0,capture_startup=0;
 const auto disarm_startup_restore = [] {};
 bool encoder_probe_failed = true;
 std::string virtual_display_fallback_message;
''' + launch_statement + r'''
 tree.encoder_probe_failed = encoder_probe_failed;
}
void resume_call(bool input, bool joining_existing_game_output, Tree &tree) {
 auto launch_session=std::make_shared<rtsp_stream::launch_session_t>();launch_session->input_only=input;
 audio::display_change_hold_t request_audio_hold;
 std::optional<std::string> pending_output_override;std::optional<unsigned> pending_adapter_hint;
 const auto disarm_startup_restore = [] {};
 bool revert_display_configuration=false;int trace_id=0,retained_resume_recovery_rearm=0,capture_startup=0;
 bool encoder_probe_failed = true;
 std::string virtual_display_fallback_message;
''' + resume_statement + r'''
 tree.encoder_probe_failed = encoder_probe_failed;
}
int main() {
 Tree launch, resume;
 launch_call(true,launch);resume_call(true,false,resume);assert(probes==0);
 launch_call(false,launch);assert(probes==1 && may_change_seen);
 resume_call(false,true,resume);assert(probes==2 && !may_change_seen);
 resume_call(false,false,resume);assert(probes==3 && may_change_seen);
 assert(launch.encoder_probe_failed && resume.encoder_probe_failed);
 video::encoder_cache_ok = true;
 launch_call(false,launch);
 resume_call(false,false,resume);
 assert(!launch.encoder_probe_failed && !resume.encoder_probe_failed);
 recovery_succeeded = false;
 launch_call(false,launch);
 resume_call(false,false,resume);
 assert(launch.gamesession == 0 && launch.resume == 1);
 assert(resume.resume == 0 && resume.gamesession == 1);
 for (const auto &response : {launch, resume}) {
  assert(response.status == 503);
  assert(response.message == "The requested display is unavailable for capture. Try again.");
 }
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

with tempfile.TemporaryDirectory(prefix='capture-launch-recovery-') as directory:
    directory = Path(directory)
    for name, program in [('classification', classification), ('idle-wgc', idle_wgc), ('shared-physical-capture', shared_physical_capture), ('pending-virtual-apply', pending_virtual_apply), ('interruptible-encoder', interruptible_encoder), ('duplication', duplication), ('recovery', recovery), ('preservation', preservation), ('startup', startup), ('call-sites', call_sites), ('native-classification', classification_init), ('default-adapter', adapter_filters), ('browser-rollback-order', guard_order)]:
        source = directory / f'{name}.cpp'
        binary = directory / name
        source.write_text(program)
        subprocess.run([args.compiler, '-std=c++23', '-Wall', '-Wextra', '-Werror', '-I', str(root), str(source), '-o', str(binary)], check=True)
        subprocess.run([str(binary)], check=True)
        print(f'{name}: production behavior passed')
