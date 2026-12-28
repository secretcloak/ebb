#include "ebb/site_controller.hpp"

#include <algorithm>
#include <array>
#include <cmath>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

// Below 400 watts a GPU loses more speed than power, so then it is better to stop some jobs.
constexpr std::array<double, 4> kCaps = {700, 600, 500, 400};

// Giving power back needs a little more room than keeping it, or the level would go up and down.
constexpr double kRoom = 0.1;

// The power of the building is compared with the expected one over about this long.
constexpr double kLearnSeconds = 600;

// Cooling the water down goes at full speed if this share of the earlier peak is free, and never
// slower than a tenth of that.
constexpr double kFreeShare = 0.03;
constexpr double kSlowest = 0.1;

// If the battery can help for this long, the machines need not make up for cooling that is late.
constexpr double kBridgeSeconds = 600;

// Shares of the target or the earlier peak at which the battery helps, and up to which it charges.
constexpr double kCoverAbove = 0.998;
constexpr double kChargeBelow = 0.97;

// The weight of the newest value in an average over about `seconds`.
double weight(double period, double seconds) { return std::min(1.0, period / seconds); }

double machines_watts(const SiteObservation& seen) {
  double watts = seen.serving.watts;
  for (const TrainingSeen& job : seen.training) watts += job.watts;
  return watts;
}

}  // namespace

SiteController::SiteController(const SiteControllerConfig& config, const SiteConfig& site)
    : config_(config), serving_(config.serving, site.fleet) {
  if (site.building) building_ = building_of(site);
  battery_ = site.battery;
  const std::size_t jobs = site.training.size();
  const auto add = [&](double lowest, std::size_t stopped) {
    Level level;
    for (std::size_t i = 0; i < jobs; ++i) {
      const TrainingJobConfig& job = site.training[i];
      const bool pause = i >= jobs - stopped;
      const double cap =
          job.can_slow ? std::min(lowest, job.hardware.full_cap) : job.hardware.full_cap;
      level.orders.push_back({cap, pause});
      level.watts.push_back(job.servers *
                            (pause ? job.hardware.holding_watts : job.hardware.watts(cap)));
    }
    levels_.push_back(std::move(level));
  };
  add(kCaps.front(), 0);
  if (jobs == 0) return;
  for (std::size_t i = 1; i < kCaps.size(); ++i) add(kCaps[i], 0);
  for (std::size_t stopped = 1; stopped <= jobs; ++stopped) add(kCaps.back(), stopped);
  for (const TrainingJobConfig& job : site.training) {
    const double cap = std::min(kCaps.back(), job.hardware.full_cap);
    longest_step_ = std::max(longest_step_, job.step_seconds / job.hardware.speed(cap));
  }
}

void SiteController::start_event(double now, double watts, double seconds) {
  target_ = watts;
  tight_until_ = now;
  serving_.start_event(now, watts, seconds);
}

double SiteController::shortfall_watts() const {
  const double machines = serving_.shortfall_watts();
  if (!building_ || machines == 0) return machines;
  const double more =
      Building::steady(*building_, 1).total() - Building::steady(*building_, 0).total();
  return machines * (1 + building_scale_ * more);
}

void SiteController::learn(const SiteObservation& seen) {
  const double machines = machines_watts(seen);
  const double expected = Building::steady(*building_, machines).total();
  const double period = seen.serving.seconds;
  building_scale_ +=
      weight(period, kLearnSeconds) * (seen.building.total() / expected - building_scale_);
}

double SiteController::machines_within_target(const SiteObservation& seen) const {
  const double battery = battery_ ? battery_->own_share * battery_->most_watts : 0;
  const double target = target_ - battery;
  if (!building_) return target;
  const double idle = building_scale_ * Building::steady(*building_, 0).total();
  const double each = building_scale_ * Building::steady(*building_, 1).total() - idle;
  const double lasting = (target - idle) / (1 + each);
  const double bridge =
      battery_ ? std::min(battery_->most_watts, seen.battery.left_joules / kBridgeSeconds) : 0;
  // Losses follow the machines at once, but cooling is still what it is.
  const double losses = building_scale_ * building_->fixed_loss * building_->rated_watts;
  const double at_once = (target + bridge - seen.building.cooling - losses) /
                         (1 + building_scale_ * building_->loss_share);
  return std::max(0.0, std::min(lasting, at_once));
}

BatteryOrder SiteController::use_battery(const SiteObservation& seen) const {
  BatteryOrder order;
  if (phase() == Phase::kEvent) {
    order.cover_above = kCoverAbove * target_;
    if (!seen.battery.full) order.charge_below = kChargeBelow * target_;
  } else if (phase() == Phase::kNormal && warmer_ == 0 && !seen.battery.full) {
    order.charge_below = kChargeBelow * ceiling_;
  }
  return order;
}

double SiteController::watts_at(const Level& level, const SiteObservation& seen) const {
  double watts = 0;
  for (std::size_t i = 0; i < level.watts.size(); ++i) {
    const TrainingSeen& job = seen.training[i];
    // Jobs that do not do what they were told have to be made up for. That a job draws less for a
    // moment, because it saves, gives nobody else more power: it will be back in seconds.
    const bool too_much = seen.serving.now > obeyed_at_ && job.watts > levels_[level_].watts[i];
    watts += !job.listens ? job.watts
             : too_much   ? std::max(job.watts, level.watts[i])
                          : level.watts[i];
  }
  return watts;
}

std::size_t SiteController::gentlest(const SiteObservation& seen, double effort) const {
  for (std::size_t i = 0; i + 1 < levels_.size(); ++i) {
    const double left = machines_target_ - watts_at(levels_[i], seen);
    if (serving_.effort_within(left, seen.serving.asleep) <= effort) return i;
  }
  return levels_.size() - 1;
}

void SiteController::choose_level(const SiteObservation& seen) {
  const double now = seen.serving.now;
  const std::size_t before = level_;
  const std::size_t needed = gentlest(seen, config_.most_serving_effort);
  if (needed > level_) {
    level_ = needed;
  } else if (level_ > 0) {
    const std::size_t roomy = gentlest(seen, config_.most_serving_effort - kRoom);
    if (roomy >= level_) {
      tight_until_ = now + config_.ease_seconds;
    } else if (now >= tight_until_) {
      level_ = roomy;
    }
  }
  if (level_ != before) {
    obeyed_at_ = now + longest_step_ + 2 * config_.serving.period_seconds;
    tight_until_ = now + config_.ease_seconds;
  }
}

SiteOrders SiteController::step(const SiteObservation& seen) {
  if (seen.training.size() != levels_[0].watts.size()) {
    throw std::invalid_argument("site controller: another number of training jobs");
  }
  if (phase() == Phase::kEvent) {
    machines_target_ = machines_within_target(seen);
    if (levels_.size() > 1) choose_level(seen);
    serving_.set_target(machines_target_ - watts_at(levels_[level_], seen));
  } else if (building_ && phase() == Phase::kNormal && warmer_ == 0) {
    learn(seen);
  }
  SiteOrders orders;
  orders.serving = serving_.step(seen.serving);
  if (phase() != Phase::kEvent) level_ = 0;
  const double period = seen.serving.seconds;
  const double watts = machines_watts(seen) + seen.building.total();
  minute_watts_ += (minute_watts_ > 0 ? weight(period, 60) : 1.0) * (watts - minute_watts_);
  if (building_ && phase() == Phase::kEvent) {
    warmer_ = building_->most_warmer_kelvin;
  } else if (phase() == Phase::kNormal && warmer_ > 0) {
    // Cooling the water down again takes extra power, so it waits for the held work to be done.
    const double free = (ceiling_ - minute_watts_) / (kFreeShare * ceiling_);
    const double speed = building_->most_warmer_kelvin / config_.cool_down_seconds;
    warmer_ = std::max(0.0, warmer_ - speed * std::clamp(free, kSlowest, 1.0) * period);
  } else if (phase() == Phase::kNormal) {
    ceiling_ =
        std::max(minute_watts_, ceiling_ + weight(period, 3600) * (minute_watts_ - ceiling_));
  }
  orders.warmer_kelvin = warmer_;
  if (battery_) orders.battery = use_battery(seen);
  orders.training = levels_[level_].orders;
  return orders;
}

std::vector<double> SiteController::save() const {
  std::vector<double> saved = serving_.save();
  saved.insert(saved.end(), {static_cast<double>(level_), target_, obeyed_at_, tight_until_,
                             warmer_, building_scale_, minute_watts_, ceiling_});
  return saved;
}

void SiteController::restore(const std::vector<double>& saved, double shift) {
  constexpr std::ptrdiff_t kOwn = 8;
  if (saved.size() <= kOwn) throw std::invalid_argument("site controller: too little was saved");
  const auto own = saved.end() - kOwn;
  if (!std::all_of(own, saved.end(), [](double number) { return std::isfinite(number); }) ||
      own[0] < 0 || own[0] >= static_cast<double>(levels_.size())) {
    throw std::invalid_argument("site controller: another site saved this");
  }
  serving_.restore({saved.begin(), own}, shift);
  level_ = static_cast<std::size_t>(own[0]);
  target_ = own[1];
  obeyed_at_ = own[2] + shift;
  tight_until_ = own[3] + shift;
  warmer_ = own[4];
  building_scale_ = own[5];
  minute_watts_ = own[6];
  ceiling_ = own[7];
}

}  // namespace ebb
