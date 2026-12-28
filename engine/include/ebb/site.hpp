// A whole data center: the fleet that answers requests, and the training jobs next to it.
#pragma once

#include <cstdint>
#include <memory>
#include <numeric>
#include <optional>
#include <vector>

#include "ebb/fleet.hpp"
#include "ebb/replay.hpp"
#include "ebb/settings.hpp"
#include "ebb/training.hpp"

namespace ebb {

struct SiteConfig {
  FleetConfig fleet;
  std::vector<TrainingJobConfig> training;  // The most important job first.
};

// Average power, in watts.
struct SitePower {
  double serving = 0;
  std::vector<double> training;  // Of each job.

  double total() const { return std::accumulate(training.begin(), training.end(), serving); }
};

struct TrainingSeen {
  double watts = 0;
  bool listens = true;  // False if the job does not run, or does not do what it is told.
};

// Everything the controller of a site gets to see.
struct SiteObservation {
  Observation serving;  // Its power is that of the servers that answer requests.
  std::vector<TrainingSeen> training;
};

// What the controller wants to change.
struct SiteOrders {
  std::optional<Settings> serving;      // Nothing if the fleet may stay as it is.
  std::vector<TrainingOrder> training;  // One for each job.
};

// Like a fleet, a copy of a site is an independent twin.
class Site {
 public:
  Site(const SiteConfig& config, std::shared_ptr<const Replay> replay, std::int64_t start);

  // Runs for `seconds`, a multiple of 0.1.
  SitePower advance(double seconds);

  void apply(const SiteOrders& orders);

  Fleet& fleet() { return fleet_; }
  const Fleet& fleet() const { return fleet_; }
  std::vector<TrainingJob>& training() { return training_; }
  const std::vector<TrainingJob>& training() const { return training_; }
  double now() const { return fleet_.now(); }

  // What a controller gets to see, given the average power in the last `seconds`.
  SiteObservation observe(double seconds, const SitePower& power) const;

 private:
  Fleet fleet_;
  std::vector<TrainingJob> training_;
};

}  // namespace ebb
