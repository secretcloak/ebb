#include "ebb/battery.hpp"

#include <algorithm>
#include <stdexcept>

namespace ebb {

Battery::Battery(const BatteryConfig& config)
    : config_(config), stored_(config.highest_share * config.capacity_joules) {
  if (!(config.most_watts > 0) || !(config.capacity_joules > 0)) {
    throw std::invalid_argument("battery: it needs some power and some energy");
  }
  if (!(config.lowest_share >= 0) || !(config.lowest_share < config.highest_share) ||
      !(config.highest_share <= 1) || !(config.one_way_share > 0) || !(config.one_way_share <= 1) ||
      !(config.own_share >= 0) || !(config.charging_share > 0) || !(config.charging_share <= 1)) {
    throw std::invalid_argument("battery: a share does not make sense");
  }
}

double Battery::left_joules() const {
  return std::max(0.0, stored_ - config_.lowest_share * config_.capacity_joules) *
         config_.one_way_share;
}

bool Battery::full() const {
  return stored_ >= 0.999 * config_.highest_share * config_.capacity_joules;
}

double Battery::advance(double seconds, double others) {
  const double own = config_.own_share * config_.most_watts;
  const double site = others + own;
  if (site > order_.cover_above) {
    const double given =
        std::min({site - order_.cover_above, config_.most_watts, left_joules() / seconds});
    stored_ -= given * seconds / config_.one_way_share;
    return own - given;
  }
  const double room = config_.highest_share * config_.capacity_joules - stored_;
  const double taken =
      std::max(0.0, std::min({order_.charge_below - site, order_.cover_above - site,
                              config_.charging_share * config_.most_watts,
                              room / config_.one_way_share / seconds}));
  stored_ += taken * seconds * config_.one_way_share;
  return own + taken;
}

}  // namespace ebb
