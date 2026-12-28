// Runs a fleet through a grid event: cut power to a target, hold it, and come back gently.
#pragma once

#include <array>
#include <cstdint>
#include <optional>
#include <vector>

#include "ebb/fleet.hpp"
#include "ebb/planner.hpp"
#include "ebb/settings.hpp"

namespace ebb {

struct ControllerConfig {
  PlanLimits limits;
  double period_seconds = 1.0;    // Time between two decisions.
  double demand_seconds = 30.0;   // Demand is averaged over about this long.
  double safety_margin = 0.015;   // Aim this much below the target.
  double shortest_sleep = 600.0;  // A server sleeps only if it can stay down this long.
  double spare_share = 0.04;      // Unused servers kept awake for a sudden rise in demand.
};

enum class Phase : std::uint8_t {
  kNormal,
  kEvent,     // Power is being held at or below the target.
  kRecovery,  // The held work is being caught up, without passing the earlier peak.
};

class Controller {
 public:
  Controller(const ControllerConfig& config, const FleetConfig& fleet);

  // Asks for at most `watts` from `now` until `seconds` later.
  void start_event(double now, double watts, double seconds);

  // Changes how much power the event leaves. The controller of a whole site does this when other
  // parts of the site need more or less.
  void set_target(double watts) { target_ = watts; }

  // Ends the event early.
  void end_event();

  // How much requests would have to give up, from 0 to 3, to stay at or below `watts` now. More
  // than 3 if that is not possible.
  double effort_within(double watts, int asleep) const;

  // The lowest target that asks for no more than this effort, from 0 to 3, if there is `traffic`
  // times as much work as now.
  double target_for(double effort, int asleep, double traffic = 1) const;

  int working() const { return servers_; }

  // GPUs that flexible requests would keep busy if none had to wait, and those that they would
  // keep busy on top of now.
  double flexible_gpus(double traffic = 1) const;
  double waiting_gpus() const;

  // Looks at the fleet and says how it should run from now on, or nothing if it may stay as it is.
  // Call it about once every period.
  std::optional<Settings> step(const Observation& seen);

  // The same for a simulated fleet, which used `watts` on average since the last call.
  void start_event(const Fleet& fleet, double watts, double seconds) {
    start_event(fleet.now(), watts, seconds);
  }
  void step(Fleet& fleet, double watts) {
    if (const std::optional<Settings> settings = step(fleet.observe(config_.period_seconds, watts)))
      fleet.apply(*settings);
  }

  Phase phase() const { return phase_; }
  const Plan& plan() const { return plan_; }
  double target_watts() const { return target_; }

  // How far the deepest allowed cut would still be above the target. Zero if the target can be met.
  double shortfall_watts() const { return shortfall_; }

  // The highest one-minute average before the event. Recovery stays below it.
  double ceiling_watts() const { return ceiling_; }

  // Everything the controller remembers, as plain numbers, so that another one can carry on.
  std::vector<double> save() const;

  // Carries on where the saved controller was. The clock given to this one is ahead of the clock
  // of the other by `shift` seconds. Throws std::invalid_argument if another version saved it.
  void restore(const std::vector<double>& saved, double shift);

  // Requests and tokens per second, as the controller sees them.
  const std::array<Demand, kPriorities>& demand() const { return demand_; }

 private:
  // Calls `visit` with every number that changes over time, always in the same order.
  template <typename Self, typename Visit>
  static void each_number(Self& self, Visit visit);

  void measure(const Observation& seen);
  Settings run_event(const Observation& seen);
  Settings run_recovery(const Observation& seen);
  Settings use(const Observation& seen, const Plan& plan);

  ControllerConfig config_;
  Planner planner_;
  int gpus_;     // Of each server.
  int servers_;  // Those that work.
  Phase phase_ = Phase::kNormal;
  Plan plan_;

  std::array<Demand, kPriorities> demand_{};
  Demand elsewhere_;  // What other sites do for this one.
  std::array<Totals, kPriorities> last_sent_{};
  std::array<Totals, kPriorities> last_totals_{};
  std::array<double, kPriorities> answer_length_{};
  double seen_seconds_ = 0;
  double minute_watts_ = 0;
  double ceiling_ = 0;

  double target_ = 0;
  double event_end_ = 0;
  double shortfall_ = 0;
  double settled_at_ = 0;  // When the last big change will have taken effect.
  double correction_ = 0;  // Measured power minus predicted power, slowly averaged.
};

}  // namespace ebb
