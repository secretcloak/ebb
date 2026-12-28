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

}  // namespace

SiteController::SiteController(const SiteControllerConfig& config, const SiteConfig& site)
    : config_(config), serving_(config.serving, site.fleet) {
  const std::size_t jobs = site.training.size();
  const auto add = [&](double lowest, std::size_t stopped) {
    Level level;
    for (std::size_t i = 0; i < jobs; ++i) {
      const TrainingJobConfig& job = site.training[i];
      const bool pause = i >= jobs - stopped;
      const double cap = job.can_slow ? std::min(lowest, job.hardware.full_cap)
                                      : job.hardware.full_cap;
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
    const double left = target_ - watts_at(levels_[i], seen);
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
  if (phase() == Phase::kEvent && levels_.size() > 1) {
    choose_level(seen);
    serving_.set_target(target_ - watts_at(levels_[level_], seen));
  }
  SiteOrders orders;
  orders.serving = serving_.step(seen.serving);
  if (phase() != Phase::kEvent) level_ = 0;
  orders.training = levels_[level_].orders;
  return orders;
}

std::vector<double> SiteController::save() const {
  std::vector<double> saved = serving_.save();
  saved.insert(saved.end(), {static_cast<double>(level_), target_, obeyed_at_, tight_until_});
  return saved;
}

void SiteController::restore(const std::vector<double>& saved, double shift) {
  constexpr std::ptrdiff_t kOwn = 4;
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
}

}  // namespace ebb
