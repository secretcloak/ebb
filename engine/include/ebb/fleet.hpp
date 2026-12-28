// A data center full of simulated servers, fed with recorded traffic.
#pragma once

#include <array>
#include <cstdint>
#include <deque>
#include <memory>
#include <vector>

#include "ebb/hardware.hpp"
#include "ebb/histogram.hpp"
#include "ebb/random.hpp"
#include "ebb/replay.hpp"
#include "ebb/server.hpp"

namespace ebb {

struct FleetConfig {
  int servers = 250;  // 1,000 GPUs.
  Hardware hardware;
  ServingLimits limits;
  double traffic_scale = 10.0;
  std::uint64_t seed = 1;
};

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
  double standard_clock = 1.0;
  double flexible_clock = 1.0;
  double draining_clock = 1.0;  // For servers that only finish what they had started.
  int sleeping_servers = 0;     // How many of the unused servers may sleep.

  // Flexible requests to start per second. The others wait in a line. Negative means all of them.
  double flexible_per_second = -1.0;
};

// What happened to the requests of one priority since the numbers were last cleared.
struct ServiceQuality {
  std::uint64_t arrived = 0;
  std::uint64_t answered_tokens = 0;
  Histogram first_token;  // Seconds from arrival to the first token of the answer.
  Histogram total;        // Seconds from arrival to the last one.
};

// A copy of a fleet is a full, independent twin: it receives exactly the same requests from then
// on, so it shows what would have happened otherwise.
class Fleet {
 public:
  // Starts at `start`, in Unix time, with all servers awake and no work.
  Fleet(const FleetConfig& config, std::shared_ptr<const Replay> replay, std::int64_t start);

  // Runs for `seconds`, a multiple of 0.1, and returns the average power in watts.
  double advance(double seconds);

  void apply(const Settings& settings);
  const Settings& settings() const { return settings_; }

  // Breaks `count` servers, starting at number `first`. Their requests start again elsewhere. At
  // least two servers must be left. The pools stay as they are if enough unused servers are left to
  // fill them, and shrink otherwise.
  void break_servers(int first, int count);

  // Restarts every broken server.
  void repair();

  // Servers that are not broken.
  int working() const { return static_cast<int>(working_.size()); }

  double now() const { return static_cast<double>(ticks_) * kTick; }
  const std::vector<Server>& servers() const { return servers_; }
  const ServiceQuality& quality(Priority priority) const {
    return quality_[static_cast<std::size_t>(priority)];
  }
  void clear_quality() { quality_ = {}; }

  // Requests that have arrived and are not finished.
  std::int64_t unfinished() const { return unfinished_; }

  // Flexible requests waiting in line, and how long the first of them has waited, in seconds.
  std::int64_t held() const { return static_cast<std::int64_t>(held_.size()); }
  double longest_hold() const { return held_.empty() ? 0.0 : now() - held_.front().arrival; }

  // Work that has arrived since the start, by priority. Prompt tokens are known on arrival, answer
  // tokens only once a request is finished.
  struct Totals {
    std::uint64_t requests = 0;
    std::uint64_t prompt_tokens = 0;
    std::uint64_t finished = 0;
    std::uint64_t finished_answer_tokens = 0;
  };
  const Totals& totals(Priority priority) const {
    return totals_[static_cast<std::size_t>(priority)];
  }

  int asleep() const;

 private:
  // New requests are handed out every tenth of a second, on what the servers look like then.
  static constexpr double kTick = 0.1;

  // Positions in `working_`.
  struct Range {
    std::size_t first = 0;
    std::size_t count = 0;
  };
  Range pool(Priority priority) const;
  std::vector<bool> choose_sleepers() const;
  void place(const Request& request);
  void tick();
  void list_working();

  std::vector<Server> servers_;
  std::vector<std::size_t> working_;  // Numbers of the servers that are not broken.
  Playback playback_;
  Random random_;
  std::int64_t ticks_ = 0;
  std::int64_t unfinished_ = 0;
  double joules_ = 0;
  std::array<ServiceQuality, kPriorities> quality_{};
  std::array<Totals, kPriorities> totals_{};
  Settings settings_;
  std::deque<Request> held_;
  double release_credit_ = 0;
  std::vector<Request> arrivals_;
  std::vector<Completion> done_;
};

}  // namespace ebb
