// A whole data center: the fleet that answers requests, the training jobs next to it, and the
// building around them.
#pragma once

#include <cstdint>
#include <memory>
#include <numeric>
#include <optional>
#include <vector>

#include "ebb/battery.hpp"
#include "ebb/building.hpp"
#include "ebb/fleet.hpp"
#include "ebb/replay.hpp"
#include "ebb/settings.hpp"
#include "ebb/training.hpp"

namespace ebb {

struct SiteConfig {
  FleetConfig fleet;
  std::vector<TrainingJobConfig> training;  // The most important job first.
  std::optional<BuildingConfig> building;   // Without it, only the machines count.
  std::optional<BatteryConfig> battery;
};

// The building of a site, with its rated power filled in. Only for sites that have one.
BuildingConfig building_of(const SiteConfig& config);

// Average power, in watts.
struct SitePower {
  double serving = 0;
  std::vector<double> training;  // Of each job.
  BuildingPower building{};

  double machines() const { return std::accumulate(training.begin(), training.end(), serving); }
  double battery = 0;  // Less than zero while the battery helps.

  double total() const { return machines() + building.total() + battery; }
};

struct TrainingSeen {
  double watts = 0;
  bool listens = true;  // False if the job does not run, or does not do what it is told.
};

struct BatterySeen {
  double watts = 0;        // What it adds to the power of the site.
  double left_joules = 0;  // Zero without a battery, or if it does not listen.
  bool full = true;
};

// Everything the controller of a site gets to see.
struct SiteObservation {
  Observation serving;  // Its power is that of the servers that answer requests.
  std::vector<TrainingSeen> training;
  BuildingPower building{};
  BatterySeen battery{};
};

// What the controller wants to change.
struct SiteOrders {
  std::optional<Settings> serving;      // Nothing if the fleet may stay as it is.
  std::vector<TrainingOrder> training;  // One for each job.
  double warmer_kelvin = 0;             // How much warmer than usual the cooling water may get.
  BatteryOrder battery{};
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
  std::optional<Building>& building() { return building_; }
  const std::optional<Building>& building() const { return building_; }
  std::optional<Battery>& battery() { return battery_; }
  const std::optional<Battery>& battery() const { return battery_; }
  double now() const { return fleet_.now(); }

  // What a controller gets to see, given the average power in the last `seconds`.
  SiteObservation observe(double seconds, const SitePower& power) const;

 private:
  Fleet fleet_;
  std::vector<TrainingJob> training_;
  std::optional<Building> building_;
  std::optional<Battery> battery_;
};

}  // namespace ebb
