// The functions that the browser demo calls.
//
// There are two data centers: number 0 runs Ebb. Number 1 is its twin, copied when an event starts.
// It serves exactly the same requests, so it shows what would have happened without Ebb.
#include <emscripten/emscripten.h>

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <span>

#include "ebb/controller.hpp"
#include "ebb/fleet.hpp"
#include "ebb/replay.hpp"

namespace {

std::shared_ptr<const ebb::Replay> replay;
std::optional<ebb::Fleet> ours;
std::optional<ebb::Fleet> twin;
std::optional<ebb::Controller> controller;

const ebb::ServiceQuality& quality(int site, int priority) {
  const ebb::Fleet& fleet = site == 1 && twin ? *twin : *ours;
  return fleet.quality(static_cast<ebb::Priority>(priority));
}

// What a lamp on the floor shows. The demo's worker.js lists the same values.
enum class Lamp : std::uint8_t { kIdle, kUrgent, kStandard, kFlexible, kAny, kAsleep, kBroken };

}  // namespace

extern "C" {

EMSCRIPTEN_KEEPALIVE void ebb_load(const std::byte* data, std::size_t size) {
  replay = std::make_shared<const ebb::Replay>(ebb::Replay::parse(std::span(data, size)));
}

// Unix time at which the recording starts.
EMSCRIPTEN_KEEPALIVE double ebb_recording_start() {
  return static_cast<double>(replay->common_start());
}

// Starts at this Unix time, without a twin.
EMSCRIPTEN_KEEPALIVE void ebb_start(double unix_time) {
  const ebb::FleetConfig config;
  ours.emplace(config, replay, static_cast<std::int64_t>(unix_time));
  twin.reset();
  controller.emplace(ebb::ControllerConfig{}, config);
}

// Runs one second and returns the average power in watts.
EMSCRIPTEN_KEEPALIVE double ebb_second() {
  const double watts = ours->advance(1);
  controller->step(*ours, watts);
  return watts;
}

// The same for the twin. Zero if there is none.
EMSCRIPTEN_KEEPALIVE double ebb_twin_second() { return twin ? twin->advance(1) : 0.0; }

EMSCRIPTEN_KEEPALIVE void ebb_start_event(double watts, double seconds) {
  ours->clear_quality();
  twin = ours;
  controller->start_event(*ours, watts, seconds);
}

EMSCRIPTEN_KEEPALIVE void ebb_end_event() { controller->end_event(); }

// Failures hit both data centers.
EMSCRIPTEN_KEEPALIVE void ebb_break_servers(int first, int count) {
  ours->break_servers(first, count);
  if (twin) twin->break_servers(first, count);
}

EMSCRIPTEN_KEEPALIVE void ebb_repair() {
  ours->repair();
  if (twin) twin->repair();
}

EMSCRIPTEN_KEEPALIVE int ebb_phase() { return static_cast<int>(controller->phase()); }
EMSCRIPTEN_KEEPALIVE double ebb_shortfall() { return controller->shortfall_watts(); }
EMSCRIPTEN_KEEPALIVE double ebb_held() { return static_cast<double>(ours->held()); }

// Seconds that a share `q` of the finished requests of this priority stays below.
EMSCRIPTEN_KEEPALIVE double ebb_first_token(int site, int priority, double q) {
  return quality(site, priority).first_token.quantile(q);
}
EMSCRIPTEN_KEEPALIVE double ebb_total(int site, int priority, double q) {
  return quality(site, priority).total.quantile(q);
}
// Writes two bytes for each server: what it does, and how many requests it is answering.
EMSCRIPTEN_KEEPALIVE void ebb_lamps(std::uint8_t* out) {
  const ebb::Settings& settings = ours->settings();
  const int working = ours->working();
  int position = 0;  // Among the servers that work.
  for (const ebb::Server& server : ours->servers()) {
    Lamp lamp = Lamp::kIdle;
    if (server.state() == ebb::Server::State::kBroken) {
      lamp = Lamp::kBroken;
    } else {
      const int from_end = working - 1 - position;
      if (server.state() == ebb::Server::State::kSleeping) {
        lamp = Lamp::kAsleep;
      } else if (!settings.pooled) {
        lamp = Lamp::kAny;
      } else if (position < settings.urgent_servers) {
        lamp = Lamp::kUrgent;
      } else if (from_end < settings.standard_servers) {
        lamp = Lamp::kStandard;
      } else if (from_end < settings.standard_servers + settings.flexible_servers) {
        lamp = Lamp::kFlexible;
      }
      ++position;
    }
    *out++ = static_cast<std::uint8_t>(lamp);
    *out++ = static_cast<std::uint8_t>(std::min(server.running(), 255));
  }
}

}  // extern "C"
