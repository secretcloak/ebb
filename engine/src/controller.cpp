#include "ebb/controller.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <type_traits>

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

// Changes whenever the saved numbers get another meaning or order.
constexpr double kSaveVersion = 2;

std::array<Demand, kPriorities> scaled(std::array<Demand, kPriorities> demand, double traffic) {
  for (Demand& work : demand) work = work * traffic;
  return demand;
}

double weight(double step, double over) { return 1.0 - ebb::exp(-step / over); }

}  // namespace

Controller::Controller(const ControllerConfig& config, const FleetConfig& fleet)
    : config_(config),
      planner_(fleet.hardware, config.limits, fleet.servers),
      gpus_(fleet.hardware.gpus),
      servers_(fleet.servers) {}

void Controller::start_event(double now, double watts, double seconds) {
  phase_ = Phase::kEvent;
  target_ = watts;
  event_end_ = now + seconds;
  settled_at_ = now + kSettleSeconds;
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

double Controller::effort_within(double watts, int asleep) const {
  const double limit = watts * (1.0 - config_.safety_margin) - correction_;
  const Plan plan = planner_.within(demand_, limit, asleep);
  return plan.watts <= limit ? plan.effort : std::numeric_limits<double>::infinity();
}

double Controller::target_for(double effort, int asleep, double traffic) const {
  return (planner_.at_effort(scaled(demand_, traffic), effort, asleep).watts + correction_) /
         (1.0 - config_.safety_margin);
}

double Controller::flexible_gpus(double traffic) const {
  return gpus_ * planner_.flexible_servers(scaled(demand_, traffic));
}

double Controller::waiting_gpus() const {
  const double usual = demand_[static_cast<std::size_t>(Priority::kFlexible)].requests;
  if (phase_ != Phase::kEvent || usual <= 0) return 0;
  return flexible_gpus() * std::max(0.0, 1.0 - plan_.flexible_per_second / usual);
}

void Controller::measure(const Observation& seen) {
  const double period = seen.seconds;
  seen_seconds_ += period;
  // At the start there is little to average, so give new values more weight.
  const double w = std::max(weight(period, config_.demand_seconds), period / seen_seconds_);
  for (std::size_t p = 0; p < demand_.size(); ++p) {
    const Totals& now = seen.totals[p];
    const Totals& last = last_totals_[p];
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
  Demand sent;
  for (std::size_t p = 0; p < last_sent_.size(); ++p) {
    const Totals& last = last_sent_[p];
    const double requests = static_cast<double>(seen.sent[p].requests - last.requests) / period;
    sent +=
        {requests, static_cast<double>(seen.sent[p].prompt_tokens - last.prompt_tokens) / period,
         requests * answer_length_[p]};
    last_sent_[p] = seen.sent[p];
  }
  elsewhere_ = elsewhere_ * (1 - w);
  elsewhere_ += sent * w;
  planner_.set_elsewhere(elsewhere_);

  minute_watts_ +=
      std::max(weight(period, 60.0), period / seen_seconds_) * (seen.watts - minute_watts_);
  if (phase_ == Phase::kNormal && seen_seconds_ > 60.0) {
    // The highest recent minute, forgotten over a few hours.
    ceiling_ =
        std::max(minute_watts_, ceiling_ + weight(period, 3600.0) * (minute_watts_ - ceiling_));
  }
}

Settings Controller::use(const Observation& seen, const Plan& plan) {
  const auto pooled_servers = [](const auto& x) {
    return x.urgent_servers + x.standard_servers + x.flexible_servers;
  };
  const int unused = servers_ - pooled_servers(plan);
  Settings settings;
  settings.pooled = true;
  settings.urgent_servers = plan.urgent_servers;
  settings.standard_servers = plan.standard_servers;
  settings.flexible_servers = plan.flexible_servers;
  settings.urgent_clock = plan.urgent_clock;
  settings.standard_clock = plan.standard_clock;
  settings.flexible_clock = plan.flexible_clock;
  settings.draining_clock = kDrainingClock;
  settings.flexible_per_second = plan.flexible_per_second;
  if (phase_ == Phase::kEvent) {
    const bool worth_sleeping = event_end_ - seen.now >= config_.shortest_sleep;
    const int spare = static_cast<int>(std::ceil(config_.spare_share * servers_));
    settings.sleeping_servers = worth_sleeping ? std::max(0, unused - spare)
                                               : std::min(unused, seen.settings.sleeping_servers);
  }
  const int before = seen.settings.pooled ? pooled_servers(seen.settings) : servers_;
  if (std::abs(before - pooled_servers(plan)) * 12 > servers_) {
    settled_at_ = seen.now + kSettleSeconds;
  }
  plan_ = plan;
  return settings;
}

Settings Controller::run_event(const Observation& seen) {
  const double limit = target_ * (1.0 - config_.safety_margin) - correction_;
  const Plan plan = planner_.within(demand_, limit, seen.asleep);
  shortfall_ = std::max(0.0, plan.watts + correction_ - target_);
  return use(seen, plan);
}

Settings Controller::run_recovery(const Observation& seen) {
  if (seen.held == 0) {
    phase_ = Phase::kNormal;
    plan_ = planner_.normal(demand_);
    return {};
  }
  const double limit = ceiling_ * (1.0 - config_.safety_margin) - correction_;
  return use(seen, planner_.catch_up(demand_, limit, seen.asleep));
}

template <typename Self, typename Visit>
void Controller::each_number(Self& self, Visit visit) {
  visit(self.servers_);
  visit(self.phase_);
  visit(self.plan_.pooled);
  visit(self.plan_.urgent_servers);
  visit(self.plan_.standard_servers);
  visit(self.plan_.flexible_servers);
  visit(self.plan_.urgent_clock);
  visit(self.plan_.standard_clock);
  visit(self.plan_.flexible_clock);
  visit(self.plan_.flexible_per_second);
  visit(self.plan_.effort);
  visit(self.plan_.watts);
  visit(self.plan_.urgent_slowdown);
  visit(self.plan_.standard_slowdown);
  for (std::size_t p = 0; p < self.demand_.size(); ++p) {
    visit(self.demand_[p].requests);
    visit(self.demand_[p].prompt_tokens);
    visit(self.demand_[p].answer_tokens);
    visit(self.last_totals_[p].requests);
    visit(self.last_totals_[p].prompt_tokens);
    visit(self.last_totals_[p].finished);
    visit(self.last_totals_[p].finished_answer_tokens);
    visit(self.answer_length_[p]);
    visit(self.last_sent_[p].requests);
    visit(self.last_sent_[p].prompt_tokens);
  }
  visit(self.elsewhere_.requests);
  visit(self.elsewhere_.prompt_tokens);
  visit(self.elsewhere_.answer_tokens);
  visit(self.seen_seconds_);
  visit(self.minute_watts_);
  visit(self.ceiling_);
  visit(self.target_);
  visit(self.shortfall_);
  visit(self.correction_);
  visit(self.event_end_);
  visit(self.settled_at_);
}

std::vector<double> Controller::save() const {
  std::vector<double> saved{kSaveVersion};
  each_number(*this, [&](const auto& number) { saved.push_back(static_cast<double>(number)); });
  return saved;
}

void Controller::restore(const std::vector<double>& saved, double shift) {
  std::size_t numbers = 1;
  each_number(*this, [&](const auto&) { ++numbers; });
  if (saved.size() != numbers || saved[0] != kSaveVersion) {
    throw std::invalid_argument("another version of the controller saved this");
  }
  if (!std::ranges::all_of(saved, [](double number) { return std::isfinite(number); }) ||
      saved[1] < 0 || saved[2] < 0 || saved[2] > static_cast<double>(Phase::kRecovery)) {
    throw std::invalid_argument("the saved controller makes no sense");
  }
  std::size_t next = 1;
  each_number(*this, [&](auto& number) {
    number = static_cast<std::remove_reference_t<decltype(number)>>(saved[next++]);
  });
  event_end_ += shift;
  settled_at_ += shift;
  planner_.set_servers(servers_);
  planner_.set_elsewhere(elsewhere_);
}

std::optional<Settings> Controller::step(const Observation& seen) {
  measure(seen);
  if (seen.working != servers_) {
    servers_ = seen.working;
    planner_.set_servers(servers_);
    settled_at_ = seen.now + kSettleSeconds;
  }
  if (phase_ != Phase::kNormal && seen.now > settled_at_) {
    const double error = seen.watts - plan_.watts;
    correction_ += weight(seen.seconds, 20.0) * (error - correction_);
    const double most = 0.08 * (phase_ == Phase::kEvent ? target_ : ceiling_);
    correction_ = std::clamp(correction_, -most, most);
  }
  if (phase_ == Phase::kEvent && seen.now >= event_end_) end_event();
  if (phase_ == Phase::kEvent && servers_ < 2) {
    // Nothing is left to pack together. Holding flexible work is all that can still be done.
    shortfall_ = std::max(0.0, seen.watts - target_);
    Settings settings;
    settings.flexible_per_second = 0;
    return settings;
  }
  if (phase_ == Phase::kRecovery && servers_ < 2) return Settings{};
  switch (phase_) {
    case Phase::kEvent:
      return run_event(seen);
    case Phase::kRecovery:
      return run_recovery(seen);
    case Phase::kNormal:
      break;
  }
  plan_ = planner_.normal(demand_);
  return std::nullopt;
}

}  // namespace ebb
