#include "ebb/battery.hpp"

#include <doctest/doctest.h>

#include <stdexcept>

using ebb::Battery;
using ebb::BatteryConfig;

namespace {

// Half a megawatt for a quarter of an hour.
BatteryConfig half_megawatt() {
  BatteryConfig config;
  config.most_watts = 5e5;
  config.capacity_joules = 5e5 * 900;
  return config;
}

constexpr double kOwn = 0.02 * 5e5;

}  // namespace

TEST_CASE("a battery covers what is above the limit in the same second") {
  Battery battery{half_megawatt()};
  CHECK(battery.full());
  CHECK(battery.advance(1, 9e5) == doctest::Approx(kOwn));
  battery.obey({8e5, 0});
  for (int i = 0; i < 60; ++i) CHECK(9e5 + battery.advance(1, 9e5) == doctest::Approx(8e5));
  CHECK_FALSE(battery.full());
  // It has no more power than that.
  CHECK(2e6 + battery.advance(1, 2e6) == doctest::Approx(1.5e6 + kOwn));
}

TEST_CASE("a battery runs empty and says so before") {
  Battery battery{half_megawatt()};
  battery.obey({0, 0});
  const double usable = 0.8 * 5e5 * 900 * 0.954;
  CHECK(battery.left_joules() == doctest::Approx(usable));
  double given = 0;
  for (int i = 0; i < 900; ++i) given += 1e6 + kOwn - (1e6 + battery.advance(1, 1e6));
  CHECK(given == doctest::Approx(usable));
  CHECK(battery.left_joules() == doctest::Approx(0));
  CHECK(battery.advance(1, 1e6) == doctest::Approx(kOwn));
}

TEST_CASE("a battery charges only where there is room, and loses a tenth on the way") {
  Battery battery{half_megawatt()};
  battery.obey({0, 0});
  double given = 0;
  for (int i = 0; i < 600; ++i) given += kOwn - battery.advance(1, 3e5);
  battery.obey({1e6, 9e5});
  CHECK(8.5e5 + battery.advance(1, 8.5e5) == doctest::Approx(9e5));
  CHECK(battery.advance(1, 9.5e5) == doctest::Approx(kOwn));
  double taken = 0.5e5 - kOwn;
  for (int i = 0; i < 3600; ++i) {
    const double now = battery.advance(1, 1e5) - kOwn;
    CHECK_LE(now, 0.5 * 5e5 + 1e-6);
    taken += now;
  }
  CHECK(battery.full());
  CHECK(given / taken == doctest::Approx(0.91).epsilon(0.002));
}

TEST_CASE("a battery without energy is refused") {
  CHECK_THROWS_AS(Battery{BatteryConfig{}}, std::invalid_argument);
  BatteryConfig config = half_megawatt();
  config.lowest_share = 0.95;
  CHECK_THROWS_AS(Battery{config}, std::invalid_argument);
}
