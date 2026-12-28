#include "ebb/bids.hpp"

#include <doctest/doctest.h>

#include <cstddef>
#include <random>
#include <vector>

using ebb::Bid;
using ebb::divide;
using ebb::Division;

TEST_CASE("the cheapest watts go first, wherever they are") {
  const std::vector<std::vector<Bid>> sites{{{100, 0}, {80, 20}, {50, 200}},
                                            {{200, 0}, {150, 100}, {140, 500}}};
  // Twenty watts at a price of 1, then up to fifty at 2.
  const Division some = divide(270, sites);
  CHECK(some.watts[0] == doctest::Approx(80));
  CHECK(some.watts[1] == doctest::Approx(190));
  CHECK(some.price == doctest::Approx(2));
  CHECK(some.missing == 0);
  CHECK(divide(300, sites).watts == std::vector<double>{100, 200});
  CHECK(divide(300, sites).price == 0);
  const Division all = divide(150, sites);
  CHECK(all.watts == std::vector<double>{50, 140});
  CHECK(all.missing == doctest::Approx(40));
}

TEST_CASE("bids that nobody would use do not count") {
  // Less power for less loss, and a bump above the straight line.
  const std::vector<std::vector<Bid>> sites{{{60, 40}, {100, 5}, {90, 3}, {75, 39}}, {}};
  const Division division = divide(75, sites);
  CHECK(division.watts[0] == doctest::Approx(75));
  CHECK(division.watts[1] == 0);
  CHECK(division.price == doctest::Approx(37.0 / 30));
}

TEST_CASE("what costs nothing is only taken as far as it is needed") {
  const std::vector<std::vector<Bid>> sites{{{100, 0}, {80, 0}, {50, 90}}, {{100, 0}, {60, 40}}};
  const Division division = divide(190, sites);
  CHECK(division.watts[0] == doctest::Approx(90));
  CHECK(division.watts[1] == doctest::Approx(100));
  CHECK(division.price == 0);
}

TEST_CASE("no other division loses less") {
  std::mt19937 random(3);
  std::uniform_real_distribution<double> uniform(0.1, 1);
  for (int round = 0; round < 50; ++round) {
    // Convex curves with bids at every watt.
    std::vector<std::vector<Bid>> sites(3);
    for (std::vector<Bid>& bids : sites) {
      double price = 0;
      double lost = 0;
      for (int watts = 20; watts >= 0; --watts) {
        bids.push_back({static_cast<double>(watts), lost});
        price += uniform(random);
        lost += price;
      }
    }
    const Division division = divide(31, sites);
    const auto lost = [&](int a, int b, int c) {
      return sites[0][static_cast<std::size_t>(20 - a)].lost +
             sites[1][static_cast<std::size_t>(20 - b)].lost +
             sites[2][static_cast<std::size_t>(20 - c)].lost;
    };
    double best = 1e9;
    for (int a = 0; a <= 20; ++a) {
      for (int b = 0; a + b <= 31 && b <= 20; ++b) {
        if (31 - a - b <= 20) best = std::min(best, lost(a, b, 31 - a - b));
      }
    }
    const auto whole = [&](std::size_t i) { return static_cast<int>(division.watts[i] + 0.5); };
    CHECK(lost(whole(0), whole(1), whole(2)) == doctest::Approx(best));
  }
}
