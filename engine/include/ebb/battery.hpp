// A battery next to the machines. Its inverter watches the meter of the whole site, so it can fill
// a gap within a second, while the machines are still slowing down.
#pragma once

#include <limits>

namespace ebb {

struct BatteryConfig {
  double most_watts = 0;         // That it can give or take.
  double capacity_joules = 0;    // From empty to full.
  double lowest_share = 0.1;     // It is never emptied further, because that wears it out.
  double highest_share = 0.9;    // Nor charged further.
  double one_way_share = 0.954;  // Of the energy that is left after going in, and after coming out.
  double own_share = 0.02;       // What it needs for itself all the time, of `most_watts`.
  double charging_share = 0.5;   // Of `most_watts`, so that it is charged gently.
};

// The levels between which the battery does nothing.
struct BatteryOrder {
  double cover_above = std::numeric_limits<double>::infinity();  // Gives what the site draws above.
  double charge_below = 0;                                       // Takes what is free below.

  bool operator==(const BatteryOrder&) const = default;
};

class Battery {
 public:
  // Starts full. Throws std::invalid_argument if a number makes no sense.
  explicit Battery(const BatteryConfig& config);

  // Runs for `seconds` in which the rest of the site draws `others` watts. Returns the average
  // power that the battery adds to that: more than zero while it charges, less while it helps.
  double advance(double seconds, double others);

  void obey(const BatteryOrder& order) { order_ = order; }
  const BatteryOrder& order() const { return order_; }

  // Energy that it can still give.
  double left_joules() const;
  bool full() const;

  const BatteryConfig& config() const { return config_; }

 private:
  BatteryConfig config_;
  BatteryOrder order_;
  double stored_;  // In joules.
};

}  // namespace ebb
