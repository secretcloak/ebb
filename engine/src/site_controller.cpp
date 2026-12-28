#include "ebb/site_controller.hpp"

#include <algorithm>
#include <array>

namespace ebb {
namespace {

// Below 400 watts a GPU loses more speed than power, so then it is better to stop some jobs.
constexpr std::array<double, 4> kCaps = {700, 600, 500, 400};

// Giving power back needs a little more room than keeping it, or the level would go up and down.
constexpr double kRoom = 0.1;

}  // namespace

SiteController::SiteController(const SiteControllerConfig& config, const SiteConfig& site)
    : config_(config), serving_(config.serving, site.fleet) {
  const std::size_t jobs = site.training.size();
  const auto add = [&](double cap, std::size_t stopped) {
    Level level;
    for (std::size_t i = 0; i < jobs; ++i) {
      const TrainingJobConfig& job = site.training[i];
      const bool pause = i >= jobs - stopped;
      level.orders.push_back({cap, pause});
      level.watts +=
          job.servers * (pause ? job.hardware.holding_watts : job.hardware.watts(cap));
    }
    levels_.push_back(std::move(level));
  };
  add(kCaps.front(), 0);
  if (jobs == 0) return;
  for (std::size_t i = 1; i < kCaps.size(); ++i) add(kCaps[i], 0);
  for (std::size_t stopped = 1; stopped <= jobs; ++stopped) add(kCaps.back(), stopped);
  for (const TrainingJobConfig& job : site.training) {
    longest_step_ = std::max(longest_step_, job.step_seconds / job.hardware.speed(kCaps.back()));
  }
}

void SiteController::start_event(double now, double watts, double seconds) {
  target_ = watts;
  tight_until_ = now;
  serving_.start_event(now, watts, seconds);
}

std::size_t SiteController::gentlest(const Observation& seen, double effort) const {
  for (std::size_t i = 0; i + 1 < levels_.size(); ++i) {
    if (serving_.effort_within(target_ - levels_[i].watts, seen.asleep) <= effort) return i;
  }
  return levels_.size() - 1;
}

void SiteController::choose_level(const Observation& seen) {
  const std::size_t before = level_;
  const std::size_t needed = gentlest(seen, config_.most_serving_effort);
  if (needed > level_) {
    level_ = needed;
  } else if (level_ > 0) {
    const std::size_t roomy = gentlest(seen, config_.most_serving_effort - kRoom);
    if (roomy >= level_) {
      tight_until_ = seen.now + config_.ease_seconds;
    } else if (seen.now >= tight_until_) {
      level_ = roomy;
    }
  }
  if (level_ != before) {
    obeyed_at_ = seen.now + longest_step_ + 2 * config_.serving.period_seconds;
    tight_until_ = seen.now + config_.ease_seconds;
  }
}

SiteOrders SiteController::step(const SiteObservation& seen) {
  const Observation& serving = seen.serving;
  if (phase() == Phase::kEvent && levels_.size() > 1) {
    choose_level(serving);
    double training = levels_[level_].watts;
    // Jobs that do not do what they were told have to be made up for. That a job draws less for a
    // moment, because it saves, gives nobody else more power: it will be back in seconds.
    if (serving.now > obeyed_at_) training = std::max(training, seen.training_watts);
    serving_.set_target(target_ - training);
  }
  SiteOrders orders;
  orders.serving = serving_.step(serving);
  if (phase() != Phase::kEvent) level_ = 0;
  orders.training = levels_[level_].orders;
  return orders;
}

}  // namespace ebb
