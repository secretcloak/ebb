#include "ebb/site.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <chrono>
#include <cstddef>
#include <optional>
#include <stdexcept>
#include <thread>
#include <vector>

#include "ebb/random.hpp"
#include "ebb/site_controller.hpp"
#include "test_replay.hpp"

using ebb::Phase;
using ebb::Priority;
using ebb::Site;
using ebb::SiteConfig;
using ebb::SiteController;
using ebb::SitePower;
using ebb::TrainingJob;

namespace {

SiteConfig half_training() {
  SiteConfig config;
  config.fleet.servers = 50;
  config.fleet.traffic_scale = 4;
  ebb::TrainingJobConfig job;
  job.servers = 8;
  config.training = {job, job};
  return config;
}

SiteConfig with_building() {
  SiteConfig config = half_training();
  config.building.emplace();
  return config;
}

struct Trial {
  explicit Trial(const SiteConfig& c, const ebb::SiteControllerConfig& s = {})
      : config(c), settings(s) {}

  SiteConfig config;
  ebb::SiteControllerConfig settings;
  Site site{config, steady_replay(120), kReplayStart};
  SiteController controller{settings, config};

  // Returns the power of every second.
  std::vector<double> run(int seconds) {
    std::vector<double> watts;
    for (int i = 0; i < seconds; ++i) {
      const SitePower power = site.advance(1);
      watts.push_back(power.total());
      controller.step(site, power);
    }
    return watts;
  }
};

double mean(const std::vector<double>& values, std::size_t first, std::size_t count) {
  double sum = 0;
  for (std::size_t i = first; i < first + count; ++i) sum += values[i];
  return sum / static_cast<double>(count);
}

double highest_minute(const std::vector<double>& watts) {
  double highest = 0;
  for (std::size_t i = 0; i + 60 <= watts.size(); i += 10) {
    highest = std::max(highest, mean(watts, i, 60));
  }
  return highest;
}

double slowest_urgent(const Site& site) {
  return site.fleet().quality(Priority::kUrgent).total.quantile(0.99);
}

}  // namespace

TEST_CASE("training gives up speed before anybody waits longer") {
  Trial trial{half_training()};
  const double usual = mean(trial.run(600), 300, 300);
  const double target = 0.75 * usual;
  Site twin = trial.site;
  trial.site.fleet().clear_quality();
  twin.fleet().clear_quality();
  trial.controller.start_event(trial.site.now(), target, 1200);
  const std::vector<double> during = trial.run(1190);
  CHECK(trial.controller.phase() == Phase::kEvent);
  CHECK(trial.controller.training_level() > 0);
  CHECK(trial.controller.training_level() < trial.controller.deepest_training_level());
  CHECK(trial.controller.shortfall_watts() == 0);
  CHECK(trial.controller.serving().plan().effort <= 1.01);
  CHECK(*std::min_element(during.begin(), during.begin() + 60) <= target);
  for (std::size_t i = 60; i + 300 <= during.size(); i += 60) CHECK(mean(during, i, 300) <= target);
  twin.advance(1190);
  CHECK(slowest_urgent(trial.site) <= 1.1 * slowest_urgent(twin));
}

TEST_CASE("a cut that requests alone could not make stops the training jobs") {
  Trial trial{half_training()};
  const std::vector<double> before = trial.run(600);
  const double usual = mean(before, 300, 300);
  trial.controller.start_event(trial.site.now(), 0.5 * usual, 1200);
  const std::vector<double> during = trial.run(1190);
  CHECK(trial.controller.shortfall_watts() == 0);
  CHECK(*std::min_element(during.begin(), during.begin() + 60) <= 0.5 * usual);
  for (std::size_t i = 60; i + 300 <= during.size(); i += 60) {
    CHECK(mean(during, i, 300) <= 0.5 * usual);
  }
  CHECK(trial.site.training()[1].state() == TrainingJob::State::kPaused);
  const auto steps = trial.site.training()[1].steps();

  const std::vector<double> after = trial.run(2400);
  CHECK(trial.controller.phase() == Phase::kNormal);
  CHECK(highest_minute(after) <= 1.03 * highest_minute(before));
  for (const TrainingJob& job : trial.site.training()) {
    CHECK(job.order() == ebb::TrainingOrder{});
    CHECK(job.repeated_steps() == 0);
  }
  CHECK(trial.site.training()[1].steps() >= steps + 2400 / 5 - 5);
}

TEST_CASE("a job that does not listen is made up for by the rest of the site") {
  Trial trial{half_training()};
  const double usual = mean(trial.run(600), 300, 300);
  const double target = 0.8 * usual;
  trial.controller.start_event(trial.site.now(), target, 1200);
  std::vector<double> during;
  for (int i = 0; i < 1190; ++i) {
    const SitePower power = trial.site.advance(1);
    during.push_back(power.total());
    ebb::SiteOrders orders = trial.controller.step(trial.site.observe(1, power));
    orders.training[0] = {};
    trial.site.apply(orders);
  }
  CHECK(trial.controller.training_level() > 0);
  for (std::size_t i = 60; i + 300 <= during.size(); i += 60) CHECK(mean(during, i, 300) <= target);
}

TEST_CASE("a job that does not run, or cannot be told anything, counts as it is") {
  SiteConfig config = half_training();
  config.training[0].servers = 1000;  // It would not fit if it ran.
  SiteController controller{{}, config};
  ebb::SiteObservation seen;
  seen.serving.working = config.fleet.servers;
  seen.serving.watts = 80'000;
  seen.training = {{1'000, false}, {8 * 7920.0, true}};
  for (seen.serving.now = 1; seen.serving.now < 100; ++seen.serving.now) controller.step(seen);
  controller.start_event(seen.serving.now, 150'000, 600);
  controller.step(seen);
  CHECK(controller.training_level() == 0);
  CHECK(controller.serving().target_watts() == doctest::Approx(150'000 - 1'000 - 8 * 7920));
  CHECK_THROWS_AS(controller.step({seen.serving, {}}), std::invalid_argument);
}

TEST_CASE("a job whose GPUs cannot be slowed is stopped at once") {
  SiteConfig config = half_training();
  for (ebb::TrainingJobConfig& job : config.training) job.can_slow = false;
  Trial trial{config};
  const double usual = mean(trial.run(600), 300, 300);
  trial.controller.start_event(trial.site.now(), 0.75 * usual, 1200);
  const std::vector<double> during = trial.run(600);
  CHECK(mean(during, 60, 540) <= 0.75 * usual);
  CHECK(trial.site.training()[0].order() == ebb::TrainingOrder{});
  CHECK(trial.site.training()[1].state() == TrainingJob::State::kPaused);
}

TEST_CASE("another controller of a site carries on in the middle of an event") {
  Trial trial{with_building()};
  const double usual = mean(trial.run(600), 300, 300);
  trial.controller.start_event(trial.site.now(), 0.6 * usual, 1200);
  trial.run(300);
  constexpr double kShift = 5e8;
  SiteController second{{}, trial.config};
  second.restore(trial.controller.save(), kShift);
  CHECK(second.training_level() == trial.controller.training_level());
  bool same = true;
  for (int i = 0; i < 2000; ++i) {
    ebb::SiteObservation seen = trial.site.observe(1, trial.site.advance(1));
    const ebb::SiteOrders orders = trial.controller.step(seen);
    trial.site.apply(orders);
    seen.serving.now += kShift;
    const ebb::SiteOrders others = second.step(seen);
    same = same && others.serving == orders.serving && others.training == orders.training &&
           others.warmer_kelvin == orders.warmer_kelvin && others.battery == orders.battery;
  }
  CHECK(same);
  std::vector<double> saved = second.save();
  saved[saved.size() - 11] = 99;
  CHECK_THROWS_AS(second.restore(saved, 0), std::invalid_argument);
  CHECK_THROWS_AS(second.restore({}, 0), std::invalid_argument);
}

TEST_CASE("without training a site runs exactly like its fleet") {
  SiteConfig config = half_training();
  config.training.clear();
  Trial trial{config};
  ebb::Fleet fleet{config.fleet, steady_replay(120), kReplayStart};
  ebb::Controller controller{{}, config.fleet};
  bool same = true;
  for (int i = 0; i < 1500; ++i) {
    if (i == 300) {
      trial.controller.start_event(trial.site.now(), 70'000, 600);
      controller.start_event(fleet, 70'000, 600);
    }
    const double watts = fleet.advance(1);
    controller.step(fleet, watts);
    if (trial.run(1)[0] != watts) same = false;
  }
  CHECK(same);
  CHECK(trial.controller.deepest_training_level() == 0);
}

TEST_CASE("every job needs an order") {
  Trial trial{half_training()};
  CHECK_THROWS_AS(trial.site.apply({std::nullopt, {}}), std::invalid_argument);
}

TEST_CASE("the limit of the grid counts for cooling and losses too") {
  for (const double hot_day : {1.0, 1.5}) {
    CAPTURE(hot_day);
    Trial trial{with_building()};
    ebb::SiteConfig real = trial.config;
    real.building->heat_per_watt /= hot_day;  // The controller does not know this.
    trial.site = Site{real, steady_replay(120), kReplayStart};
    const std::vector<double> before = trial.run(2400);
    const double usual = mean(before, 2100, 300);
    const double target = 0.75 * usual;
    trial.controller.start_event(trial.site.now(), target, 3600);
    const std::vector<double> during = trial.run(3590);
    CHECK(trial.controller.phase() == Phase::kEvent);
    CHECK(trial.controller.shortfall_watts() == 0);
    CHECK(*std::min_element(during.begin(), during.begin() + 60) <= target);
    for (std::size_t i = 60; i + 300 <= during.size(); i += 60) {
      CAPTURE(i);
      CHECK(mean(during, i, 300) <= target);
    }
    // It does not give up much more than it has to either.
    CHECK(mean(during, 1800, 1700) >= 0.88 * target);
    const std::vector<double> after = trial.run(5400);
    CHECK(trial.controller.phase() == Phase::kNormal);
    CHECK(highest_minute(after) <= 1.03 * highest_minute(before));
    CHECK(trial.site.building()->allowed_warmer() == 0);
  }
}

TEST_CASE("a controller that forgets the building breaks its promise") {
  Trial trial{with_building()};
  SiteConfig machines_only = trial.config;
  machines_only.building.reset();
  trial.controller = SiteController{{}, machines_only};
  double usual = 0;
  double machines = 0;
  for (int i = 0; i < 2400; ++i) {
    const SitePower power = trial.site.advance(1);
    trial.controller.step(trial.site, power);
    if (i >= 2100) usual += power.total() / 300;
    if (i >= 2100) machines += power.machines() / 300;
  }
  // It assumes that the building always takes the same share.
  const double target = 0.6 * usual;
  trial.controller.start_event(trial.site.now(), 0.6 * machines, 3600);
  const std::vector<double> during = trial.run(3590);
  CHECK(mean(during, 60, 300) > target);
}

TEST_CASE("with a battery a cut is there in a second, and does not have to be deeper at first") {
  SiteConfig config = with_building();
  Trial without{config};
  config.battery.emplace();
  config.battery->most_watts = 1.5e5;
  config.battery->capacity_joules = 1.5e5 * 600;
  Trial with{config};
  double lowest[2] = {1e9, 1e9};
  int which = 0;
  for (Trial* trial : {&without, &with}) {
    const std::vector<double> before = trial->run(2400);
    const double target = 0.75 * mean(before, 2100, 300);
    trial->controller.start_event(trial->site.now(), target, 1800);
    const std::vector<double> during = trial->run(1790);
    const auto below =
        std::find_if(during.begin(), during.end(), [&](double watts) { return watts <= target; });
    const auto reached = below - during.begin() + 1;
    if (which == 0) CHECK(reached > 2);
    if (which == 1) CHECK(reached <= 2);
    if (which == 1) CHECK(*std::max_element(during.begin() + 2, during.end()) <= target);
    for (std::size_t i = 60; i < 600; ++i) {
      lowest[which] = std::min(lowest[which], mean(during, i, 60) / target);
    }
    if (which == 1) {
      // The machines went down by themselves, so most of its energy is left.
      CHECK(trial->site.battery()->left_joules() >
            0.5 * ebb::Battery{*config.battery}.left_joules());
      const std::vector<double> after = trial->run(9000);
      CHECK(trial->site.battery()->full());
      CHECK(highest_minute(after) <= 1.03 * highest_minute(before));
    }
    ++which;
  }
  CHECK(lowest[1] > lowest[0]);
}

TEST_CASE("planning ahead reaches the same cut and AI work loses less time") {
  SiteConfig config = with_building();
  config.battery.emplace();
  config.battery->most_watts = 1e5;
  config.battery->capacity_joules = 1e5 * 900;
  for (const double cut : {0.15, 0.3, 0.4}) {
    double lost[2] = {};  // In GPU-seconds.
    for (const bool plan : {false, true}) {
      ebb::SiteControllerConfig settings;
      settings.plan_ahead = plan;
      Trial trial{config, settings};
      const std::vector<double> before = trial.run(2400);
      const double target = (1 - cut) * mean(before, 2100, 300);
      const auto done = [&] {
        std::int64_t sum = 0;
        for (const TrainingJob& job : trial.site.training()) sum += job.steps();
        return sum;
      };
      const std::int64_t start = done();
      trial.controller.start_event(trial.site.now(), target, 3600);
      std::vector<double> during;
      for (int i = 0; i < 3590; ++i) {
        during.push_back(trial.run(1)[0]);
        lost[plan] += trial.controller.waiting_gpus();
      }
      const double usual = 2 * 3590 / 5.0;
      lost[plan] += (usual - static_cast<double>(done() - start)) * 5 * 64;
      for (std::size_t i = 60; i + 300 <= during.size(); i += 60) {
        CHECK(mean(during, i, 300) <= target);
      }
      const std::vector<double> after = trial.run(5400);
      CHECK(highest_minute(after) <= 1.03 * highest_minute(before));
    }
    CHECK(lost[1] < 0.8 * lost[0]);
  }
}

TEST_CASE("another controller carries on with the plan of the first one") {
  SiteConfig config = with_building();
  ebb::SiteControllerConfig settings;
  settings.plan_ahead = true;
  Trial trial{config, settings};
  const double target = 0.7 * mean(trial.run(1200), 900, 300);
  trial.controller.start_event(trial.site.now(), target, 1800);
  trial.run(600);
  SiteController second{settings, config};
  second.restore(trial.controller.save(), 0);
  CHECK(second.training_level() == trial.controller.training_level());
  trial.controller = second;
  const std::vector<double> during = trial.run(1190);
  for (std::size_t i = 0; i + 300 <= during.size(); i += 60) CHECK(mean(during, i, 300) <= target);
}

#ifndef __EMSCRIPTEN__  // It has no threads.
TEST_CASE("plans can be made in the background") {
  SiteConfig config = with_building();
  config.battery.emplace();
  config.battery->most_watts = 1e5;
  config.battery->capacity_joules = 1e5 * 900;
  ebb::SiteControllerConfig settings;
  settings.plan_ahead = true;
  settings.plan_in_background = true;
  Trial trial{config, settings};
  const double usual = mean(trial.run(1200), 900, 300);
  trial.controller.start_event(trial.site.now(), 0.7 * usual, 1800);
  trial.run(1);
  // The first plan of an event is there at once.
  const ebb::Course first = trial.controller.course();
  REQUIRE(first.found);
  bool changed = false;
  std::vector<double> watts;
  for (int i = 0; i < 300; ++i) {
    watts.push_back(trial.run(1)[0]);
    std::this_thread::sleep_for(std::chrono::milliseconds(2));
    changed = changed || trial.controller.course().lost != first.lost;
  }
  CHECK(changed);
  CHECK(mean(watts, 60, 240) <= 0.7 * usual);
  // So is the first one of an event that replaces it.
  trial.controller.start_event(trial.site.now(), 0.45 * usual, 1800);
  trial.run(1);
  CHECK(trial.controller.course().paused == 2);
}
#endif

TEST_CASE("a careless proposal is refused, and a good one is followed") {
  SiteConfig config = with_building();
  config.battery.emplace();
  config.battery->most_watts = 1e5;
  config.battery->capacity_joules = 1e5 * 900;
  ebb::SiteControllerConfig settings;
  settings.plan_ahead = true;
  Trial trial{config, settings};
  const double target = 0.45 * mean(trial.run(1200), 900, 300);
  CHECK_FALSE(trial.controller.propose({}, 60));
  trial.controller.start_event(trial.site.now(), target, 1800);
  trial.run(300);
  ebb::Course course = trial.controller.course();
  REQUIRE(course.paused == 2);
  CHECK(trial.controller.propose(course, 60));
  // Starting a job again would leave no way to stay below the limit.
  course.paused = 0;
  CHECK_FALSE(trial.controller.propose(course, 60));
  CHECK(trial.controller.course().paused == 2);
}

TEST_CASE("nobody speeds up before a job really stands still") {
  SiteConfig config = with_building();
  config.battery.emplace();
  config.battery->most_watts = 2e4;  // Too little to hide it.
  config.battery->capacity_joules = 2e4 * 1800;
  ebb::SiteControllerConfig settings;
  settings.plan_ahead = true;
  Trial trial{config, settings};
  const double target = 0.74 * mean(trial.run(1200), 900, 300);
  trial.controller.start_event(trial.site.now(), target, 1800);
  trial.run(30);
  ebb::Course course;
  course.found = true;
  course.machines = 1e12;
  course.battery_watts = 2e4;
  course.warmer_kelvin = 4;
  REQUIRE(trial.controller.propose(course, 90));
  trial.run(85);
  course.paused = 1;
  REQUIRE(trial.controller.propose(course, 90));
  std::vector<double> watts = trial.run(60);
  CHECK(*std::max_element(watts.begin(), watts.end()) < 1.03 * target);
  // Nor does the last one hurry through its last step.
  course.paused = 0;
  REQUIRE(trial.controller.propose(course, 90));
  trial.run(85);
  course.paused = 2;
  REQUIRE(trial.controller.propose(course, 90));
  watts = trial.run(60);
  CHECK(*std::max_element(watts.begin(), watts.end()) < 1.03 * target);
}

TEST_CASE("whatever somebody proposes, the limit is kept") {
  SiteConfig config = with_building();
  config.battery.emplace();
  config.battery->most_watts = 1e5;
  config.battery->capacity_joules = 1e5 * 900;
  ebb::SiteControllerConfig settings;
  settings.plan_ahead = true;
  for (const double left : {0.7, 0.5}) {
    for (const bool greedy : {true, false}) {
      CAPTURE(left);
      CAPTURE(greedy);
      Trial trial{config, settings};
      const double target = left * mean(trial.run(1200), 900, 300);
      ebb::Random random{7};
      trial.controller.start_event(trial.site.now(), target, 1200);
      std::vector<double> during;
      int taken = 0;
      for (int minute = 0; minute < 20; ++minute) {
        const std::vector<double> watts = trial.run(60);
        during.insert(during.end(), watts.begin(), watts.end());
        ebb::Course course;
        course.found = true;
        course.machines = 1e12;
        course.battery_watts = 1e5;
        course.warmer_kelvin = 4;
        if (!greedy) {
          course.paused = static_cast<std::size_t>(3 * random.uniform());
          course.battery_watts *= random.uniform();
          course.warmer_kelvin *= random.uniform();
          course.serving_effort = random.uniform();
        }
        taken += trial.controller.propose(course, 90) ? 1 : 0;
      }
      CHECK(taken > 0);
      double highest = 0;
      for (std::size_t i = 60; i + 300 <= during.size(); i += 30) {
        highest = std::max(highest, mean(during, i, 300));
      }
      CHECK(highest <= target);
    }
  }
}
