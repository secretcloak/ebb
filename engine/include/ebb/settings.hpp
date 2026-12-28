// What the controller tells a fleet of servers, whether they are simulated or real.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <vector>

#include "ebb/request.hpp"

namespace ebb {

// How the fleet is run. The default is a normal day.
struct Settings {
  // Without pools every server takes every request. With pools, of the servers that work the first
  // `urgent_servers` take urgent requests and the last `standard_servers` take standard ones. Next
  // to those come the `flexible_servers`; if there are none, standard servers take flexible work
  // too. The servers left in between take nothing.
  bool pooled = false;
  int urgent_servers = 0;
  int standard_servers = 0;
  int flexible_servers = 0;
  // A server that takes several kinds follows the clock of the most urgent one. Ebb never slows the
  // urgent servers, but other controllers may want to.
  double urgent_clock = 1.0;
  double standard_clock = 1.0;
  double flexible_clock = 1.0;
  double draining_clock = 1.0;  // For servers that only finish what they had started.
  int sleeping_servers = 0;     // How many of the unused servers may sleep.

  // Flexible requests to start per second. The others wait in a line. Negative means all of them.
  double flexible_per_second = -1.0;

  bool operator==(const Settings&) const = default;
};

// Neighbouring servers, counting only those that work.
struct Range {
  std::size_t first = 0;
  std::size_t count = 0;

  bool contains(std::size_t i) const { return i >= first && i < first + count; }
};

// The servers that take requests of this priority.
Range pool(const Settings& settings, std::size_t servers, Priority priority);

// The same settings for a fleet that now has this many working servers. Pools give up servers only
// if there are not enough unused ones, flexible work first and urgent work last.
Settings fit(const Settings& settings, int servers);

// What the settings mean for one server.
struct Duty {
  std::array<bool, kPriorities> takes{};  // Which requests it is given.
  double clock = 1.0;
  bool sleeps = false;  // As soon as it has finished its work.
};

// The duty of every server that works. `resting` says which of them sleep or are about to. Those
// are the first to stay asleep, so that no server wakes up only for another one to lie down.
// Throws std::invalid_argument if the pools do not fit.
std::vector<Duty> duties(const Settings& settings, const std::vector<bool>& resting);

// Work that has arrived since the start, for one priority. Prompt tokens are known on arrival,
// answer tokens only once a request is finished.
struct Totals {
  std::uint64_t requests = 0;
  std::uint64_t prompt_tokens = 0;
  std::uint64_t finished = 0;
  std::uint64_t finished_answer_tokens = 0;
};

// Everything the controller gets to see. All of it can be measured in a real data center.
struct Observation {
  double now = 0;         // In seconds, from any fixed moment.
  double seconds = 1;     // Since the last observation.
  double watts = 0;       // Average power in that time.
  int working = 0;        // Servers that are not broken.
  int asleep = 0;         // Those of them that sleep.
  std::int64_t held = 0;  // Flexible requests waiting in line.
  Settings settings;      // How the fleet runs now.
  std::array<Totals, kPriorities> totals{};
  std::array<Totals, kPriorities> sent{};  // Requests that another site answers instead.
};

}  // namespace ebb
