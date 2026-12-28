#include "ebb/controller.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <array>
#include <cstdint>
#include <vector>

#include "test_replay.hpp"

using ebb::Controller;
using ebb::Fleet;
using ebb::FleetConfig;
using ebb::Phase;
using ebb::Priority;

namespace {

constexpr std::array kAll{Priority::kUrgent, Priority::kStandard, Priority::kFlexible};

struct Trial {
  FleetConfig config = [] {
    FleetConfig c;
    c.servers = 50;
    c.traffic_scale = 4;
    return c;
  }();
  Fleet fleet{config, steady_replay(120), kReplayStart};
  Controller controller{{}, config};

  // Returns the power of every second.
  std::vector<double> run(int seconds) {
    std::vector<double> watts;
    for (int i = 0; i < seconds; ++i) {
      watts.push_back(fleet.advance(1));
      controller.step(fleet, watts.back());
    }
    return watts;
  }
};

double mean(const std::vector<double>& values, std::size_t first, std::size_t count) {
  double sum = 0;
  for (std::size_t i = first; i < first + count; ++i) sum += values[i];
  return sum / static_cast<double>(count);
}

}  // namespace

TEST_CASE("an event is met in a minute, held, and recovered from without a new peak") {
  Trial trial;
  const std::vector<double> before = trial.run(600);
  const double usual = mean(before, 300, 300);
  const double target = 0.75 * usual;
  Fleet twin = trial.fleet;
  trial.fleet.clear_quality();
  twin.clear_quality();

  trial.controller.start_event(trial.fleet, target, 1200);
  std::vector<double> during = trial.run(1190);
  CHECK(trial.controller.phase() == Phase::kEvent);
  CHECK(trial.controller.shortfall_watts() == 0);
  CHECK(trial.fleet.held() > 0);
  CHECK(trial.fleet.asleep() > 0);
  for (const double watts : trial.run(10)) during.push_back(watts);
  CHECK(*std::min_element(during.begin(), during.begin() + 60) <= target);
  for (std::size_t i = 60; i + 300 <= during.size(); i += 60) CHECK(mean(during, i, 300) <= target);

  twin.advance(1200);
  const auto slowest = [](const Fleet& fleet) {
    return fleet.quality(Priority::kUrgent).total.quantile(0.99);
  };
  CHECK(slowest(trial.fleet) <= 1.3 * slowest(twin));

  const std::vector<double> after = trial.run(2400);
  CHECK(trial.controller.phase() == Phase::kNormal);
  CHECK(trial.fleet.held() == 0);
  CHECK(trial.fleet.asleep() == 0);
  for (std::size_t i = 0; i + 60 <= after.size(); i += 10) {
    CHECK(mean(after, i, 60) <= 1.03 * trial.controller.ceiling_watts());
  }
}

TEST_CASE("an impossible target is reported, not hidden") {
  Trial trial;
  trial.run(300);
  trial.controller.start_event(trial.fleet, 20'000, 600);
  trial.run(120);
  CHECK(trial.controller.phase() == Phase::kEvent);
  CHECK(trial.controller.shortfall_watts() > 5'000);
  // The controller still protects urgent requests.
  CHECK(trial.controller.plan().urgent_slowdown <= 1.21);
}

TEST_CASE("no request is lost while pools change, servers sleep and work is held") {
  Trial trial;
  trial.run(120);
  trial.controller.start_event(trial.fleet, 70'000, 900);
  trial.run(400);
  trial.controller.end_event();
  CHECK(trial.controller.phase() == Phase::kRecovery);
  trial.run(100);
  trial.controller.start_event(trial.fleet, 60'000, 900);
  trial.run(300);
  std::uint64_t arrived = 0;
  std::uint64_t answered = 0;
  for (const Priority p : kAll) {
    arrived += trial.fleet.quality(p).arrived;
    answered += trial.fleet.quality(p).total.count();
  }
  CHECK(arrived == 920 * 48);
  CHECK(answered + static_cast<std::uint64_t>(trial.fleet.unfinished()) == arrived);
}

TEST_CASE("a rack that fails during an event costs neither the promise nor a request") {
  Trial trial;
  const double target = 0.8 * mean(trial.run(600), 300, 300);
  trial.controller.start_event(trial.fleet, target, 1800);
  trial.run(300);
  Fleet copy = trial.fleet;
  trial.fleet.break_servers(0, 8);  // These were answering urgent requests.
  CHECK(trial.fleet.working() == 42);
  CHECK(trial.fleet.unfinished() == copy.unfinished());
  trial.run(120);
  const std::vector<double> after = trial.run(600);
  for (std::size_t i = 0; i + 300 <= after.size(); i += 60) CHECK(mean(after, i, 300) <= target);
  CHECK(trial.controller.plan().urgent_servers <= 42);

  trial.fleet.repair();
  CHECK(trial.fleet.working() == 50);
  trial.run(600);
  std::uint64_t arrived = 0;
  std::uint64_t answered = 0;
  for (const Priority p : kAll) {
    arrived += trial.fleet.quality(p).arrived;
    answered += trial.fleet.quality(p).total.count();
  }
  CHECK(answered + static_cast<std::uint64_t>(trial.fleet.unfinished()) == arrived);
  CHECK_THROWS(trial.fleet.break_servers(0, 49));
  CHECK_THROWS(trial.fleet.break_servers(45, 10));
}

TEST_CASE("pools that do not fit are refused") {
  Trial trial;
  ebb::Settings settings;
  settings.pooled = true;
  settings.urgent_servers = 40;
  settings.standard_servers = 20;
  CHECK_THROWS(trial.fleet.apply(settings));
}
