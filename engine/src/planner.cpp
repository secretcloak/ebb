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
constexpr double kRoomForChance = 1.2;
constexpr double kDearestServer = 3000;  // Watts. At this price only the fastest clocks pay off.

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
Planner::Menu Planner::pools(const Demand& demand, double normal_token_seconds, double slowdown,
                             double slowest_clock) const {
  Menu menu;
  if (demand.requests <= 0.0) return menu;
  const double limit = normal_token_seconds * slowdown * (1.0 + 1e-9);
  for (const double clock : kPoolClocks) {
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
    menu.pools[menu.count++] = {high, clock, high * (f.watts - hardware_.idle_watts),
                                f.token_seconds / normal_token_seconds};
  }
  if (menu.count == 0) {
    const PoolForecast f = forecast_pool(hardware_, demand, servers_, 1.0);
    menu.pools[menu.count++] = {servers_, 1.0, servers_ * (f.watts - hardware_.idle_watts),
                                f.keeps_up ? f.token_seconds / normal_token_seconds : 10.0};
  }
  return menu;
}

Planner::Pool Planner::Menu::cheapest(double server_watts) const {
  Pool best;
  for (std::size_t i = 0; i < count; ++i) {
    const Pool& pool = pools[i];
    if (i == 0 ||
        pool.watts + server_watts * pool.servers < best.watts + server_watts * best.servers) {
      best = pool;
    }
  }
  return best;
}

Planner::Pool Planner::smallest_pool(const Demand& demand, double normal_token_seconds,
                                     double slowdown, double slowest_clock) const {
  return pools(demand, normal_token_seconds, slowdown, slowest_clock).cheapest(0);
}

bool Planner::users_agreed() const {
  return std::max({limits_.urgent_agreed, limits_.standard_agreed, limits_.flexible_agreed}) > 1.0;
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
  plan.urgent_clock = urgent.clock;
  plan.standard_clock = standard.clock;
  plan.flexible_clock = flexible.clock;
  plan.urgent_slowdown = urgent.slowdown;
  plan.standard_slowdown = standard.slowdown;
  plan.watts = urgent.watts + standard.watts + flexible.watts + servers_ * hardware_.idle_watts;

  const int wanted = plan.urgent_servers + plan.standard_servers + plan.flexible_servers;
  plan.crowded = wanted > servers_;
  if (plan.crowded) {
    const double share = static_cast<double>(servers_) / wanted;
    plan.standard_servers = std::max(1, static_cast<int>(plan.standard_servers * share));
    plan.flexible_servers = static_cast<int>(plan.flexible_servers * share);
    plan.urgent_servers = servers_ - plan.standard_servers - plan.flexible_servers;
    plan.urgent_clock = 1.0;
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
  const auto between = [&](double agreed, double most, double part) {
    agreed = 1.0 + (agreed - 1.0) * ramp(effort, -1.0, 0.0);
    return agreed + std::max(0.0, most - agreed) * part;
  };
  const double flexible_slowdown =
      between(limits_.flexible_agreed, limits_.flexible_slowdown, held);
  const double standard_slowdown = between(limits_.standard_agreed, limits_.standard_slowdown,
                                           ramp(effort, limits_.standard_from, 2.0));
  const double urgent_slowdown =
      between(limits_.urgent_agreed, limits_.urgent_slowdown, ramp(effort, 1.0, 3.0));
  const bool slow_standard = effort > limits_.standard_from || limits_.standard_agreed > 1.0;

  const Menu urgent =
      pools(demand[kUrgent], normal, urgent_slowdown, limits_.urgent_agreed > 1.0 ? 0.5 : 1.0);
  const Menu standard =
      pools(demand[kStandard], normal, standard_slowdown, slow_standard ? 0.5 : 1.0);
  const Menu flexible = pools(demand[kFlexible] * (1.0 - held), normal, flexible_slowdown, 0.5);
  const auto with = [&](double server_watts) {
    return combine(urgent.cheapest(server_watts), standard.cheapest(server_watts),
                   flexible.cheapest(server_watts), asleep);
  };
  Plan plan;
  if (users_agreed()) {
    // Slow clocks need more servers, and there are only so many. So a server has a price, at least
    // the power that it would save asleep, and it rises until the pools fit.
    double low = hardware_.idle_watts - hardware_.sleeping_watts;
    plan = with(low);
    if (plan.crowded) {
      double high = kDearestServer;
      plan = with(high);
      for (int i = 0; i < 8 && !plan.crowded; ++i) {
        const double middle = 0.5 * (low + high);
        const Plan next = with(middle);
        (next.crowded ? low : high) = middle;
        if (!next.crowded) plan = next;
      }
    }
    if (effort < 0 || plan.crowded) spread(demand, normal, std::max(0.0, -effort), asleep, plan);
  } else {
    plan = with(0);
  }
  plan.effort = effort;
  // If only as many as usual may start, chance alone makes the line longer and longer.
  const double room = users_agreed() && held == 0.0 ? kRoomForChance : 1.0;
  plan.flexible_per_second = demand[kFlexible].requests * (1.0 - held) * room;
  return plan;
}

// Gives this share of the unused servers back to the pools, and works out what that takes.
void Planner::spread(const std::array<Demand, kPriorities>& demand, double normal, double share,
                     int asleep, Plan& plan) const {
  const int used = plan.urgent_servers + plan.standard_servers + plan.flexible_servers;
  const double wider = 1.0 + share * (servers_ - used) / used;
  double watts = servers_ * hardware_.idle_watts;
  int left = servers_;
  const auto widen = [&](Priority priority, int& servers, double clock) {
    if (servers == 0) return 1.0;
    servers = std::min(left, static_cast<int>(servers * wider));
    left -= servers;
    const PoolForecast f =
        forecast_pool(hardware_, demand[static_cast<std::size_t>(priority)], servers, clock);
    watts += servers * (f.watts - hardware_.idle_watts);
    return f.token_seconds / normal;
  };
  plan.urgent_slowdown = widen(Priority::kUrgent, plan.urgent_servers, plan.urgent_clock);
  plan.standard_slowdown = widen(Priority::kStandard, plan.standard_servers, plan.standard_clock);
  widen(Priority::kFlexible, plan.flexible_servers, plan.flexible_clock);
  plan.watts = watts - std::min(asleep, left) * (hardware_.idle_watts - hardware_.sleeping_watts);
}

int Planner::flexible_servers(const std::array<Demand, kPriorities>& demand) const {
  Planner strict = *this;
  strict.limits_.urgent_agreed = strict.limits_.standard_agreed = 1.0;
  strict.limits_.flexible_agreed = 1.0;
  return strict.at_effort(demand, 0, 0).flexible_servers;
}

Plan Planner::within(const std::array<Demand, kPriorities>& demand, double watts,
                     int asleep) const {
  const double least = users_agreed() ? -1.0 : 0.0;
  Plan best = at_effort(demand, least, asleep);
  if (best.watts <= watts) return best;
  best = at_effort(demand, kMostEffort, asleep);
  if (best.watts > watts) return best;
  double low = least;  // Too much power.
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
