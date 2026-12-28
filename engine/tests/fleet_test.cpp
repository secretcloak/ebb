#include "ebb/fleet.hpp"

#include <doctest/doctest.h>

#include <cmath>
#include <vector>

#include "ebb/histogram.hpp"
#include "test_replay.hpp"

using ebb::Fleet;
using ebb::FleetConfig;
using ebb::Histogram;
using ebb::Priority;

TEST_CASE("percentiles are close to the exact ones") {
  Histogram histogram;
  for (int i = 1; i <= 100'000; ++i) histogram.add(i / 1000.0);
  CHECK(histogram.count() == 100'000);
  CHECK(histogram.mean() == doctest::Approx(50.0005));
  for (const double q : {0.01, 0.5, 0.95, 0.99}) {
    CHECK(histogram.quantile(q) == doctest::Approx(100.0 * q).epsilon(0.012));
  }
  Histogram empty;
  CHECK(empty.quantile(0.5) == 0.0);
}

TEST_CASE("no request is lost, and power stays between idle and full") {
  FleetConfig config;
  config.servers = 20;
  config.traffic_scale = 5;
  Fleet fleet(config, steady_replay(20), kReplayStart);
  double highest = 0;
  for (int minute = 0; minute < 10; ++minute) {
    const double watts = fleet.advance(60);
    CHECK(watts >= 20 * config.hardware.idle_watts);
    CHECK(watts <= 20 * config.hardware.prompt_watts);
    highest = std::max(highest, watts);
  }
  std::uint64_t arrived = 0;
  std::uint64_t answered = 0;
  for (const auto p : {Priority::kUrgent, Priority::kStandard, Priority::kFlexible}) {
    arrived += fleet.quality(p).arrived;
    answered += fleet.quality(p).total.count();
  }
  CHECK(arrived == 60 * 20 * 5);
  CHECK(answered + static_cast<std::uint64_t>(fleet.unfinished()) == arrived);
  CHECK(highest > 20 * config.hardware.answering_low_watts * 0.8);
}

TEST_CASE("a copy is an exact twin") {
  FleetConfig config;
  config.servers = 10;
  Fleet fleet(config, steady_replay(20), kReplayStart);
  fleet.advance(100);
  Fleet twin = fleet;
  for (int i = 0; i < 20; ++i) CHECK(fleet.advance(5) == twin.advance(5));
  CHECK(fleet.quality(Priority::kUrgent).total.mean() ==
        twin.quality(Priority::kUrgent).total.mean());
}
