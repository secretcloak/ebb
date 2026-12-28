// A data center full of simulated servers, fed with recorded traffic.
#pragma once

#include <array>
#include <cstdint>
#include <deque>
#include <memory>
#include <span>
#include <utility>
#include <vector>

#include "ebb/hardware.hpp"
#include "ebb/histogram.hpp"
#include "ebb/random.hpp"
#include "ebb/replay.hpp"
#include "ebb/server.hpp"
#include "ebb/settings.hpp"

namespace ebb {

struct FleetConfig {
  int servers = 250;  // 1,000 GPUs.
  Hardware hardware;
  ServingLimits limits;
  double traffic_scale = 10.0;
  std::uint64_t seed = 1;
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

  // From now on, this share of the new requests of each priority is not answered here.
  // `take_leaving` returns them. Requests that are already here stay.
  void send_away(const std::array<double, kPriorities>& shares) { away_ = shares; }
  std::vector<Request> take_leaving() { return std::exchange(leaving_, {}); }

  // Answers requests that arrived somewhere else, `delay` seconds after they did, or as soon as
  // possible. The way here counts as waiting time.
  void receive(std::span<const Request> requests, double delay);

  // Everything that has arrived here first, also what was sent away.
  const std::array<Totals, kPriorities>& offered() const { return offered_; }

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

  const Totals& totals(Priority priority) const {
    return totals_[static_cast<std::size_t>(priority)];
  }

  int asleep() const;

  // What a controller gets to see, given the average power in the last `seconds`.
  Observation observe(double seconds, double watts) const;

 private:
  // New requests are handed out every tenth of a second, on what the servers look like then.
  static constexpr double kTick = 0.1;

  void place(const Request& request);
  void tick();
  void list_working();

  std::vector<Server> servers_;
  std::vector<std::size_t> working_;  // Numbers of the servers that are not broken.
  Playback playback_;
  Random random_;
  Random choice_;  // Of the requests that are sent away.
  std::int64_t ticks_ = 0;
  std::int64_t unfinished_ = 0;
  double joules_ = 0;
  std::array<ServiceQuality, kPriorities> quality_{};
  std::array<Totals, kPriorities> totals_{};
  Settings settings_;
  std::deque<Request> held_;
  std::array<double, kPriorities> away_{};
  std::array<Totals, kPriorities> offered_{};
  std::array<Totals, kPriorities> sent_{};
  std::vector<Request> leaving_;
  std::deque<Request> coming_;  // From elsewhere, the first one first.
  double way_ = 0;              // How long they take to get here.
  double release_credit_ = 0;
  std::vector<Request> arrivals_;
  std::vector<Completion> done_;
};

}  // namespace ebb
