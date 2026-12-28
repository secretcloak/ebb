#include "ebb/building.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <cmath>
#include <stdexcept>

using ebb::Building;
using ebb::BuildingConfig;
using ebb::BuildingPower;

namespace {

BuildingConfig megawatt() {
  BuildingConfig config;
  config.rated_watts = 1e6;
  return config;
}

// The first second in which cooling has made this share of the way to its new level.
int seconds_until(Building& building, double machines, double share) {
  const double before = building.advance(1, machines).cooling;
  const double after = Building::steady(building.config(), machines).cooling;
  for (int i = 2; i < 7200; ++i) {
    const double now = building.advance(1, machines).cooling;
    if ((now - before) / (after - before) >= share) return i;
  }
  return 7200;
}

}  // namespace

TEST_CASE("a building that runs evenly draws what is expected of it") {
  Building building{megawatt()};
  const BuildingPower first = building.advance(1, 8e5);
  building.advance(7200, 8e5);
  const BuildingPower last = building.advance(1, 8e5);
  const BuildingPower steady = Building::steady(megawatt(), 8e5);
  CHECK(first.total() == doctest::Approx(steady.total()));
  CHECK(last.total() == doctest::Approx(steady.total()));
  CHECK(steady.losses == doctest::Approx(0.02e6 + 0.04 * 8e5));
  CHECK(steady.cooling == doctest::Approx(0.03e6 + (8e5 + steady.losses) / 5.5));
}

TEST_CASE("cooling follows the machines minutes later") {
  Building building{megawatt()};
  building.settle(9e5);
  const double before = building.advance(60, 9e5).cooling;
  CHECK(building.advance(55, 6e5).cooling == doctest::Approx(before));
  CHECK(building.advance(1, 6e5).losses == doctest::Approx(0.02e6 + 0.04 * 6e5));

  Building down{megawatt()};
  down.settle(9e5);
  const int most = seconds_until(down, 6e5, 0.63);
  CHECK(most > 5 * 60);
  CHECK(most < 10 * 60);
  CHECK(seconds_until(down, 9e5, 0.9) < 30 * 60);
}

TEST_CASE("the water settles without swinging") {
  Building building{megawatt()};
  building.settle(9e5);
  const double low = Building::steady(megawatt(), 5e5).cooling;
  for (int i = 0; i < 7200; ++i) CHECK_GE(building.advance(1, 5e5).cooling, 0.985 * low);
  CHECK(building.advance(1, 5e5).cooling == doctest::Approx(low).epsilon(0.001));
}

TEST_CASE("warmer water lets the chillers rest, and has to be paid back") {
  Building building{megawatt()};
  building.settle(9e5);
  const double usual = building.advance(60, 9e5).cooling;
  building.allow_warmer(4);
  double saved = 0;
  double lowest = usual;
  for (int i = 0; i < 7200; ++i) {
    const double now = building.advance(1, 9e5).cooling;
    saved += usual - now;
    lowest = std::min(lowest, now);
  }
  CHECK(lowest < 0.45 * usual);
  // The heat is in the water now: 4 K, for 84 J per kelvin and watt.
  CHECK(saved == doctest::Approx(4 * 84e6 / 5.5).epsilon(0.02));
  CHECK(building.advance(1, 9e5).cooling == doctest::Approx(usual).epsilon(0.001));

  building.allow_warmer(0);
  double paid = 0;
  for (int i = 0; i < 7200; ++i) paid += building.advance(1, 9e5).cooling - usual;
  CHECK(paid == doctest::Approx(saved).epsilon(0.02));
}

TEST_CASE("the water never gets warmer than allowed") {
  Building building{megawatt()};
  building.allow_warmer(100);
  CHECK(building.allowed_warmer() == 4);
  building.settle(1e6);
  for (int i = 0; i < 3600; ++i) {
    building.advance(1, 1e6);
    CHECK_LE(building.water_kelvin(), 9.01);
  }
}

TEST_CASE("a building without a size is refused") {
  CHECK_THROWS_AS(Building{BuildingConfig{}}, std::invalid_argument);
  BuildingConfig config = megawatt();
  config.delay_seconds = -1;
  CHECK_THROWS_AS(Building{config}, std::invalid_argument);
}

TEST_CASE("the warmth of the water is known while the chillers still follow") {
  ebb::BuildingConfig config;
  config.rated_watts = 2e6;
  Building building(config);
  ebb::WaterWatch watch(config);
  building.settle(1.6e6);
  double furthest = 0;
  for (int second = 0; second < 5400; ++second) {
    const double machines = second < 600 ? 1.6e6 : second < 3000 ? 1.1e6 : 1.4e6;
    const double allowed = second < 600 ? 0.0 : second < 1800 ? 3.0 : second < 1860 ? 1.0 : 4.0;
    building.allow_warmer(allowed);
    const ebb::BuildingPower power = building.advance(1, machines);
    watch.see(1, machines, power.cooling, allowed, 1.0);
    furthest = std::max(furthest, std::abs(watch.kelvin() - building.water_kelvin()));
  }
  CHECK(furthest < 0.35);
}
