#include "ebb/site.hpp"

#include <stdexcept>
#include <utility>

namespace ebb {

BuildingConfig building_of(const SiteConfig& config) {
  BuildingConfig building = config.building.value();
  if (building.rated_watts > 0) return building;
  building.rated_watts = config.fleet.servers * config.fleet.hardware.answering_high_watts;
  for (const TrainingJobConfig& job : config.training) {
    building.rated_watts += job.servers * job.hardware.training_watts;
  }
  return building;
}

Site::Site(const SiteConfig& config, std::shared_ptr<const Replay> replay, std::int64_t start)
    : fleet_(config.fleet, std::move(replay), start) {
  // Jobs do not all save at the same time.
  double share = 0;
  for (const TrainingJobConfig& job : config.training) {
    training_.emplace_back(job, share * job.save_every);
    share += 1.0 / static_cast<double>(config.training.size());
  }
  if (config.building) building_.emplace(building_of(config));
  if (config.battery) battery_.emplace(*config.battery);
}

SitePower Site::advance(double seconds) {
  SitePower power;
  power.serving = fleet_.advance(seconds);
  for (TrainingJob& job : training_) {
    power.training.push_back(job.advance(seconds) / seconds);
  }
  if (building_) power.building = building_->advance(seconds, power.machines());
  if (battery_) power.battery = battery_->advance(seconds, power.total());
  return power;
}

SiteObservation Site::observe(double seconds, const SitePower& power) const {
  SiteObservation seen;
  seen.serving = fleet_.observe(seconds, power.serving);
  for (const double watts : power.training) seen.training.push_back({watts, true});
  seen.building = power.building;
  if (battery_) seen.battery = {power.battery, battery_->left_joules(), battery_->full()};
  return seen;
}

void Site::apply(const SiteOrders& orders) {
  if (orders.training.size() != training_.size()) {
    throw std::invalid_argument("site: every training job needs an order");
  }
  if (orders.serving) fleet_.apply(*orders.serving);
  for (std::size_t i = 0; i < training_.size(); ++i) training_[i].obey(orders.training[i]);
  if (building_) building_->allow_warmer(orders.warmer_kelvin);
  if (battery_) battery_->obey(orders.battery);
}

}  // namespace ebb
