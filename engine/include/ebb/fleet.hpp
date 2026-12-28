// A data center full of simulated servers, fed with recorded traffic.
#pragma once

#include <array>
#include <cstdint>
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

  double now() const { return static_cast<double>(ticks_) * kTick; }
  const std::vector<Server>& servers() const { return servers_; }
  const ServiceQuality& quality(Priority priority) const {
    return quality_[static_cast<std::size_t>(priority)];
  }
  void clear_quality() { quality_ = {}; }

  // Requests that have arrived and are not finished.
  std::int64_t unfinished() const { return unfinished_; }

 private:
  // New requests are handed out every tenth of a second, on what the servers look like then.
  static constexpr double kTick = 0.1;

  std::size_t choose_server();
  void tick();

  std::vector<Server> servers_;
  Playback playback_;
  Random random_;
  std::int64_t ticks_ = 0;
  std::int64_t unfinished_ = 0;
  double joules_ = 0;
  std::array<ServiceQuality, kPriorities> quality_{};
  std::vector<Request> arrivals_;
  std::vector<Completion> done_;
};

}  // namespace ebb
