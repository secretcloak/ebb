#include "ebb/network.hpp"

#include <doctest/doctest.h>

#include <cmath>
#include <cstddef>
#include <random>
#include <stdexcept>
#include <vector>

using ebb::Network;
using ebb::NetworkConfig;
using ebb::PowerFlow;
using ebb::SparseFactors;

namespace {

// Three buses in a triangle. The first has a generator, and the last one the demand.
NetworkConfig triangle(double megawatts, double megavars = 0) {
  NetworkConfig config;
  config.buses.resize(3);
  config.buses[2].megawatts = megawatts;
  config.buses[2].megavars = megavars;
  config.branches = {
      {0, 1, 0, 0.1, 0, 1, 100}, {1, 2, 0, 0.1, 0, 1, 100}, {0, 2, 0, 0.1, 0, 1, 100}};
  config.generators = {{0, 1.0, 1e9, -1e9, 500}};
  return config;
}

}  // namespace

TEST_CASE("sparse factors solve random symmetric systems") {
  std::mt19937 random(1);
  std::uniform_real_distribution<double> uniform(0.1, 1.0);
  for (const std::size_t size : {1, 2, 5, 40, 150}) {
    std::vector<SparseFactors::Entry> entries;
    std::vector<std::vector<double>> full(size, std::vector<double>(size));
    const auto add = [&](std::size_t i, std::size_t j, double value) {
      entries.push_back({i, j, value});
      full[i][j] += value;
      if (i != j) full[j][i] += value;
    };
    for (std::size_t i = 0; i < size; ++i) add(i, i, uniform(random));
    for (std::size_t k = 0; k < 2 * size && size > 1; ++k) {
      const std::size_t i = random() % size;
      const std::size_t j = random() % size;
      if (i == j) continue;
      const double value = uniform(random);
      add(i, i, value);
      add(j, j, value);
      add(i, j, -value);
    }
    const SparseFactors factors(size, entries);
    REQUIRE(factors.usable());
    std::vector<double> x(size);
    for (double& value : x) value = uniform(random);
    std::vector<double> b(size);
    for (std::size_t i = 0; i < size; ++i) {
      for (std::size_t j = 0; j < size; ++j) b[i] += full[i][j] * x[j];
    }
    factors.solve(b);
    for (std::size_t i = 0; i < size; ++i) CHECK(b[i] == doctest::Approx(x[i]).epsilon(1e-9));
  }
  CHECK_FALSE(SparseFactors(2, std::vector<SparseFactors::Entry>{{0, 0, 1}, {1, 1, 1}, {0, 1, 2}})
                  .usable());
}

TEST_CASE("power between two buses follows the textbook formula") {
  NetworkConfig config;
  config.buses.resize(2);
  config.buses[1].megawatts = 50;
  config.branches = {{0, 1, 0, 0.5, 0, 1, 100}};
  config.generators = {{0, 1.0, 1e9, -1e9, 500}, {1, 1.0, 1e9, -1e9, 0}};
  const PowerFlow flow = Network(config).flow({50, 0.001});
  REQUIRE(flow.solved);
  // P = sin(angle) / x, and the other end brings a thousandth of a megawatt.
  CHECK(flow.angle[0] - flow.angle[1] == doctest::Approx(std::asin(0.249995)).epsilon(1e-7));
  CHECK(flow.megawatts[0] == doctest::Approx(50).epsilon(1e-4));
  CHECK(flow.losses == doctest::Approx(0).epsilon(1e-6));
}

TEST_CASE("power splits over parallel ways, and all of it takes the last one") {
  Network network(triangle(90));
  PowerFlow flow = network.flow({90});
  REQUIRE(flow.solved);
  CHECK(flow.megawatts[2] == doctest::Approx(60).epsilon(0.01));
  CHECK(flow.megawatts[0] == doctest::Approx(30).epsilon(0.01));
  CHECK(flow.voltage[2] < 1);

  const std::vector<double> shares = network.outage_shares(2);
  CHECK(shares[0] == doctest::Approx(1));
  CHECK(shares[1] == doctest::Approx(1));
  const std::vector<double> more = network.sensitivity(2, {1});
  CHECK(more[2] == doctest::Approx(2.0 / 3));
  CHECK(more[0] == doctest::Approx(1.0 / 3));

  network.set_in_service(2, false);
  flow = network.flow({90});
  REQUIRE(flow.solved);
  CHECK(flow.megawatts[0] == doctest::Approx(90));
  CHECK(flow.megawatts[2] == 0);
  CHECK(network.outage_shares(0).empty());
  CHECK_THROWS_AS(network.set_in_service(0, false), std::invalid_argument);
  CHECK(network.in_service(0));
}

TEST_CASE("generators share what is missing, and losses add up") {
  NetworkConfig config = triangle(90, 20);
  for (ebb::Branch& branch : config.branches) branch.r = 0.02;
  config.generators = {{0, 1.02, 1e9, -1e9, 300}, {1, 1.01, 1e9, -1e9, 100}};
  const Network network(config);
  const PowerFlow flow = network.flow({40, 30});
  REQUIRE(flow.solved);
  CHECK(flow.losses > 0);
  CHECK(flow.generation[0] + flow.generation[1] == doctest::Approx(90 + flow.losses));
  CHECK(flow.generation[0] - 40 == doctest::Approx(3 * (flow.generation[1] - 30)).epsilon(1e-6));
  CHECK(flow.voltage[0] == 1.02);
  CHECK(flow.voltage[1] == 1.01);
}

TEST_CASE("a generator without enough reactive power cannot keep its voltage") {
  NetworkConfig config = triangle(90, 40);
  config.generators = {{0, 1.0, 1e9, -1e9, 300}, {2, 1.0, 1e9, -1e9, 100}};
  const PowerFlow strong = Network(config).flow({60, 30});
  REQUIRE(strong.solved);
  CHECK(strong.voltage[2] == 1.0);
  config.generators[1].most_megavars = 10;
  const PowerFlow weak = Network(config).flow({60, 30});
  REQUIRE(weak.solved);
  CHECK(weak.voltage[2] < 1.0);
  // It is the same as if the ten megavars were missing in the demand.
  config = triangle(60, 30);
  const PowerFlow same = Network(config).flow({60});
  CHECK(weak.voltage[2] == doctest::Approx(same.voltage[2]).epsilon(1e-6));
}

TEST_CASE("a demand that no voltage can carry has no solution") {
  CHECK_FALSE(Network(triangle(3000, 1000)).flow({3000}).solved);
}

TEST_CASE("close to the most that a line can carry there is still an answer") {
  // Without resistance or reactive demand, a line of 0.1 carries at most five per unit.
  NetworkConfig config;
  config.buses.resize(2);
  config.branches = {{0, 1, 0, 0.1, 0, 1, 1000}};
  config.generators = {{0, 1.0, 1e9, -1e9, 1000}};
  for (const double megawatts : {450.0, 490.0, 499.0}) {
    config.buses[1].megawatts = megawatts;
    const PowerFlow flow = Network(config).flow({megawatts});
    CAPTURE(megawatts);
    REQUIRE(flow.solved);
    const double angle = megawatts / 1000;
    CHECK(flow.voltage[1] ==
          doctest::Approx(std::sqrt(0.5 + std::sqrt(0.25 - angle * angle))).epsilon(1e-6));
  }
  config.buses[1].megawatts = 501;
  CHECK_FALSE(Network(config).flow({501}).solved);
}
