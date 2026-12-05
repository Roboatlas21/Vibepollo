#!/usr/bin/env python3
"""Exercise the production readiness function with deterministic time/outputs.

Usage: python3 test_virtual_capture_readiness.py [repository] [video.cpp] [config.cpp]
Optional source paths permit selecting a matching historical pair. An omitted
source path uses the current repository file. Windows display enumeration and the monotonic clock are boundaries;
the readiness decision, timeout, state reset, and index selection are unmodified.
"""
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parents[4]
source = Path(sys.argv[2]) if len(sys.argv) > 2 else root / "src/video.cpp"
config_source = Path(sys.argv[3]) if len(sys.argv) > 3 else root / "src/config.cpp"
match = re.search(r"^    bool ensure_virtual_display_ready\([\s\S]*?^    }", source.read_text(), re.M)
if not match:
    raise RuntimeError("Missing production readiness function")
function = match.group().replace("std::chrono::steady_clock", "TestClock")
getter_match = re.search(r"^  std::optional<std::string> runtime_output_name_override\([\s\S]*?^  }",
                         config_source.read_text(), re.M)
if not getter_match:
    raise RuntimeError("Missing production output override getter")
shutdown_match = re.search(
    r"    std::size_t display_retry_failures = 0;\n"
    r"    while \(encode_session_ctx_queue.running\(\)\) \{\n"
    r"([\s\S]*?^      if \(synced_session_ctxs.empty\(\)\) \{\n"
    r"        return encode_e::ok;\n      \})",
    source.read_text(), re.M,
)
# Old revisions have no readiness-loop shutdown handling: tests still exercise
# their absence by leaving the wrapper body empty.
shutdown = shutdown_match.group(1) if shutdown_match else ""
harness = r'''
#include <algorithm>
#include <chrono>
#include <cctype>
#include <deque>
#include <iostream>
#include <memory>
#include <optional>
#include <sstream>
#include <shared_mutex>
#include <string>
#include <vector>
// Select the production platform branch after the native standard library.
#ifdef SUNSHINE_TEST_WINDOWS
  #ifndef _WIN32
    #define _WIN32
  #endif
#else
  #undef _WIN32
#endif
struct TestClock {
  using time_point = std::chrono::steady_clock::time_point;
  static inline time_point current{std::chrono::seconds(1)};
  static time_point now() { return current; }
};
std::ostringstream logs;
#define BOOST_LOG(level) logs
bool prefer_virtual = true;
std::optional<std::string> virtual_output = "virtual";
bool should_prefer_virtual_display() { return prefer_virtual; }
auto active_virtual_display_dxgi_name() { return virtual_output; }
namespace config {
  std::optional<std::string> target, deferred_target;
  std::optional<std::string> &g_runtime_output_name_override = target;
  std::optional<std::string> &g_deferred_virtual_output_name_override = deferred_target;
  std::shared_mutex g_output_override_mutex;
  bool physical_pin = false;
  std::optional<std::string> runtime_output_name_override(bool include_deferred = false);
  // CONFIG_GETTER
  auto runtime_physical_capture_output() { return physical_pin ? target : std::nullopt; }
  std::string get_active_output_name() { return "virtual"; }
}
namespace platf::dxgi { bool secure = false; bool is_secure_desktop_active() { return secure; } }
namespace VDISPLAY {
  bool classification_available = true;
  std::optional<std::string> resolveActiveVirtualDisplayDeviceId(const std::string &name, const std::string &, bool allow_any) {
    if (allow_any) throw "exact output resolution required";
    return name == "virtual" ? std::optional<std::string>{"vdd-id"} : std::nullopt;
  }
  std::optional<bool> is_any_managed_virtual_display_output(const std::string &id) {
    if (!classification_available) return std::nullopt;
    return id == "vdd-id" || id == "virtual";
  }
}
namespace display_device {
  std::optional<std::string> attached;
  const std::string physical_name = R"(\\.\DISPLAY2)";
  bool physical_attached = false;
  bool topology_available = true;
  enum class output_state_e { active, missing, unknown };
  std::string map_output_name(const std::string &name) {
    return name == "vdd-id" && attached ? *attached : name;
  }
  output_state_e get_output_state(const std::string &name) {
    if (!topology_available) return output_state_e::unknown;
    return (attached && name == *attached) || (physical_attached && name == physical_name) ?
      output_state_e::active : output_state_e::missing;
  }
  auto active_display_name_for_device_id(const std::string &id) {
    if (id == "physical-id-2") return topology_available ? std::optional<std::string>{"physical-2"} : std::nullopt;
    if (id == "virtual" || id == physical_name) return std::optional<std::string>{};
    if (id != "vdd-id") throw "unexpected capture target";
    return attached;
  }
}
namespace boost {
  bool iequals(const std::string &a, const std::string &b) {
    return a.size() == b.size() && std::equal(a.begin(), a.end(), b.begin(),
      [](unsigned char x, unsigned char y) { return std::tolower(x) == std::tolower(y); });
  }
}
// PRODUCTION
struct Event {
  bool value = false;
  int raises = 0;
  bool peek() const { return value; }
  void raise(bool next) { value = next; ++raises; }
};
struct sync_session_ctx_t { Event *shutdown_event; Event *join_event; };
using Session = sync_session_ctx_t;
using namespace std::chrono_literals;
struct Queue {
  std::deque<Session> pending;
  std::optional<Session> pop(std::chrono::milliseconds wait) {
    if (wait != 0ms) throw "Readiness must not block while admitting peers";
    if (pending.empty()) return std::nullopt;
    auto session = pending.front();
    pending.pop_front();
    return session;
  }
};
enum class encode_e { ok, reinit };
encode_e check_readiness_shutdown(std::vector<std::unique_ptr<Session>> &synced_session_ctxs, Queue &encode_session_ctx_queue) {
// SHUTDOWN
  return encode_e::reinit;
}
int failures = 0;
void check(bool result, const char *name) {
  if (!result) { std::cerr << "FAIL: " << name << '\n'; ++failures; }
}
void advance(int seconds) { TestClock::current += std::chrono::seconds(seconds); }
void reset() {
  std::vector<std::string> empty;
  int index = 0;
  ensure_virtual_display_ready(empty, index);
  prefer_virtual = true;
  virtual_output = "virtual";
  advance(100);
}
int main() {
  int index = 0;
  std::vector<std::string> names{"physical"};
#ifdef _WIN32
  reset();
  check(!ensure_virtual_display_ready(names, index), "missing named output waits");
  for (int pass = 0; pass < 4; ++pass) {
    advance(4);
    check(!ensure_virtual_display_ready(names, index), "timeout cannot approve physical capture");
  }
  names.push_back("VIRTUAL");
  check(ensure_virtual_display_ready(names, index) && index == 1, "returning output is selected case-insensitively");

  reset(); names = {"physical"}; index = 0; virtual_output.reset();
  check(!ensure_virtual_display_ready(names, index), "unresolved identity waits");
  advance(4);
  check(!ensure_virtual_display_ready(names, index), "unresolved timeout cannot approve physical capture");

  // Winlogon normally prefers an available physical monitor. An attached
  // session VDD still owns capture even when duplication enumeration omits it.
  prefer_virtual = false;
  config::target = "vdd-id";
  platf::dxgi::secure = true;
  display_device::attached = "virtual";
  config::target.reset();
  config::deferred_target = "vdd-id"; // Production publication while already locked.
  check(!config::runtime_output_name_override() && config::runtime_output_name_override(true) == "vdd-id",
        "capture getter retains the deferred session target");
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual",
        "locked resume selects its deferred VDD instead of the physical monitor");
  display_device::attached.reset();
  names = {"physical"}; index = 0;
  check(!ensure_virtual_display_ready(names, index),
        "missing deferred VDD cannot authorize physical capture");
  VDISPLAY::classification_available = false;
  check(!ensure_virtual_display_ready(names, index),
        "unknown withdrawn deferred target cannot authorize the physical monitor");
  display_device::attached = "virtual";
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual",
        "unknown classification still requires the exact attached target");
  config::target = display_device::physical_name;
  config::deferred_target.reset();
  display_device::physical_attached = true;
  names = {"physical-1", display_device::physical_name};
  index = 0;
  check(ensure_virtual_display_ready(names, index) && names.at(index) == display_device::physical_name,
        "unknown physical name selects the exact freshly active output");
  display_device::topology_available = false;
  check(!ensure_virtual_display_ready(names, index),
        "unavailable topology cannot authorize the named output from a stale capture list");
  display_device::topology_available = true;
  display_device::physical_attached = false;
  check(!ensure_virtual_display_ready(names, index),
        "unknown withdrawn physical name rejects a stale capture-list entry");
  display_device::physical_attached = true;
  names = {"physical-1"};
  check(ensure_virtual_display_ready(names, index) && names.at(index) == display_device::physical_name,
        "active named physical output can be omitted from duplication enumeration");
  display_device::physical_attached = false;
  names = {"physical"};
  index = 0;
  VDISPLAY::classification_available = true;
  config::target = "vdd-id";
  config::deferred_target.reset();
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual", "locked VDD opens by device ID");
  index = 0;
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual" &&
        std::count(names.begin(), names.end(), "virtual") == 1, "retry selects the existing virtual entry");
  index = 0;
  check(ensure_virtual_display_ready(names, index, false) && index == 0, "locked exact-output session is unchanged");
  config::target = "virtual"; index = 0;
  check(ensure_virtual_display_ready(names, index) && index == 1, "named managed output uses its verified capture-list entry");
  names = {"physical"}; index = 0;
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual", "named VDD resolves independently of duplication enumeration");
  display_device::attached.reset();
  names = {"physical", "virtual"}; index = 0;
  check(!ensure_virtual_display_ready(names, index), "withdrawn named VDD rejects a stale capture-list entry");
  display_device::attached = "virtual";
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual", "returning named VDD is verified again");
  display_device::attached = "virtual-new";
  config::target = "vdd-id";
  names = {"physical", "virtual"}; index = 1;
  check(ensure_virtual_display_ready(names, index) && names.at(index) == "virtual-new",
        "renamed VDD selects its verified attachment instead of the stale capture-list name");
  config::target = "vdd-id";
  display_device::attached.reset();
  check(!ensure_virtual_display_ready(names, index), "withdrawn VDD cannot authorize the other monitor");
  config::target = "physical-id-2";
  display_device::attached = "virtual";
  const auto resolved_pin = display_device::active_display_name_for_device_id(*config::target);
  check(resolved_pin == "physical-2", "capture refresh resolves its physical pin");
  names = {resolved_pin.value()}; index = 0; // refresh_displays publishes only the resolved pin.
  config::deferred_target.reset(); // Physical publication clears deferred virtual state.
  VDISPLAY::classification_available = display_device::topology_available = false;
  check(!ensure_virtual_display_ready(names, index), "unclassified unpinned target waits without topology");
  config::physical_pin = true;
  check(ensure_virtual_display_ready(names, index) && index == 0 && names.at(index) == "physical-2", "locked physical pin keeps its selected monitor");
  names.clear(); index = -1; // A failed refresh lookup cannot retain a stale selection.
  check(!ensure_virtual_display_ready(names, index), "unresolved physical pin waits for capture refresh");
  VDISPLAY::classification_available = display_device::topology_available = true;
  config::physical_pin = platf::dxgi::secure = false;
  config::deferred_target.reset();
  display_device::attached.reset();
  config::target.reset();
  names = {"physical"};

  // Preference changes release a pending wait.
  prefer_virtual = true;
  check(!ensure_virtual_display_ready(names, index), "virtual preference starts a pending wait");
  prefer_virtual = false;
  check(ensure_virtual_display_ready(names, index) && index == 0, "physical preference ends wait");
  prefer_virtual = true;
  check(!ensure_virtual_display_ready(names, index), "new virtual preference starts a fresh wait");

  // Topology-owned exact-output paths have already validated their own target.
  check(ensure_virtual_display_ready(names, index, false), "exact-output path bypasses process preference");
  check(!ensure_virtual_display_ready(names, index), "exact-output bypass clears stale wait");

  reset(); names.clear(); index = 5;
  check(!ensure_virtual_display_ready(names, index) && index == 0, "empty list remains unavailable");
  names = {"physical", "virtual"}; index = -1;
  check(ensure_virtual_display_ready(names, index) && index == 1, "ready target overrides invalid prior index");

  reset(); names = {"physical"}; index = 0;
  check(!ensure_virtual_display_ready(names, index), "disconnect begins a fresh wait");
  advance(4);
  check(!ensure_virtual_display_ready(names, index), "disconnect cannot select remaining physical output");
#else
  config::target = "current";
  config::deferred_target = "deferred";
  check(config::runtime_output_name_override(true) == "current", "non-Windows getter ignores deferred state");
  config::target.reset();
  check(!config::runtime_output_name_override(true), "non-Windows getter has no implicit deferred output");
  index = 5;
  check(ensure_virtual_display_ready(names, index) && index == 0, "non-Windows clamps index");
  names.clear();
  check(!ensure_virtual_display_ready(names, index), "non-Windows rejects empty list");
#endif
  Event stopped{true}, active, stopped_join, active_join;
  std::vector<std::unique_ptr<Session>> sessions;
  Queue queue;
  sessions.push_back(std::make_unique<Session>(&stopped, &stopped_join));
  sessions.push_back(std::make_unique<Session>(&active, &active_join));
  check(check_readiness_shutdown(sessions, queue) == encode_e::reinit &&
        sessions.size() == 1 && stopped_join.value && !active_join.value,
        "cancelled session is joined while active peer keeps waiting");
  active.raise(true);
  check(check_readiness_shutdown(sessions, queue) == encode_e::ok &&
        sessions.empty() && active_join.value,
        "last session cancellation ends readiness retry");

  // A disconnected peer may still be queued behind a live client whose display
  // never becomes available. Acknowledging only admitted contexts strands it.
  Event first, first_join, queued_stopped{true}, queued_join;
  sessions.push_back(std::make_unique<Session>(&first, &first_join));
  queue.pending.push_back({&queued_stopped, &queued_join});
  check(check_readiness_shutdown(sessions, queue) == encode_e::reinit &&
        sessions.size() == 1 && queue.pending.empty() && queued_join.raises == 1 && !first_join.value,
        "queued disconnected peer joins while live first client awaits display");

  Event second, second_join, third_stopped{true}, third_join;
  queue.pending.push_back({&second, &second_join});
  queue.pending.push_back({&third_stopped, &third_join});
  check(check_readiness_shutdown(sessions, queue) == encode_e::reinit &&
        sessions.size() == 2 && queue.pending.empty() && third_join.raises == 1 &&
        sessions.back()->shutdown_event == &second && !second_join.value,
        "mixed queued peers preserve live clients and join stopped clients");

  first.raise(true);
  check(check_readiness_shutdown(sessions, queue) == encode_e::reinit &&
        sessions.size() == 1 && first_join.raises == 1 && !second_join.value &&
        queued_join.raises == 1 && third_join.raises == 1,
        "remaining admitted peer survives first-client cancellation without duplicate joins");

  Event last_stopped{true}, last_join;
  queue.pending.push_back({&last_stopped, &last_join});
  second.raise(true);
  check(check_readiness_shutdown(sessions, queue) == encode_e::ok &&
        sessions.empty() && queue.pending.empty() && second_join.raises == 1 && last_join.raises == 1,
        "all admitted and queued peers join before ending readiness retries");

  // An incoming live client must survive cancellation of the sole old client.
  Event old_stopped{true}, old_join, incoming, incoming_join;
  sessions.push_back(std::make_unique<Session>(&old_stopped, &old_join));
  queue.pending.push_back({&incoming, &incoming_join});
  check(check_readiness_shutdown(sessions, queue) == encode_e::reinit &&
        sessions.size() == 1 && sessions.front()->shutdown_event == &incoming &&
        queue.pending.empty() && old_join.raises == 1 && !incoming_join.value,
        "queued live client is retained when all previously admitted clients stop");
  return failures ? 1 : 0;
}
'''.replace("// PRODUCTION", function).replace("// SHUTDOWN", shutdown).replace("// CONFIG_GETTER", getter_match.group())
with tempfile.TemporaryDirectory(prefix="virtual-capture-readiness-") as temporary:
    cpp = Path(temporary) / "test.cpp"
    cpp.write_text(harness)
    for platform, flags in [("Windows", ["-DSUNSHINE_TEST_WINDOWS"]), ("non-Windows", [])]:
        exe = Path(temporary) / platform
        subprocess.run(["g++", "-std=c++20", "-Wall", "-Wextra", "-Werror", "-Wno-unused-parameter", *flags, str(cpp), "-o", str(exe)], check=True)
        subprocess.run([str(exe)], check=True)
        print(f"{platform} production virtual capture readiness regressions passed")
