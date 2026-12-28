#include "ebb/planner.hpp"

#include <algorithm>
#include <cmath>

#include "ebb/math.hpp"

namespace ebb {
namespace {

constexpr auto kUrgent = static_cast<std::size_t>(Priority::kUrgent);
constexpr auto kStandard = static_cast<std::size_t>(Priority::kStandard);
constexpr auto kFlexible = static_cast<std::size_t>(Priority::kFlexible);

constexpr double kMostEffort = 3.0;
constexpr std::array<double, 6> kClocks = {1.0, 0.9, 0.8, 0.7, 0.6, 0.5};

// Rises from 0 to 1 as `x` goes from `from` to `to`.
double ramp(double x, double from, double to) {
  return std::clamp((x - from) / (to - from), 0., 1.);
}

}  // namespace

Demand& Demand::operator+=(const Demand& other) {
  requests += other.requests;
  prompt_tokens += other.prompt_tokens;
  answer_tokens += other.answer_tokens;
  return *this;
}

Demand Demand::operator*(double factor) const {
  return {requests * factor, prompt_tokens * factor, answer_tokens * factor};
}

PoolForecast forecast_pool(const Hardware& hardware, const Demand& demand, double servers,
                           double clock) {
  PoolForecast out;
  const double prompts = demand.prompt_tokens / servers;
  const double answers = demand.answer_tokens / servers;
  out.reading_share = hardware.prompt_seconds(prompts, clock);
  const double left = 1.0 - out.reading_share;
  if (left <= 0.0) {
    out.reading_share = 1.0;
    out.watts = hardware.prompt_reading_watts(clock);
    return out;
  }
  // Each round gives every running request one token, so running = answers * seconds per round.
  // A round gets longer as more requests run, so repeat until the two agree.
  double running = 0.0;
  for (int i = 0; i < 60; ++i) {
    const double next = answers * hardware.answering_seconds(running, clock) / left;
    if (next > 4096.0) {
      out.running = next;
      out.watts = out.reading_share * hardware.prompt_reading_watts(clock) +
                  left * hardware.answering_watts(next, clock);
      return out;
    }
    if (std::abs(next - running) < 1e-6) break;
    running = next;
  }
  out.running = running;
  out.token_seconds = hardware.answering_seconds(running, clock) / left;
  out.keeps_up = true;
  // Requests come and go at random, so a server with few of them is sometimes empty.
  const double busy = 1.0 - left * ebb::exp(-running);
  const double answering = busy - out.reading_share;
  out.watts = out.reading_share * hardware.prompt_reading_watts(clock) +
              answering * hardware.answering_watts(running, clock) +
              (1.0 - busy) * hardware.idle_watts;
  return out;
}

Planner::Planner(const Hardware& hardware, const PlanLimits& limits, int servers)
    : hardware_(hardware), limits_(limits), servers_(servers) {}

Plan Planner::normal(const std::array<Demand, kPriorities>& demand) const {
  Demand all;
  for (const Demand& d : demand) all += d;
  Plan plan;
  plan.urgent_servers = servers_;
  plan.flexible_per_second = demand[kFlexible].requests;
  plan.watts = servers_ * forecast_pool(hardware_, all, servers_, 1.0).watts;
  return plan;
}

// The number of servers and the clock that do the work with the least power, without letting the
// time per token grow beyond `slowdown` times normal.
Planner::Pool Planner::smallest_pool(const Demand& demand, double normal_token_seconds,
                                     double slowdown, double slowest_clock) const {
  Pool best;
  if (demand.requests <= 0.0) return best;
  const double limit = normal_token_seconds * slowdown * (1.0 + 1e-9);
  bool found = false;
  for (const double clock : kClocks) {
    if (clock < slowest_clock) break;
    const auto good_enough = [&](int n) {
      const PoolForecast f = forecast_pool(hardware_, demand, n, clock);
      return f.keeps_up && f.token_seconds <= limit && f.running <= limits_.most_running &&
             f.reading_share <= limits_.most_reading_share;
    };
    if (!good_enough(servers_)) continue;
    int low = 0;  // Not enough.
    int high = servers_;
    while (high - low > 1) {
      const int middle = (low + high) / 2;
      (good_enough(middle) ? high : low) = middle;
    }
    const PoolForecast f = forecast_pool(hardware_, demand, high, clock);
    const double watts = high * (f.watts - hardware_.idle_watts);
    if (!found || watts < best.watts) {
      best = {high, clock, watts, f.token_seconds / normal_token_seconds};
      found = true;
    }
  }
  if (!found) {
    const PoolForecast f = forecast_pool(hardware_, demand, servers_, 1.0);
    best = {servers_, 1.0, servers_ * (f.watts - hardware_.idle_watts),
            f.keeps_up ? f.token_seconds / normal_token_seconds : 10.0};
  }
  return best;
}

double Planner::normal_token_seconds(const std::array<Demand, kPriorities>& demand) const {
  Demand all = elsewhere_;
  for (const Demand& d : demand) all += d;
  const PoolForecast usual = forecast_pool(hardware_, all, servers_, 1.0);
  return usual.keeps_up ? usual.token_seconds : 10.0 * hardware_.answering_seconds(256, 1.0);
}

Plan Planner::combine(const Pool& urgent, const Pool& standard, const Pool& flexible,
                      int asleep) const {
  Plan plan;
  plan.pooled = true;
  plan.urgent_servers = std::max(1, urgent.servers);
  plan.standard_servers = std::max(1, standard.servers);
  plan.flexible_servers = flexible.servers;
  plan.standard_clock = standard.clock;
  plan.flexible_clock = flexible.clock;
  plan.urgent_slowdown = urgent.slowdown;
  plan.standard_slowdown = standard.slowdown;
  plan.watts = urgent.watts + standard.watts + flexible.watts + servers_ * hardware_.idle_watts;

  const int wanted = plan.urgent_servers + plan.standard_servers + plan.flexible_servers;
  if (wanted > servers_) {
    const double share = static_cast<double>(servers_) / wanted;
    plan.standard_servers = std::max(1, static_cast<int>(plan.standard_servers * share));
    plan.flexible_servers = static_cast<int>(plan.flexible_servers * share);
    plan.urgent_servers = servers_ - plan.standard_servers - plan.flexible_servers;
    plan.standard_clock = 1.0;
    plan.flexible_clock = 1.0;
    plan.urgent_slowdown /= share;
    plan.standard_slowdown /= share;
  }
  const int unused = servers_ - plan.urgent_servers - plan.standard_servers - plan.flexible_servers;
  plan.watts -= std::min(asleep, unused) * (hardware_.idle_watts - hardware_.sleeping_watts);
  return plan;
}

Plan Planner::at_effort(const std::array<Demand, kPriorities>& demand, double effort,
                        int asleep) const {
  const double normal = normal_token_seconds(demand);
  const double held = ramp(effort, 0.0, 1.0);
  const double flexible_slowdown = 1.0 + (limits_.flexible_slowdown - 1.0) * held;
  const double standard_slowdown =
      1.0 + (limits_.standard_slowdown - 1.0) * ramp(effort, limits_.standard_from, 2.0);
  const double urgent_slowdown = 1.0 + (limits_.urgent_slowdown - 1.0) * ramp(effort, 1.0, 3.0);

  Plan plan = combine(
      smallest_pool(demand[kUrgent], normal, urgent_slowdown, 1.0),
      smallest_pool(demand[kStandard], normal, standard_slowdown,
                    effort > limits_.standard_from ? 0.5 : 1.0),
      smallest_pool(demand[kFlexible] * (1.0 - held), normal, flexible_slowdown, 0.5), asleep);
  plan.effort = effort;
  plan.flexible_per_second = demand[kFlexible].requests * (1.0 - held);
  return plan;
}

Plan Planner::within(const std::array<Demand, kPriorities>& demand, double watts,
                     int asleep) const {
  Plan best = at_effort(demand, 0.0, asleep);
  if (best.watts <= watts) return best;
  best = at_effort(demand, kMostEffort, asleep);
  if (best.watts > watts) return best;
  double low = 0.0;  // Too much power.
  double high = kMostEffort;
  for (int i = 0; i < 12; ++i) {
    const double middle = 0.5 * (low + high);
    const Plan plan = at_effort(demand, middle, asleep);
    if (plan.watts <= watts) {
      high = middle;
      best = plan;
    } else {
      low = middle;
    }
  }
  return best;
}

Plan Planner::catch_up(const std::array<Demand, kPriorities>& demand, double watts,
                       int asleep) const {
  const double normal = normal_token_seconds(demand);
  const Pool urgent = smallest_pool(demand[kUrgent], normal, 1.0, 1.0);
  const Pool standard = smallest_pool(demand[kStandard], normal, 1.0, 1.0);
  const double usual = demand[kFlexible].requests;
  const auto with = [&](double per_second) {
    const Demand flexible = usual > 0.0 ? demand[kFlexible] * (per_second / usual) : Demand{};
    Plan plan = combine(urgent, standard,
                        smallest_pool(flexible, normal, limits_.flexible_slowdown, 1.0), asleep);
    plan.flexible_per_second = per_second;
    return plan;
  };
  const auto fits = [&](const Plan& plan) {
    return plan.watts <= watts && plan.urgent_slowdown <= 1.01 &&
           plan.urgent_servers + plan.standard_servers + plan.flexible_servers <= servers_;
  };
  // Never less than what arrives, or the line would grow for ever.
  Plan best = with(usual);
  double low = usual;
  double high = 20.0 * servers_;
  for (int i = 0; i < 16; ++i) {
    const double middle = 0.5 * (low + high);
    const Plan plan = with(middle);
    if (fits(plan)) {
      low = middle;
      best = plan;
    } else {
      high = middle;
    }
  }
  return best;
}

}  // namespace ebb
