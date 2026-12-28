// The building around the machines: what it loses on the way to them, and what it takes to cool
// them.
//
// Every watt that a machine draws turns into heat, and water carries the heat to chillers. They
// only notice a change once the water has come around, and the water itself stores heat. So cooling
// follows the machines minutes later, in both directions.
#pragma once

#include <cstddef>
#include <vector>

namespace ebb {

struct BuildingConfig {
  double rated_watts = 0;  // The most that all machines draw. Zero: the sum of all their maxima.

  // Transformers, power supplies with batteries, and cables.
  double fixed_loss = 0.02;  // As a share of rated power, whatever the load.
  double loss_share = 0.04;  // Of the power of the machines.

  double pump_share = 0.03;    // Pumps and fans that never stop, as a share of rated power.
  double heat_per_watt = 5.5;  // Heat that a chiller moves with one watt.
  double delay_seconds = 60;   // Until warmer water reaches the sensors of the chillers.
  double water_joules_per_kelvin = 84;  // Heat stored for every watt of rated power: 20 kg per kW.
  double band_kelvin = 5;               // The water is this much warmer at full load than at none.
  double unload_seconds = 120;          // In which chillers go from full to no power, or back.
  double most_warmer_kelvin = 4;        // How much warmer the water may be during a grid event.
};

// Average power, in watts.
struct BuildingPower {
  double losses = 0;
  double cooling = 0;

  double total() const { return losses + cooling; }
};

class Building {
 public:
  // Throws std::invalid_argument if a number makes no sense. `rated_watts` has to be given.
  explicit Building(const BuildingConfig& config);

  // Runs for `seconds`, a multiple of 0.1, in which the machines draw `machines` watts.
  BuildingPower advance(double seconds, double machines);

  // Lets the water get this much warmer than usual, within what is allowed.
  void allow_warmer(double kelvin);
  double allowed_warmer() const { return allowed_; }

  // As if the machines had drawn this much for hours.
  void settle(double machines);

  // How much warmer the water is than it would be without any load.
  double water_kelvin() const { return water_; }

  // What the building draws in the long run while the machines draw this much.
  static BuildingPower steady(const BuildingConfig& config, double machines);

  const BuildingConfig& config() const { return config_; }

 private:
  double heat_at_rated() const;

  BuildingConfig config_;
  double water_ = 0;
  double removed_ = 0;  // Heat that the chillers take out of the water, in watts.
  double allowed_ = 0;
  std::vector<double> sensed_;  // The temperatures on their way to the sensors, a ring.
  std::size_t newest_ = 0;
  bool started_ = false;
};

// Follows how warm the water is, from the measured power alone.
//
// The power of the chillers tells it only once they have caught up with a change, which takes
// minutes. Until then this adds up the heat that the machines make and the chillers move.
class WaterWatch {
 public:
  explicit WaterWatch(const BuildingConfig& config) : config_(config) {}

  // `allowed` is how much warmer than usual the water may get, and `scale` the power that cooling
  // takes, as a multiple of the usual one.
  void see(double seconds, double machines, double cooling, double allowed, double scale);

  // How much warmer the water is than it would be without any load.
  double kelvin() const { return kelvin_; }
  void start_at(double kelvin) { kelvin_ = kelvin; }

 private:
  BuildingConfig config_;
  double kelvin_ = -1;  // Not known yet.
  double removed_ = 0;
};

}  // namespace ebb
