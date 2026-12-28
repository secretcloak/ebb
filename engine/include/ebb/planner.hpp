// Decides how to run the fleet within a power limit, while hurting requests as little as possible.
//
// The planner predicts power and speed from average demand with a few formulas, so it can weigh
// thousands of options in a millisecond. It knows only what a real operator could measure: past
// arrivals, and the length of answers that are already finished.
#pragma once

#include <array>

#include "ebb/hardware.hpp"
#include "ebb/request.hpp"

namespace ebb {

// Work arriving per second.
struct Demand {
  double requests = 0;
  double prompt_tokens = 0;
  double answer_tokens = 0;

  Demand& operator+=(const Demand& other);
  Demand operator*(double factor) const;
};

// What to expect from servers that share some demand evenly.
struct PoolForecast {
  double watts = 0;          // Per server.
  double reading_share = 0;  // Share of time spent on prompts.
  double running = 0;        // Requests answered at once, per server.
  double token_seconds = 0;  // Average time between two tokens of an answer.
  bool keeps_up = false;     // False if work arrives faster than it can be done.
};

PoolForecast forecast_pool(const Hardware& hardware, const Demand& demand, double servers,
                           double clock);

// How the fleet should run. Urgent servers never slow their clock.
struct Plan {
  bool pooled = false;  // False: every server takes every request, at full speed.
  int urgent_servers = 0;
  int standard_servers = 0;
  int flexible_servers = 0;
  double standard_clock = 1.0;
  double flexible_clock = 1.0;
  double flexible_per_second = 0;  // Flexible requests to start; the others wait in line.
  double effort = 0;               // 0: nothing is held back. 3: all that is allowed is done.
  double watts = 0;                // Predicted power of the whole fleet.
  double urgent_slowdown = 1.0;    // Predicted time per token, against a normal day.
  double standard_slowdown = 1.0;
};

struct PlanLimits {
  double urgent_slowdown = 1.20;  // The most that urgent answers may slow down on average.
  double standard_slowdown = 2.0;
  double flexible_slowdown = 4.0;
  double most_reading_share = 0.80;  // Leaves room for bursts.
  double most_running = 256;
  double standard_from = 0.5;  // The effort at which standard answers begin to slow down.
};

class Planner {
 public:
  Planner(const Hardware& hardware, const PlanLimits& limits, int servers);

  // Changes how many servers there are, for example after a failure.
  void set_servers(int servers) { servers_ = servers; }

  // Work that arrives here, but that another site does now. How fast answers usually are follows
  // from all work that arrives, so without this the rest would have to be faster than usual.
  void set_elsewhere(const Demand& demand) { elsewhere_ = demand; }

  // The fleet on a normal day: every server awake and sharing all work.
  Plan normal(const std::array<Demand, kPriorities>& demand) const;

  // The gentlest pooled plan that is predicted to stay at or below `watts`, or the deepest cut
  // allowed if none does. `asleep` of the unused servers draw sleeping power and the others idle
  // power.
  Plan within(const std::array<Demand, kPriorities>& demand, double watts, int asleep) const;

  // Starts as much held work as fits below `watts` without slowing urgent or standard requests.
  // Held work runs on its own tightly packed servers, which costs the least power.
  Plan catch_up(const std::array<Demand, kPriorities>& demand, double watts, int asleep) const;

  // The plan for a given effort between 0 and 3.
  //   0 to 1: hold back flexible work, and pack together what is let through.
  //   `standard_from` to 2: pack standard work together, and slow its GPUs where that saves power.
  //   1 to 3: pack urgent work together, up to its own small limit.
  Plan at_effort(const std::array<Demand, kPriorities>& demand, double effort, int asleep) const;

 private:
  struct Pool {
    int servers = 0;
    double clock = 1.0;
    double watts = 0;  // Whole pool, plus the change in the power of unused servers.
    double slowdown = 1.0;
  };

  // Predicted time between two tokens on a normal day.
  double normal_token_seconds(const std::array<Demand, kPriorities>& demand) const;

  Pool smallest_pool(const Demand& demand, double normal_token_seconds, double slowdown,
                     double slowest_clock) const;

  // Combines the pools into a plan. If they need too many servers, all get fewer in proportion.
  Plan combine(const Pool& urgent, const Pool& standard, const Pool& flexible, int asleep) const;

  Hardware hardware_;
  PlanLimits limits_;
  int servers_;
  Demand elsewhere_;
};

}  // namespace ebb
