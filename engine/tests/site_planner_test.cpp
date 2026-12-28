#include "ebb/site_planner.hpp"

#include <doctest/doctest.h>

using ebb::Building;
using ebb::Course;
using ebb::Outlook;
using ebb::SiteConfig;
using ebb::SitePlanner;

namespace {

constexpr double kTraining = 8 * 7920;  // Watts of one job.
constexpr double kHolding = 8 * 2276;
constexpr double kServing = 1e5;

// Two jobs of 64 GPUs next to requests that need 100 kW and could give up 10 kW three times.
SiteConfig two_jobs() {
  SiteConfig site;
  ebb::TrainingJobConfig job;
  job.servers = 8;
  site.training = {job, job};
  return site;
}

Outlook hour(double target) {
  Outlook outlook;
  outlook.seconds = 3600;
  outlook.target = target;
  // Flexible requests cost 1.2 tenths of a GPU for every 100 watts.
  outlook.serving.assign(60, {{kServing, kServing - 1e4, kServing - 2e4, kServing - 3e4}, 12});
  outlook.training = {{kTraining, true}, {kTraining, true}};
  return outlook;
}

}  // namespace

TEST_CASE("without a need nothing is given up") {
  const Course course = SitePlanner(two_jobs()).plan(hour(kServing + 2 * kTraining + 1e4));
  REQUIRE(course.found);
  CHECK(course.paused == 0);
  CHECK(course.serving_effort < 0.01);
  CHECK(course.lost < 100);
  CHECK(course.shortfall < 1);
}

TEST_CASE("first training runs a little slower, and then flexible requests wait") {
  const double target = kServing + 2 * kTraining - 6400;
  const Course course = SitePlanner(two_jobs()).plan(hour(target));
  REQUIRE(course.found);
  CHECK(course.paused == 0);
  CHECK(course.serving_effort < 0.01);
  CHECK(course.machines == doctest::Approx(target).epsilon(1e-4));
  // Half of the way from 700 to 600 watts, which costs 1.7% of the speed of 128 GPUs.
  CHECK(course.lost == doctest::Approx(0.0169 * 128 * 3600).epsilon(0.05));
  const double slow = kServing + 2 * (kTraining - 64 * 300);
  const Course more = SitePlanner(two_jobs()).plan(hour(slow - 5000));
  CHECK(more.paused == 0);
  CHECK(more.serving_effort == doctest::Approx(0.5).epsilon(0.03));
}

TEST_CASE("a job stands still only for as long as it has to") {
  // One job at 400 watts and one that stands still would be a little more than what is needed for
  // the first half hour, and so would two slow jobs for the second one.
  SiteConfig site = two_jobs();
  const SitePlanner planner(site);
  const double slow = kTraining - 64 * 300;
  const double one = kServing - 1e4 + slow + kHolding + 1000;
  Outlook outlook = hour(one);
  const Course needed = planner.plan(outlook);
  REQUIRE(needed.found);
  CHECK(needed.paused == 1);

  // A battery with enough energy to run both for 40 of the 60 minutes.
  const double gap = 2 * slow + kServing - 1e4 - one;
  site.battery.emplace();
  site.battery->most_watts = 1.5 * gap;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  outlook.battery_joules = gap * 2400;
  const Course helped = SitePlanner(site).plan(outlook);
  REQUIRE(helped.found);
  CHECK(helped.lost < 0.6 * needed.lost);
  CHECK(helped.shortfall < 1);

  outlook.battery_joules = gap * 3650;
  const Course carried = SitePlanner(site).plan(outlook);
  CHECK(carried.paused == 0);
  CHECK(carried.battery_watts == doctest::Approx(gap).epsilon(0.05));
}

TEST_CASE("a job that stands still goes on as soon as there is room") {
  Outlook outlook = hour(kServing + 2 * kTraining);
  outlook.seconds = 120;
  outlook.paused = 1;
  const Course course = SitePlanner(two_jobs()).plan(outlook);
  CHECK(course.paused == 0);
}

TEST_CASE("warm water takes over a part of the cut") {
  SiteConfig site = two_jobs();
  site.building.emplace();
  site.building->rated_watts = 3e5;
  const double machines = kServing + 2 * kTraining;
  const auto usual = Building::steady(*site.building, machines);
  Outlook outlook = hour(0.93 * (machines + usual.total()));
  outlook.cooling = usual.cooling;
  outlook.water_kelvin = 5 * (machines * 1.04 + 6000) / (3e5 * 1.06);
  const Course warm = SitePlanner(site).plan(outlook);
  site.building->most_warmer_kelvin = 0;
  const Course cold = SitePlanner(site).plan(outlook);
  REQUIRE(warm.found);
  REQUIRE(cold.found);
  CHECK(warm.warmer_kelvin > 0);
  CHECK(cold.warmer_kelvin == 0);
  CHECK(warm.lost < 0.9 * cold.lost);
  CHECK(cold.shortfall < 1);
}

TEST_CASE("the plan says how far a target is out of reach") {
  const double least = kServing - 3e4 + 2 * kHolding;
  const Course course = SitePlanner(two_jobs()).plan(hour(least - 5000));
  REQUIRE(course.found);
  CHECK(course.paused == 2);
  CHECK(course.serving_effort == doctest::Approx(3).epsilon(0.01));
  CHECK(course.shortfall == doctest::Approx(5000).epsilon(0.01));
}

TEST_CASE("the battery waits for the busiest time") {
  SiteConfig site = two_jobs();
  site.battery.emplace();
  site.battery->most_watts = 2e4;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  Outlook outlook = hour(kServing + 2 * (kTraining - 64 * 200));
  outlook.battery_joules = 2e4 * 1200;  // For a third of the time.
  CHECK(SitePlanner(site).plan(outlook).battery_watts > 5e3);
  for (std::size_t k = 40; k < 60; ++k) {
    for (double& watts : outlook.serving[k].watts) watts += 2e4;
  }
  const Course course = SitePlanner(site).plan(outlook);
  CHECK(course.battery_watts < 1e3);
  CHECK(course.paused == 0);
}
