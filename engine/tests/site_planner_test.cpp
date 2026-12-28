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
  // Half of the 12 GPUs' work waits for an hour.
  CHECK(course.postponed == doctest::Approx(course.lost).epsilon(0.02));
  CHECK(more.postponed - more.lost == doctest::Approx(6 * 3600).epsilon(0.03));
}

TEST_CASE("the first requests that wait save the most") {
  const auto first_saves = [](Outlook outlook) {
    for (ebb::ServingAhead& ahead : outlook.serving) ahead.first_tenth_saves = 5e3;
    return outlook;
  };
  const SitePlanner planner(two_jobs());
  // One in a hundred of 12 GPUs for every 500 watts costs less than slower training.
  const Course few = planner.plan(first_saves(hour(kServing + 2 * kTraining - 4000)));
  CHECK(few.serving_effort == doctest::Approx(0.08).epsilon(0.03));
  CHECK(few.lost < 1000);
  // The others save less, so training runs slower before they have to wait.
  const double slow = kServing + 2 * (kTraining - 64 * 300);
  const Course some = planner.plan(first_saves(hour(slow - 5000)));
  CHECK(some.serving_effort == doctest::Approx(0.1).epsilon(0.05));
  const Course more = planner.plan(first_saves(hour(slow - 7500)));
  CHECK(more.serving_effort == doctest::Approx(0.55).epsilon(0.03));
}

TEST_CASE("a small battery lets a few requests wait all the time instead of all at the end") {
  SiteConfig site = two_jobs();
  site.battery.emplace();
  site.battery->most_watts = 2e4;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  Outlook outlook = hour(kServing + 2 * (kTraining - 64 * 300) - 8000);
  for (ebb::ServingAhead& ahead : outlook.serving) ahead.first_tenth_saves = 5e3;
  outlook.battery_joules = 3000 * 3600;
  const Course course = SitePlanner(site).plan(outlook);
  CHECK(course.serving_effort == doctest::Approx(0.1).epsilon(0.1));
}

TEST_CASE("a battery must not run empty before something else had time to take over") {
  SiteConfig site = two_jobs();
  site.battery.emplace();
  site.battery->most_watts = 2e4;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  const SitePlanner planner(site);
  Outlook outlook = hour(kServing + 2 * kTraining - 1e4);
  outlook.seconds = 120;
  outlook.serving.resize(2);
  outlook.battery_joules = 1e4 * 70;
  Course course;
  course.battery_watts = 1e4;
  course.machines = 1e12;
  // Ten seconds of it would be left for the last minute.
  CHECK(planner.shortfall_after(outlook, course) > 5e3);
  outlook.battery_joules = 1e4 * 121;
  CHECK(planner.shortfall_after(outlook, course) < 1);
  // Nothing has to take over at the end.
  outlook.seconds = 60;
  outlook.serving.resize(1);
  outlook.battery_joules = 1e4 * 61;
  CHECK(planner.shortfall_after(outlook, course) < 1);
  // But it has to last until then.
  outlook.battery_joules = 1e4 * 30;
  CHECK(planner.shortfall_after(outlook, course) > 4e3);
}

TEST_CASE("when a cut is just out of reach, no job runs that would make it worse") {
  // Taken from a simulated cut of 50%, with almost no flexible requests left.
  SiteConfig site;
  site.training.resize(2);
  site.building.emplace();
  site.battery.emplace();
  site.battery->most_watts = 2.5e5;
  site.battery->capacity_joules = 2.5e5 * 900;
  const SitePlanner planner(site);
  for (const double flexible : {4.0, 2.0, 1.0, 0.5}) {
    Outlook outlook;
    outlook.seconds = 2042;
    outlook.target = 1059269;
    outlook.paused = 2;
    outlook.battery_joules = 117610586;
    outlook.cooling = 209279;
    outlook.water_kelvin = 6.39;
    outlook.building_scale = 0.9914;
    outlook.training = {{145664, true}, {145664, true}};
    ebb::ServingAhead ahead;
    ahead.watts = {640693, 638148, 563945, 545839};
    ahead.flexible_gpus = flexible;
    ahead.first_tenth_saves = 600;
    outlook.serving.assign(35, ahead);
    const Course course = planner.plan(outlook);
    CAPTURE(flexible);
    REQUIRE(course.found);
    CHECK(course.paused == 2);
    CHECK(course.shortfall < 0.02 * outlook.target);
  }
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

TEST_CASE("the battery keeps a little power in hand for the next seconds") {
  SiteConfig site = two_jobs();
  site.battery.emplace();
  site.battery->most_watts = 2e4;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  Outlook outlook = hour(kServing + 2 * (kTraining - 64 * 300) - 5e4);
  outlook.battery_joules = 1e9;
  const Course course = SitePlanner(site).plan(outlook);
  CHECK(course.battery_watts > 1.5e4);
  CHECK(course.battery_watts < 1.9e4);
}

TEST_CASE("a plan does not count on warmer water than allowed") {
  SiteConfig site;
  site.building.emplace();
  site.building->rated_watts = 3e5;
  site.building->most_warmer_kelvin = 4;
  // The water is 6 kelvin warmer than without any load, so the chillers have to work for 2.
  const double full = 3e5 * 1.06;
  const double cooling = 0.03 * 3e5 + full * 2 / 5 / 5.5;
  Outlook outlook = hour(kServing * 1.04 + 6000 + cooling - 3000);
  outlook.seconds = 60;
  outlook.serving.assign(1, {{kServing, kServing, kServing, kServing}, 0});
  outlook.training.clear();
  outlook.cooling = cooling;
  outlook.water_kelvin = 6;
  CHECK(SitePlanner(site).plan(outlook).shortfall == doctest::Approx(3000).epsilon(0.05));
}

TEST_CASE("a job that runs is not stopped to run a little later") {
  // The battery can carry a second job for 20 minutes. It would last slightly longer in the second
  // half of the hour, but a job that starts again loses time too.
  SiteConfig site = two_jobs();
  site.battery.emplace();
  site.battery->most_watts = 1e5;
  site.battery->capacity_joules = 1e9;
  site.battery->own_share = 0;
  Outlook outlook = hour(kServing - 1e4 + kTraining - 64 * 300 + kHolding);
  for (std::size_t k = 30; k < 60; ++k) {
    for (double& watts : outlook.serving[k].watts) watts -= 3000;
  }
  outlook.battery_joules = (kTraining - 64 * 300 - kHolding) * 1200;
  outlook.paused = 0;
  CHECK(SitePlanner(site).plan(outlook).paused == 0);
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
  outlook.battery_joules = 1.6e4 * 1200;  // For a third of the time.
  CHECK(SitePlanner(site).plan(outlook).battery_watts > 5e3);
  for (std::size_t k = 40; k < 60; ++k) {
    for (double& watts : outlook.serving[k].watts) watts += 2e4;
  }
  const Course course = SitePlanner(site).plan(outlook);
  CHECK(course.battery_watts < 1e3);
  CHECK(course.paused == 0);
}
