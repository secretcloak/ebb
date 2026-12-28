#include "ebb/hardware.hpp"

#include <algorithm>

#include "ebb/math.hpp"

namespace ebb {

double Hardware::at_clock(double full_watts, double clock) const {
  const double share = linear_share * clock + (1.0 - linear_share) * clock * clock * clock;
  return fixed_watts + (full_watts - fixed_watts) * share;
}

double Hardware::answering_watts(double running, double clock) const {
  double rise = 0.0;
  if (running > 0.0) {
    rise = 1.0 / (1.0 + ebb::pow(answering_midpoint / running, answering_steepness));
  }
  const double full = answering_low_watts + (answering_high_watts - answering_low_watts) * rise;
  return at_clock(full, clock);
}

double Hardware::prompt_reading_watts(double clock) const { return at_clock(prompt_watts, clock); }

double Hardware::answering_seconds(double running, double clock) const {
  const double crowding = std::min(1.0, running / compute_bound_running);
  const double needed = free_clock + (1.0 - free_clock) * crowding;
  return (round_seconds + seconds_per_running * running) * std::max(1.0, needed / clock);
}

double Hardware::prompt_seconds(double prompt_tokens, double clock) const {
  return seconds_per_prompt_token * prompt_tokens / clock;
}

}  // namespace ebb
