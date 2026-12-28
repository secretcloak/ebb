#include "ebb/controller.hpp"

#include <algorithm>
#include <cmath>

#include "ebb/math.hpp"

namespace ebb {
namespace {

// Servers that only finish old answers run at this clock. With so little left to do they lose no
// speed, and their power falls at once instead of when the last answer is done.
constexpr double kDrainingClock = 0.6;

// Long answers take a while to finish, so power follows a big change with this delay.
constexpr double kSettleSeconds = 30.0;

// The average answer length is taken over about this many finished requests.
constexpr double kAnswersRemembered = 5000.0;

// How far measured power is assumed to be above the prediction until there is something to measure.
constexpr double kFirstGuess = 0.03;

double weight(double step, double over) { return 1.0 - ebb::exp(-step / over); }

}  // namespace

Controller::Controller(const ControllerConfig& config, const FleetConfig& fleet)
    : config_(config),
      planner_(fleet.hardware, config.limits, fleet.servers),
      servers_(fleet.servers) {}

void Controller::start_event(const Fleet& fleet, double watts, double seconds) {
  phase_ = Phase::kEvent;
  target_ = watts;
  event_end_ = fleet.now() + seconds;
  settled_at_ = fleet.now() + kSettleSeconds;
  // Start a little too deep. The first minute decides whether the cut comes in time, and measured
  // power soon shows how much of this is needed.
  correction_ = kFirstGuess * watts;
}

void Controller::end_event() {
  if (phase_ != Phase::kEvent) return;
  phase_ = Phase::kRecovery;
  shortfall_ = 0;
  correction_ = kFirstGuess * ceiling_;
}

void Controller::measure(const Fleet& fleet, double watts) {
  const double period = config_.period_seconds;
  seen_seconds_ += period;
  // At the start there is little to average, so give new values more weight.
  const double w = std::max(weight(period, config_.demand_seconds), period / seen_seconds_);
  for (std::size_t p = 0; p < demand_.size(); ++p) {
    const Fleet::Totals& now = fleet.totals(static_cast<Priority>(p));
    const Fleet::Totals& last = last_totals_[p];
    const double finished = static_cast<double>(now.finished - last.finished);
    if (finished > 0) {
      const double before =
          std::min(static_cast<double>(last.finished), kAnswersRemembered - finished);
      const double tokens =
          static_cast<double>(now.finished_answer_tokens - last.finished_answer_tokens);
      answer_length_[p] =
          (answer_length_[p] * std::max(0.0, before) + tokens) / (std::max(0.0, before) + finished);
    }
    const double requests = static_cast<double>(now.requests - last.requests) / period;
    const double prompts = static_cast<double>(now.prompt_tokens - last.prompt_tokens) / period;
    demand_[p].requests += w * (requests - demand_[p].requests);
    demand_[p].prompt_tokens += w * (prompts - demand_[p].prompt_tokens);
    demand_[p].answer_tokens = demand_[p].requests * answer_length_[p];
    last_totals_[p] = now;
  }

  minute_watts_ += std::max(weight(period, 60.0), period / seen_seconds_) * (watts - minute_watts_);
  if (phase_ == Phase::kNormal && seen_seconds_ > 60.0) {
    // The highest recent minute, forgotten over a few hours.
    ceiling_ =
        std::max(minute_watts_, ceiling_ + weight(period, 3600.0) * (minute_watts_ - ceiling_));
  }
}

void Controller::use(Fleet& fleet, const Plan& plan) {
  const auto pooled_servers = [](const auto& x) {
    return x.urgent_servers + x.standard_servers + x.flexible_servers;
  };
  const int unused = servers_ - pooled_servers(plan);
  Settings settings;
  settings.pooled = true;
  settings.urgent_servers = plan.urgent_servers;
  settings.standard_servers = plan.standard_servers;
  settings.flexible_servers = plan.flexible_servers;
  settings.standard_clock = plan.standard_clock;
  settings.flexible_clock = plan.flexible_clock;
  settings.draining_clock = kDrainingClock;
  settings.flexible_per_second = plan.flexible_per_second;
  if (phase_ == Phase::kEvent) {
    const bool worth_sleeping = event_end_ - fleet.now() >= config_.shortest_sleep;
    const int spare = static_cast<int>(std::ceil(config_.spare_share * servers_));
    settings.sleeping_servers = worth_sleeping
                                    ? std::max(0, unused - spare)
                                    : std::min(unused, fleet.settings().sleeping_servers);
  }
  const int before = fleet.settings().pooled ? pooled_servers(fleet.settings()) : servers_;
  if (std::abs(before - pooled_servers(plan)) * 12 > servers_) {
    settled_at_ = fleet.now() + kSettleSeconds;
  }
  fleet.apply(settings);
  plan_ = plan;
}

void Controller::run_event(Fleet& fleet) {
  const double limit = target_ * (1.0 - config_.safety_margin) - correction_;
  const Plan plan = planner_.within(demand_, limit, fleet.asleep());
  shortfall_ = std::max(0.0, plan.watts + correction_ - target_);
  use(fleet, plan);
}

void Controller::run_recovery(Fleet& fleet) {
  if (fleet.held() == 0) {
    phase_ = Phase::kNormal;
    plan_ = planner_.normal(demand_);
    fleet.apply({});
    return;
  }
  const double limit = ceiling_ * (1.0 - config_.safety_margin) - correction_;
  use(fleet, planner_.catch_up(demand_, limit, fleet.asleep()));
}

void Controller::step(Fleet& fleet, double watts) {
  measure(fleet, watts);
  if (fleet.working() != servers_) {
    servers_ = fleet.working();
    planner_.set_servers(servers_);
    settled_at_ = fleet.now() + kSettleSeconds;
  }
  if (phase_ != Phase::kNormal && fleet.now() > settled_at_) {
    const double error = watts - plan_.watts;
    correction_ += weight(config_.period_seconds, 20.0) * (error - correction_);
    const double most = 0.08 * (phase_ == Phase::kEvent ? target_ : ceiling_);
    correction_ = std::clamp(correction_, -most, most);
  }
  if (phase_ == Phase::kEvent && fleet.now() >= event_end_) end_event();
  switch (phase_) {
    case Phase::kNormal:
      plan_ = planner_.normal(demand_);
      break;
    case Phase::kEvent:
      run_event(fleet);
      break;
    case Phase::kRecovery:
      run_recovery(fleet);
      break;
  }
}

}  // namespace ebb
