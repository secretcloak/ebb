// A power network: where power flows, how much each line carries, and what happens if one fails.
//
// The full equations of alternating current are solved with the fast decoupled method: angles
// follow from real power and voltages from reactive power, in turns, until both are right. Both
// turns solve a sparse symmetric system whose factors only change when a line does. So a network of
// hundreds of substations takes well under a millisecond, also in a browser.
#pragma once

#include <cstddef>
#include <span>
#include <vector>

namespace ebb {

// Everything here is per unit, except power in megawatts and megavars.
struct Bus {
  double megawatts = 0;  // Demand.
  double megavars = 0;
  double shunt_megawatts = 0;  // That a shunt takes at normal voltage.
  double shunt_megavars = 0;   // That it gives.
};

struct Branch {  // A line or a transformer.
  std::size_t from = 0;
  std::size_t to = 0;
  double r = 0;
  double x = 0;
  double b = 0;
  double ratio = 1;
  double limit = 0;  // In MVA. Zero: none is known.
};

struct Generator {
  std::size_t bus = 0;
  double voltage = 1;  // That it keeps at its bus while it runs, if that takes no more than this:
  double most_megavars = 1e9;
  double least_megavars = -1e9;
  double most = 0;  // In megawatts. If something is missing, all that run share it in proportion.
};

struct NetworkConfig {
  double base_mva = 100;
  std::size_t reference = 0;  // A bus with a generator that always runs.
  std::vector<Bus> buses;
  std::vector<Branch> branches;
  std::vector<Generator> generators;
};

struct PowerFlow {
  bool solved = false;
  int rounds = 0;
  std::vector<double> voltage;     // Of every bus, per unit.
  std::vector<double> angle;       // In radians.
  std::vector<double> megawatts;   // Into every branch at its `from` end.
  std::vector<double> mva;         // At the end where it is higher.
  std::vector<double> generation;  // Of every generator, with its share of what was missing.
  double losses = 0;

  // The highest share of its limit that any branch carries.
  double highest_loading(const NetworkConfig& network) const;
};

// Solves A x = b for a sparse symmetric positive definite matrix, again and again.
class SparseFactors {
 public:
  struct Entry {
    std::size_t row;
    std::size_t column;  // Any order. Each pair is given once, and entries add up.
    double value;
  };

  SparseFactors() = default;
  SparseFactors(std::size_t size, std::span<const Entry> entries);

  bool usable() const { return usable_; }
  void solve(std::vector<double>& b) const;
  std::size_t entries() const { return values_.size(); }  // Below the diagonal.

 private:
  bool usable_ = false;
  std::vector<std::size_t> order_;  // The original row of each row.
  std::vector<double> diagonal_;
  std::vector<std::size_t> starts_;  // The entries below the diagonal, column by column.
  std::vector<std::size_t> rows_;
  std::vector<double> values_;
};

class Network {
 public:
  explicit Network(NetworkConfig config);

  const NetworkConfig& config() const { return config_; }

  // Takes a branch out of service, or puts it back. Throws std::invalid_argument if a part of the
  // network would be cut off.
  void set_in_service(std::size_t branch, bool in_service);
  bool in_service(std::size_t branch) const { return in_service_[branch]; }

  void set_demand(std::size_t bus, double megawatts, double megavars);

  // Where power flows if the generators are told to give this much. Those with zero stand still.
  PowerFlow flow(const std::vector<double>& generation) const;

  // How many more megawatts flow into each branch at its `from` end for one more that a bus takes,
  // and that the generators bring in proportion to these shares. Without losses.
  std::vector<double> sensitivity(std::size_t bus, const std::vector<double>& shares) const;

  // The share of the power of `out` that each other branch gets if `out` fails. For `out` itself it
  // is -1. Empty if that would cut a part of the network off.
  std::vector<double> outage_shares(std::size_t out) const;

 private:
  void factorize();
  bool connected() const;

  NetworkConfig config_;
  std::vector<char> in_service_;
  std::vector<std::size_t> place_;  // Of every bus among the unknowns. The reference has none.
  SparseFactors angles_;
};

}  // namespace ebb
