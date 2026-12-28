#include "ebb/site_controller.hpp"

#include <algorithm>
#include <array>
#include <chrono>
#include <cmath>
#include <future>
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

// The battery gives less and less if it would otherwise be empty within this time.
constexpr double kTakeOverSeconds = 30;

#ifdef __EMSCRIPTEN__
constexpr bool kThreads = false;
#else
constexpr bool kThreads = true;
#endif

// Shares of the target or the earlier peak at which the battery helps, and up to which it charges.
constexpr double kCoverAbove = 0.998;
constexpr double kChargeBelow = 0.97;

// The power limit of training GPUs goes in steps of this many watts, and up only by more than one,
// so that it does not change every second.
constexpr double kCapStep = 5;
constexpr double kCapRoom = 10;

// A course is as good as the best one if it misses the target by no more than this share of it.
constexpr double kUnnoticed = 0.002;

// The weight of the newest value in an average over about `seconds`.
double weight(double period, double seconds) { return std::min(1.0, period / seconds); }

// With a plan, waiting flexible requests are something else than slower standard ones.
ControllerConfig serving_settings(const SiteControllerConfig& config) {
  ControllerConfig serving = config.serving;
  if (config.plan_ahead) serving.limits.standard_from = std::max(1.0, serving.limits.standard_from);
  return serving;
}

double machines_watts(const SiteObservation& seen) {
  double watts = seen.serving.watts;
  for (const TrainingSeen& job : seen.training) watts += job.watts;
  return watts;
}

}  // namespace

SiteController::SiteController(const SiteControllerConfig& config, const SiteConfig& site)
    : config_(config),
      serving_(serving_settings(config), site.fleet),
      planner_(site),
      jobs_(site.training),
      cap_(kCaps.front()),
      told_(site.training.size()) {
  if (site.building) {
    building_ = building_of(site);
    water_.emplace(*building_);
  }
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
  plan_again_at_ = now;
  course_ = {};
  coming_counts_ = false;
  event_end_ = now + seconds;
  serving_.start_event(now, watts, seconds);
}

void SiteController::change_target(double watts) {
  // The fast part follows small changes without a new plan.
  if (std::abs(watts - target_) > kUnnoticed * target_) {
    plan_again_at_ = seen_.serving.now;
    coming_counts_ = false;
  }
  target_ = watts;
}

std::vector<Bid> SiteController::bids(int count) const {
  if (phase() != Phase::kEvent || seen_.serving.working == 0) return {};
  // In the first minute the servers are still awake, but that says nothing about the others.
  Outlook ahead = outlook(true);
  double most = ahead.serving.front().watts[0];
  for (std::size_t j = 0; j < jobs_.size(); ++j) {
    most += seen_.training[j].listens
                ? jobs_[j].servers * jobs_[j].hardware.watts(jobs_[j].hardware.full_cap)
                : seen_.training[j].watts;
  }
  if (building_) most += building_scale_ * Building::steady(*building_, most).total();
  const auto at = [&](double watts) {
    ahead.target = watts;
    return planner_.plan(ahead);
  };
  const auto kept = [](const Course& course, double watts) {
    return course.found && course.shortfall <= kUnnoticed * watts;
  };
  double low = 0;  // Not possible.
  double least = most;
  while (least - low > kUnnoticed * most) {
    const double middle = (low + least) / 2;
    (kept(at(middle), middle) ? least : low) = middle;
  }
  std::vector<Bid> out;
  for (int i = 0; i < count; ++i) {
    const double watts = most - (most - least) * i / (count - 1);
    const Course course = at(watts);
    if (kept(course, watts)) out.push_back({watts, course.postponed});
  }
  return out;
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
  // Whatever the plan says, an empty battery gives nothing. Before that the machines take over.
  const double left_seconds =
      std::clamp(event_end_ - seen.serving.now, seen.serving.seconds, kTakeOverSeconds);
  const double planned = std::min(course_.battery_watts, seen.battery.left_joules / left_seconds);
  // Losses follow the machines at once, but cooling is still what it is.
  const double losses = building_scale_ * building_->fixed_loss * building_->rated_watts;
  const double at_once = (target + (config_.plan_ahead ? std::max(planned, bridge) : bridge) -
                          seen.building.cooling - losses) /
                         (1 + building_scale_ * building_->loss_share);
  // The plan has made sure of the time after this moment.
  return std::max(0.0, std::min(config_.plan_ahead ? course_.machines : lasting, at_once));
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

void SiteController::expect_traffic(double now, std::vector<double> minutes) {
  if (!std::all_of(minutes.begin(), minutes.end(),
                   [](double work) { return std::isfinite(work) && work >= 0; })) {
    throw std::invalid_argument("site controller: traffic cannot be less than zero");
  }
  traffic_ = std::move(minutes);
  traffic_from_ = now;
}

double SiteController::traffic_at(double time) const {
  if (traffic_.empty()) return 1;
  const double minute =
      std::clamp((time - traffic_from_) / 60 - 0.5, 0.0, static_cast<double>(traffic_.size() - 1));
  const auto before = static_cast<std::size_t>(minute);
  const std::size_t after = std::min(before + 1, traffic_.size() - 1);
  const double part = minute - static_cast<double>(before);
  return (1 - part) * traffic_[before] + part * traffic_[after];
}

Outlook SiteController::outlook(bool settled) const {
  const SiteObservation& seen = seen_;
  Outlook outlook;
  outlook.seconds = event_end_ - seen.serving.now;
  outlook.target = target_;
  const Steps steps(outlook.seconds);
  const double traffic = traffic_at(seen.serving.now);
  for (std::size_t k = 0; k < steps.count; ++k) {
    const double time = seen.serving.now + (static_cast<double>(k) + 0.5) * steps.seconds;
    const double busier = traffic > 0 ? traffic_at(time) / traffic : 1;
    // By then all servers without work will be asleep.
    const int asleep = k < 2 && !settled ? seen.serving.asleep : serving_.working();
    ServingAhead ahead;
    for (std::size_t effort = 0; effort < ahead.watts.size(); ++effort) {
      const double watts = serving_.target_for(static_cast<double>(effort), asleep, busier);
      ahead.watts[effort] = effort == 0 ? watts : std::min(watts, ahead.watts[effort - 1]);
    }
    ahead.flexible_gpus = serving_.flexible_gpus(busier);
    ahead.first_tenth_saves = ahead.watts[0] - serving_.target_for(0.1, asleep, busier);
    outlook.serving.push_back(ahead);
  }
  outlook.training = seen.training;
  outlook.paused = level_;
  outlook.building_scale = building_scale_;
  outlook.battery_joules = seen.battery.left_joules;
  if (building_) {
    outlook.cooling = seen.building.cooling;
    outlook.water_kelvin = water_->kelvin();
  }
  return outlook;
}

void SiteController::take(const Course& course) {
  if (course.paused != level_) {
    obeyed_at_ = seen_.serving.now + longest_step_ + 2 * config_.serving.period_seconds;
  }
  course_ = course;
  level_ = course.paused;
}

void SiteController::plan() {
  const double now = seen_.serving.now;
  if (coming_.valid() && coming_.wait_for(std::chrono::seconds(0)) == std::future_status::ready) {
    const Course course = coming_.get();
    coming_ = {};
    if (course.found && coming_counts_) take(course);
  }
  if (now < plan_again_at_) return;
  if (kThreads && config_.plan_in_background && course_.found) {
    if (coming_.valid()) return;  // The one before is still being made.
    coming_counts_ = true;
    coming_ = std::async(std::launch::async,
                         [planner = planner_, ahead = outlook()] { return planner.plan(ahead); });
  } else {
    const Course course = planner_.plan(outlook());
    if (course.found) take(course);
  }
  plan_again_at_ = now + config_.replan_seconds;
}

bool SiteController::propose(const Course& wanted, double seconds) {
  if (phase() != Phase::kEvent || seen_.serving.working == 0 || wanted.paused > jobs_.size()) {
    return false;
  }
  Course course = wanted;
  course.battery_watts = std::clamp(course.battery_watts, 0.0, planner_.steady_battery(target_));
  const Outlook ahead = outlook();
  const double best = planner_.plan(ahead).shortfall;
  if (planner_.shortfall_after(ahead, course) > best + kUnnoticed * target_) return false;
  take(course);
  coming_counts_ = false;
  plan_again_at_ = seen_.serving.now + seconds;
  return true;
}

// What the jobs draw above what they were told to.
double SiteController::extra_watts(const SiteObservation& seen) const {
  double extra = 0;
  for (std::size_t j = 0; j < jobs_.size(); ++j) {
    if (!seen.training[j].listens) continue;
    const TrainingHardware& hardware = jobs_[j].hardware;
    const double expected =
        jobs_[j].servers *
        (j + level_ >= jobs_.size() ? hardware.holding_watts : hardware.watts(told_[j].cap));
    extra += std::max(0.0, seen.training[j].watts - expected);
  }
  return extra;
}

void SiteController::follow_plan(const SiteObservation& seen) {
  machines_target_ = machines_within_target(seen);
  // What the jobs draw at full power and what they can give up without standing still.
  double full = 0;
  double per_watt = 0;  // For each watt that a GPU may draw less.
  for (std::size_t j = 0; j < jobs_.size(); ++j) {
    const TrainingHardware& hardware = jobs_[j].hardware;
    if (!seen.training[j].listens) {
      full += seen.training[j].watts;
    } else if (j + level_ >= jobs_.size()) {
      full += jobs_[j].servers * hardware.holding_watts;
    } else {
      full += jobs_[j].servers * hardware.watts(hardware.full_cap);
      if (jobs_[j].can_slow) per_watt += jobs_[j].servers * hardware.gpus;
    }
  }
  // Requests come first, except for those that can wait.
  const double effort = std::clamp(course_.serving_effort, 0.0, config_.most_serving_effort);
  const double left = machines_target_ - serving_.target_for(effort, seen.serving.asleep);
  const auto cap_for = [&](double watts) {
    const double wanted = per_watt > 0 ? kCaps.front() - (watts - left) / per_watt : kCaps.front();
    return std::clamp(kCapStep * std::floor(wanted / kCapStep), kCaps.back(), kCaps.front());
  };
  // A job finishes its step before it obeys. Until then nobody has to give up more because of it,
  // but nobody gets what it will leave either.
  const double extra = extra_watts(seen);
  const bool obeyed = seen.serving.now > obeyed_at_;
  const double lowest = cap_for(full + extra);
  const double highest = obeyed ? lowest : cap_for(full);
  if (highest < cap_) {
    cap_ = highest;
  } else if ((obeyed || extra == 0) && (lowest >= cap_ + kCapRoom || lowest == kCaps.front())) {
    cap_ = lowest;
  }
  const double others = machines_target_ - (full - per_watt * (kCaps.front() - cap_));
  serving_.set_target(obeyed ? others - extra
                             : std::clamp(serving_.target_watts(), others - extra, others));
}

SiteOrders SiteController::step(const SiteObservation& seen) {
  if (seen.training.size() != levels_[0].watts.size()) {
    throw std::invalid_argument("site controller: another number of training jobs");
  }
  if (building_) {
    water_->see(seen.serving.seconds, machines_watts(seen), seen.building.cooling, warmer_,
                building_scale_);
  }
  if (phase() == Phase::kEvent) {
    if (config_.plan_ahead) {
      seen_ = seen;
      plan();
      follow_plan(seen);
    } else {
      machines_target_ = machines_within_target(seen);
      if (levels_.size() > 1) choose_level(seen);
      serving_.set_target(machines_target_ - watts_at(levels_[level_], seen));
    }
  } else if (building_ && phase() == Phase::kNormal && warmer_ == 0) {
    learn(seen);
  }
  SiteOrders orders;
  orders.serving = serving_.step(seen.serving);
  if (phase() != Phase::kEvent) {
    level_ = 0;
    cap_ = kCaps.front();
    course_ = {};
    seen_ = {};
  }
  const double period = seen.serving.seconds;
  const double watts = machines_watts(seen) + seen.building.total();
  minute_watts_ += (minute_watts_ > 0 ? weight(period, 60) : 1.0) * (watts - minute_watts_);
  if (building_ && phase() == Phase::kEvent) {
    warmer_ = config_.plan_ahead ? course_.warmer_kelvin : building_->most_warmer_kelvin;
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
  if (config_.plan_ahead) {
    for (std::size_t j = 0; j < jobs_.size(); ++j) {
      const double full_cap = jobs_[j].hardware.full_cap;
      told_[j] = {jobs_[j].can_slow ? std::min(cap_, full_cap) : full_cap,
                  j + level_ >= jobs_.size()};
    }
    orders.training = told_;
  } else {
    orders.training = levels_[level_].orders;
  }
  return orders;
}

std::vector<double> SiteController::save() const {
  std::vector<double> saved = serving_.save();
  saved.insert(saved.end(), {static_cast<double>(level_), target_, obeyed_at_, tight_until_,
                             warmer_, building_scale_, minute_watts_, ceiling_, event_end_, cap_,
                             water_ ? water_->kelvin() : -1});
  return saved;
}

void SiteController::restore(const std::vector<double>& saved, double shift) {
  constexpr std::ptrdiff_t kOwn = 11;
  if (saved.size() <= kOwn) throw std::invalid_argument("site controller: too little was saved");
  const auto own = saved.end() - kOwn;
  if (!std::all_of(own, saved.end(), [](double number) { return std::isfinite(number); }) ||
      own[0] < 0 || own[0] > static_cast<double>(deepest_training_level())) {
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
  event_end_ = own[8] + shift;
  cap_ = own[9];
  if (water_) water_->start_at(own[10]);
  plan_again_at_ = 0;  // At once.
}

}  // namespace ebb
