#include "ebb/site.hpp"

#include <stdexcept>
#include <utility>

namespace ebb {

Site::Site(const SiteConfig& config, std::shared_ptr<const Replay> replay, std::int64_t start)
    : fleet_(config.fleet, std::move(replay), start) {
  // Jobs do not all save at the same time.
  double share = 0;
  for (const TrainingJobConfig& job : config.training) {
    training_.emplace_back(job, share * job.save_every);
    share += 1.0 / static_cast<double>(config.training.size());
  }
}

SitePower Site::advance(double seconds) {
  SitePower power;
  power.serving = fleet_.advance(seconds);
  for (TrainingJob& job : training_) {
    power.training.push_back(job.advance(seconds) / seconds);
  }
  return power;
}

SiteObservation Site::observe(double seconds, const SitePower& power) const {
  SiteObservation seen;
  seen.serving = fleet_.observe(seconds, power.serving);
  for (const double watts : power.training) seen.training.push_back({watts, true});
  return seen;
}

void Site::apply(const SiteOrders& orders) {
  if (orders.training.size() != training_.size()) {
    throw std::invalid_argument("site: every training job needs an order");
  }
  if (orders.serving) fleet_.apply(*orders.serving);
  for (std::size_t i = 0; i < training_.size(); ++i) training_[i].obey(orders.training[i]);
}

}  // namespace ebb
