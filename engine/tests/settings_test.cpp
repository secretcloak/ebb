#include "ebb/settings.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <stdexcept>
#include <vector>

using ebb::duties;
using ebb::Duty;
using ebb::Settings;

namespace {

Settings three_pools() {
  Settings settings;
  settings.pooled = true;
  settings.urgent_servers = 3;
  settings.standard_servers = 2;
  settings.flexible_servers = 1;
  settings.standard_clock = 0.7;
  settings.flexible_clock = 0.6;
  settings.draining_clock = 0.5;
  settings.sleeping_servers = 2;
  return settings;
}

int sleepers(const std::vector<Duty>& all) {
  return static_cast<int>(std::count_if(all.begin(), all.end(), [](auto& d) { return d.sleeps; }));
}

}  // namespace

TEST_CASE("on a normal day every server takes everything at full speed") {
  for (const Duty& duty : duties({}, std::vector<bool>(4, false))) {
    CHECK(duty.takes == std::array{true, true, true});
    CHECK(duty.clock == 1.0);
    CHECK_FALSE(duty.sleeps);
  }
}

TEST_CASE("each pool gets its own requests and clock, and only unused servers sleep") {
  const std::vector<Duty> all = duties(three_pools(), std::vector<bool>(10, false));
  for (const std::size_t i : {0, 1, 2}) {
    CHECK(all[i].takes == std::array{true, false, false});
    CHECK(all[i].clock == 1.0);
  }
  for (const std::size_t i : {3, 4, 5, 6}) {
    CHECK(all[i].takes == std::array{false, false, false});
    CHECK(all[i].clock == 0.5);
  }
  CHECK(all[7].takes == std::array{false, false, true});
  CHECK(all[7].clock == 0.6);
  for (const std::size_t i : {8, 9}) {
    CHECK(all[i].takes == std::array{false, true, false});
    CHECK(all[i].clock == 0.7);
  }
  CHECK(sleepers(all) == 2);
  for (const std::size_t i : {0, 1, 2, 7, 8, 9}) CHECK_FALSE(all[i].sleeps);
}

TEST_CASE("a server follows the clock of the most urgent requests that it takes") {
  Settings settings = three_pools();
  settings.urgent_clock = 0.9;
  std::vector<Duty> all = duties(settings, std::vector<bool>(10, false));
  CHECK(all[0].clock == 0.9);
  CHECK(all[9].clock == 0.7);
  settings.pooled = false;
  all = duties(settings, std::vector<bool>(10, false));
  for (const Duty& duty : all) {
    CHECK(duty.clock == 0.9);
    CHECK_FALSE(duty.sleeps);
  }
}

TEST_CASE("without a flexible pool, standard servers take flexible requests") {
  Settings settings = three_pools();
  settings.flexible_servers = 0;
  const std::vector<Duty> all = duties(settings, std::vector<bool>(10, false));
  CHECK(all[8].takes == std::array{false, true, true});
  CHECK(all[8].clock == 0.7);
}

TEST_CASE("servers that sleep already are the first to stay asleep") {
  std::vector<bool> resting(10, false);
  resting[3] = resting[6] = true;
  const std::vector<Duty> all = duties(three_pools(), resting);
  CHECK(all[3].sleeps);
  CHECK(all[6].sleeps);
  CHECK(sleepers(all) == 2);
}

TEST_CASE("pools that do not fit are refused") {
  CHECK_THROWS_AS(duties(three_pools(), std::vector<bool>(5, false)), std::invalid_argument);
  Settings nobody = three_pools();
  nobody.urgent_servers = 0;
  CHECK_THROWS_AS(duties(nobody, std::vector<bool>(10, false)), std::invalid_argument);
}

TEST_CASE("when servers break, unused ones fill the gap before any pool shrinks") {
  const Settings settings = three_pools();  // Uses 6 servers.
  CHECK(ebb::fit(settings, 6) == settings);
  Settings left = ebb::fit(settings, 4);
  CHECK(left.flexible_servers == 0);
  CHECK(left.standard_servers == 1);
  CHECK(left.urgent_servers == 3);
  left = ebb::fit(settings, 2);
  CHECK(left.standard_servers == 1);
  CHECK(left.urgent_servers == 1);
}

TEST_CASE("one server cannot be divided, so it takes everything but keeps holding flexible work") {
  Settings settings = three_pools();
  settings.flexible_per_second = 0.5;
  const Settings left = ebb::fit(settings, 1);
  CHECK_FALSE(left.pooled);
  CHECK(left.flexible_per_second == 0.5);
  CHECK(ebb::fit({}, 1) == Settings{});
}
