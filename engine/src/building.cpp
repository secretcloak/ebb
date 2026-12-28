#include "ebb/building.hpp"

#include <algorithm>
#include <cmath>
#include <stdexcept>

namespace ebb {
namespace {

constexpr double kTick = 0.1;

// Chillers can take out a little more heat than the machines make at full load.
constexpr double kReserve = 1.1;

double heat(const BuildingConfig& config, double machines) {
  return machines * (1 + config.loss_share) + config.fixed_loss * config.rated_watts;
}

// The chillers have caught up if they change by less than this share of their highest speed. Then
// the water can be read from their power, and errors fade in about this many seconds.
constexpr double kSettled = 0.25;
constexpr double kFadeSeconds = 120;

}  // namespace

Building::Building(const BuildingConfig& config) : config_(config) {
  if (!(config.rated_watts > 0) || !(config.heat_per_watt > 0) || !(config.band_kelvin > 0) ||
      !(config.water_joules_per_kelvin > 0) || !(config.unload_seconds > 0)) {
    throw std::invalid_argument("building: these numbers must be greater than zero");
  }
  if (!(config.fixed_loss >= 0) || !(config.loss_share >= 0) || !(config.pump_share >= 0) ||
      !(config.delay_seconds >= 0) || !(config.most_warmer_kelvin >= 0)) {
    throw std::invalid_argument("building: no number may be less than zero");
  }
  sensed_.resize(static_cast<std::size_t>(std::lround(config.delay_seconds / kTick)) + 1);
}

double Building::heat_at_rated() const { return heat(config_, config_.rated_watts); }

BuildingPower Building::steady(const BuildingConfig& config, double machines) {
  const double losses = heat(config, machines) - machines;
  return {losses,
          config.pump_share * config.rated_watts + heat(config, machines) / config.heat_per_watt};
}

void Building::settle(double machines) {
  removed_ = heat(config_, machines);
  water_ = allowed_ + config_.band_kelvin * removed_ / heat_at_rated();
  std::fill(sensed_.begin(), sensed_.end(), water_);
  started_ = true;
}

void Building::allow_warmer(double kelvin) {
  allowed_ = std::clamp(kelvin, 0.0, config_.most_warmer_kelvin);
}

BuildingPower Building::advance(double seconds, double machines) {
  if (!started_) settle(machines);
  const double full = heat_at_rated();
  const double made = heat(config_, machines);
  const double stored = config_.water_joules_per_kelvin * config_.rated_watts;
  const double step = full * kTick / config_.unload_seconds;
  const auto ticks = std::lround(seconds / kTick);
  double chillers = 0;
  for (long i = 0; i < ticks; ++i) {
    const double seen = sensed_[(newest_ + 1) % sensed_.size()];  // The oldest one.
    const double wanted =
        std::clamp(full * (seen - allowed_) / config_.band_kelvin, 0.0, kReserve * full);
    removed_ += std::clamp(wanted - removed_, -step, step);
    water_ += (made - removed_) * kTick / stored;
    newest_ = (newest_ + 1) % sensed_.size();
    sensed_[newest_] = water_;
    chillers += removed_ / config_.heat_per_watt;
  }
  return {made - machines, config_.pump_share * config_.rated_watts +
                               (ticks > 0 ? chillers / static_cast<double>(ticks) : 0.0)};
}

void WaterWatch::see(double seconds, double machines, double cooling, double allowed,
                     double scale) {
  if (seconds <= 0) return;
  const double full = heat(config_, config_.rated_watts);
  const double pumps = scale * config_.pump_share * config_.rated_watts;
  const double removed = std::max(0.0, cooling - pumps) * config_.heat_per_watt / scale;
  const double told = allowed + config_.band_kelvin * removed / full;
  if (kelvin_ < 0) {
    kelvin_ = told;
  } else {
    const double stored = config_.water_joules_per_kelvin * config_.rated_watts;
    kelvin_ += (heat(config_, machines) - removed) * seconds / stored;
    const bool settled =
        std::abs(removed - removed_) < kSettled * full * seconds / config_.unload_seconds;
    if (settled && removed > 0 && removed < full) {
      kelvin_ += std::min(1.0, seconds / kFadeSeconds) * (told - kelvin_);
    }
  }
  removed_ = removed;
}

}  // namespace ebb
