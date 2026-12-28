#include "ebb/network.hpp"

#include <algorithm>
#include <cmath>
#include <complex>
#include <limits>
#include <map>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

using Complex = std::complex<double>;

constexpr double kTolerance = 1e-8;  // Per unit, so about a watt.
// Usually 20 are enough. The closer to a collapse, the more it takes.
constexpr int kMostRounds = 1000;
constexpr std::size_t kNone = std::numeric_limits<std::size_t>::max();

struct Admittance {
  Complex from, across, to;
};

// The ratio is at the `from` end.
Admittance admittance(const Branch& branch) {
  const Complex series = 1.0 / Complex(branch.r, branch.x);
  const Complex end = series + Complex(0, branch.b / 2);
  return {end / (branch.ratio * branch.ratio), -series / branch.ratio, end};
}

}  // namespace

double PowerFlow::highest_loading(const NetworkConfig& network) const {
  double highest = 0;
  for (std::size_t l = 0; l < mva.size(); ++l) {
    if (network.branches[l].limit > 0) {
      highest = std::max(highest, mva[l] / network.branches[l].limit);
    }
  }
  return highest;
}

SparseFactors::SparseFactors(std::size_t size, std::span<const Entry> entries)
    : diagonal_(size), starts_{0} {
  // Eliminates the unknown with the fewest neighbors first, so that few new entries appear.
  std::vector<std::map<std::size_t, double>> neighbors(size);
  std::vector<double> pivots(size);
  for (const Entry& entry : entries) {
    if (entry.row == entry.column) {
      pivots[entry.row] += entry.value;
    } else {
      neighbors[entry.row][entry.column] += entry.value;
      neighbors[entry.column][entry.row] += entry.value;
    }
  }
  std::vector<char> done(size);
  std::vector<std::size_t> place(size);
  for (std::size_t k = 0; k < size; ++k) {
    std::size_t next = kNone;
    for (std::size_t i = 0; i < size; ++i) {
      if (!done[i] && (next == kNone || neighbors[i].size() < neighbors[next].size())) next = i;
    }
    if (!(pivots[next] > 0)) return;
    done[next] = true;
    place[next] = k;
    order_.push_back(next);
    diagonal_[k] = pivots[next];
    for (const auto& [i, value] : neighbors[next]) {
      const double factor = value / pivots[next];
      rows_.push_back(i);
      values_.push_back(factor);
      neighbors[i].erase(next);
      pivots[i] -= factor * value;
      for (const auto& [j, other] : neighbors[next]) {
        if (j != i) neighbors[i][j] -= factor * other;
      }
    }
    starts_.push_back(rows_.size());
  }
  for (std::size_t& row : rows_) row = place[row];
  usable_ = true;
}

void SparseFactors::solve(std::vector<double>& b) const {
  const std::size_t size = order_.size();
  std::vector<double> x(size);
  for (std::size_t k = 0; k < size; ++k) x[k] = b[order_[k]];
  for (std::size_t k = 0; k < size; ++k) {
    for (std::size_t e = starts_[k]; e < starts_[k + 1]; ++e) x[rows_[e]] -= values_[e] * x[k];
  }
  for (std::size_t k = size; k-- > 0;) {
    x[k] /= diagonal_[k];
    for (std::size_t e = starts_[k]; e < starts_[k + 1]; ++e) x[k] -= values_[e] * x[rows_[e]];
  }
  for (std::size_t k = 0; k < size; ++k) b[order_[k]] = x[k];
}

Network::Network(NetworkConfig config)
    : config_(std::move(config)), in_service_(config_.branches.size(), true) {
  const std::size_t buses = config_.buses.size();
  if (config_.reference >= buses) throw std::invalid_argument("network: no reference bus");
  for (const Branch& branch : config_.branches) {
    if (branch.from >= buses || branch.to >= buses || branch.from == branch.to || !(branch.x > 0) ||
        !(branch.r >= 0) || !(branch.ratio > 0)) {
      throw std::invalid_argument("network: a branch cannot be right");
    }
  }
  for (const Generator& generator : config_.generators) {
    if (generator.bus >= buses || !(generator.voltage > 0)) {
      throw std::invalid_argument("network: a generator cannot be right");
    }
  }
  if (!connected()) throw std::invalid_argument("network: it has several parts");
  for (std::size_t i = 0; i < buses; ++i) {
    place_.push_back(i == config_.reference ? kNone : i - (i > config_.reference ? 1 : 0));
  }
  factorize();
}

bool Network::connected() const {
  // Joins the buses at both ends of every branch.
  std::vector<std::size_t> group(config_.buses.size());
  for (std::size_t i = 0; i < group.size(); ++i) group[i] = i;
  const auto find = [&](std::size_t i) {
    while (group[i] != i) i = group[i] = group[group[i]];
    return i;
  };
  std::size_t parts = group.size();
  for (std::size_t l = 0; l < config_.branches.size(); ++l) {
    if (!in_service_[l]) continue;
    const std::size_t a = find(config_.branches[l].from);
    const std::size_t b = find(config_.branches[l].to);
    if (a != b) {
      group[a] = b;
      --parts;
    }
  }
  return parts == 1;
}

void Network::factorize() {
  std::vector<SparseFactors::Entry> entries;
  for (std::size_t l = 0; l < config_.branches.size(); ++l) {
    if (!in_service_[l]) continue;
    const Branch& branch = config_.branches[l];
    const std::size_t from = place_[branch.from];
    const std::size_t to = place_[branch.to];
    if (from != kNone) entries.push_back({from, from, 1 / branch.x});
    if (to != kNone) entries.push_back({to, to, 1 / branch.x});
    if (from != kNone && to != kNone) entries.push_back({from, to, -1 / branch.x});
  }
  angles_ = SparseFactors(config_.buses.size() - 1, entries);
}

void Network::set_in_service(std::size_t branch, bool in_service) {
  if (in_service_.at(branch) == static_cast<char>(in_service)) return;
  in_service_[branch] = in_service;
  if (!connected()) {
    in_service_[branch] = !in_service;
    throw std::invalid_argument("network: that would cut a part off");
  }
  factorize();
}

void Network::set_demand(std::size_t bus, double megawatts, double megavars) {
  config_.buses.at(bus).megawatts = megawatts;
  config_.buses[bus].megavars = megavars;
}

PowerFlow Network::flow(const std::vector<double>& generation) const {
  const std::size_t buses = config_.buses.size();
  const double base = config_.base_mva;
  if (generation.size() != config_.generators.size()) {
    throw std::invalid_argument("network: another number of generators");
  }
  PowerFlow flow;
  flow.voltage.assign(buses, 1);
  flow.angle.assign(buses, 0);
  flow.megawatts.assign(config_.branches.size(), 0);
  flow.mva.assign(config_.branches.size(), 0);
  flow.generation = generation;

  // Generators keep the voltage of their bus, and share the losses.
  std::vector<double> real(buses);
  std::vector<double> reactive(buses);
  std::vector<double> share(buses);
  std::vector<char> keeps_voltage(buses);
  std::vector<double> most(buses);  // Megavars per unit that the generators of a bus can give.
  std::vector<double> least(buses);
  double all = 0;
  double given = 0;
  for (std::size_t g = 0; g < generation.size(); ++g) {
    if (!(generation[g] > 0)) continue;
    const Generator& generator = config_.generators[g];
    keeps_voltage[generator.bus] = true;
    flow.voltage[generator.bus] = generator.voltage;
    real[generator.bus] += generation[g] / base;
    share[generator.bus] += generator.most;
    most[generator.bus] += generator.most_megavars / base;
    least[generator.bus] += generator.least_megavars / base;
    all += generator.most;
    given += generation[g] / base;
  }
  if (!(all > 0)) return flow;
  for (std::size_t i = 0; i < buses; ++i) {
    real[i] -= config_.buses[i].megawatts / base;
    reactive[i] -= config_.buses[i].megavars / base;
    given -= config_.buses[i].megawatts / base;
    share[i] /= all;
  }

  std::vector<Complex> own(buses);
  std::vector<Admittance> admittances;
  for (std::size_t i = 0; i < buses; ++i) {
    own[i] = Complex(config_.buses[i].shunt_megawatts, config_.buses[i].shunt_megavars) / base;
  }
  for (std::size_t l = 0; l < config_.branches.size(); ++l) {
    const Branch& branch = config_.branches[l];
    admittances.push_back(admittance(branch));
    if (!in_service_[l]) continue;
    own[branch.from] += admittances[l].from;
    own[branch.to] += admittances[l].to;
  }

  std::vector<std::size_t> place;  // Of every bus whose voltage is unknown.
  std::size_t unknown = 0;
  SparseFactors voltages;
  const auto factorize_voltages = [&] {
    place.assign(buses, kNone);
    unknown = 0;
    std::vector<SparseFactors::Entry> entries;
    for (std::size_t i = 0; i < buses; ++i) {
      if (keeps_voltage[i]) continue;
      place[i] = unknown++;
      entries.push_back({place[i], place[i], -own[i].imag()});
    }
    for (std::size_t l = 0; l < config_.branches.size(); ++l) {
      const std::size_t from = place[config_.branches[l].from];
      const std::size_t to = place[config_.branches[l].to];
      if (in_service_[l] && from != kNone && to != kNone) {
        entries.push_back({from, to, -admittances[l].across.imag()});
      }
    }
    voltages = SparseFactors(unknown, entries);
    return voltages.usable();
  };

  std::vector<Complex> phasor(buses);
  std::vector<Complex> taken(buses);  // Power that flows from each bus into the network.
  double missing = 0;                 // What the generators have to give on top.
  const auto look = [&] {
    for (std::size_t i = 0; i < buses; ++i) {
      phasor[i] = std::polar(flow.voltage[i], flow.angle[i]);
      taken[i] = own[i] * phasor[i];
    }
    for (std::size_t l = 0; l < config_.branches.size(); ++l) {
      if (!in_service_[l]) continue;
      const Branch& branch = config_.branches[l];
      taken[branch.from] += admittances[l].across * phasor[branch.to];
      taken[branch.to] += admittances[l].across * phasor[branch.from];
    }
    missing = -given;
    for (std::size_t i = 0; i < buses; ++i) {
      taken[i] = phasor[i] * std::conj(taken[i]);
      missing += taken[i].real();
    }
  };
  const auto worst = [&] {
    double error = 0;
    for (std::size_t i = 0; i < buses; ++i) {
      error = std::max(error, std::abs(real[i] + share[i] * missing - taken[i].real()));
      if (!keeps_voltage[i]) error = std::max(error, std::abs(reactive[i] - taken[i].imag()));
    }
    return error;
  };

  // Generators that cannot keep their voltage give what they can, and the voltage follows.
  const auto give_up = [&] {
    bool any = false;
    for (std::size_t i = 0; i < buses; ++i) {
      if (!keeps_voltage[i]) continue;
      const double needed = taken[i].imag() - reactive[i];
      const double given_here = std::clamp(needed, least[i], most[i]);
      if (std::abs(needed - given_here) < kTolerance) continue;
      keeps_voltage[i] = false;
      reactive[i] += given_here;
      any = true;
    }
    return any;
  };

  if (!factorize_voltages()) return flow;
  look();
  std::vector<double> step;
  for (; flow.rounds < kMostRounds; ++flow.rounds) {
    const double error = worst();
    if (!std::isfinite(error)) return flow;
    if (error < kTolerance) {
      if (!give_up()) {
        flow.solved = true;
        break;
      }
      if (!factorize_voltages()) return flow;
    }
    step.assign(buses - 1, 0);
    for (std::size_t i = 0; i < buses; ++i) {
      if (place_[i] == kNone) continue;
      step[place_[i]] = (real[i] + share[i] * missing - taken[i].real()) / flow.voltage[i];
    }
    angles_.solve(step);
    for (std::size_t i = 0; i < buses; ++i) {
      if (place_[i] != kNone) flow.angle[i] += step[place_[i]];
    }
    look();
    step.assign(unknown, 0);
    for (std::size_t i = 0; i < buses; ++i) {
      if (place[i] != kNone) step[place[i]] = (reactive[i] - taken[i].imag()) / flow.voltage[i];
    }
    voltages.solve(step);
    for (std::size_t i = 0; i < buses; ++i) {
      if (place[i] == kNone) continue;
      flow.voltage[i] += step[place[i]];
      if (!(flow.voltage[i] > 0.1)) return flow;  // The voltage has collapsed.
    }
    look();
  }
  if (!flow.solved) return flow;

  for (std::size_t l = 0; l < config_.branches.size(); ++l) {
    if (!in_service_[l]) continue;
    const Branch& branch = config_.branches[l];
    const Complex a = phasor[branch.from];
    const Complex b = phasor[branch.to];
    const Complex in = a * std::conj(admittances[l].from * a + admittances[l].across * b) * base;
    const Complex out = b * std::conj(admittances[l].to * b + admittances[l].across * a) * base;
    flow.megawatts[l] = in.real();
    flow.mva[l] = std::max(std::abs(in), std::abs(out));
    flow.losses += in.real() + out.real();
  }
  for (std::size_t g = 0; g < generation.size(); ++g) {
    if (generation[g] > 0) {
      flow.generation[g] += missing * base * config_.generators[g].most / all;
    }
  }
  return flow;
}

std::vector<double> Network::sensitivity(std::size_t bus, const std::vector<double>& shares) const {
  if (bus >= config_.buses.size() || shares.size() != config_.generators.size()) {
    throw std::invalid_argument("network: no such bus, or another number of generators");
  }
  double all = 0;
  for (const double share : shares) all += share;
  std::vector<double> angle(config_.buses.size() - 1);
  const auto add = [&](std::size_t i, double value) {
    if (place_[i] != kNone) angle[place_[i]] += value;
  };
  add(bus, -1);
  for (std::size_t g = 0; g < shares.size(); ++g) add(config_.generators[g].bus, shares[g] / all);
  angles_.solve(angle);
  const auto at = [&](std::size_t i) { return place_[i] == kNone ? 0 : angle[place_[i]]; };
  std::vector<double> more(config_.branches.size());
  for (std::size_t l = 0; l < more.size(); ++l) {
    const Branch& branch = config_.branches[l];
    if (in_service_[l]) more[l] = (at(branch.from) - at(branch.to)) / branch.x;
  }
  return more;
}

std::vector<double> Network::outage_shares(std::size_t out) const {
  std::vector<double> shares(config_.branches.size());
  if (!in_service_.at(out)) return shares;
  std::vector<double> angle(config_.buses.size() - 1);
  const Branch& failed = config_.branches[out];
  if (place_[failed.from] != kNone) angle[place_[failed.from]] = 1;
  if (place_[failed.to] != kNone) angle[place_[failed.to]] = -1;
  angles_.solve(angle);
  const auto at = [&](std::size_t i) { return place_[i] == kNone ? 0 : angle[place_[i]]; };
  // Of a megawatt that is sent from one end of it to the other, this part does not go through it.
  const double around = 1 - (at(failed.from) - at(failed.to)) / failed.x;
  if (around < 1e-9) return {};
  for (std::size_t l = 0; l < shares.size(); ++l) {
    const Branch& branch = config_.branches[l];
    if (in_service_[l]) shares[l] = (at(branch.from) - at(branch.to)) / branch.x / around;
  }
  shares[out] = -1;
  return shares;
}

}  // namespace ebb
