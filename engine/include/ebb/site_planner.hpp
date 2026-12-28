// Plans the rest of a grid event for a whole site, so that AI work loses as little time as
// possible.
//
// The site has two stores of energy, the battery and the cooling water, and work that can give up
// power at different prices. The planner looks ahead to the end of the event and decides how many
// training jobs stand still and when that changes, how much slower the others run, and when each
// store is used. For a given number of paused jobs the rest is a smooth problem that `horizon.hpp`
// solves exactly. So it tries the numbers and moments that make sense, and takes the best.
#pragma once

#include <array>
#include <cstddef>
#include <vector>

#include "ebb/battery.hpp"
#include "ebb/building.hpp"
#include "ebb/horizon.hpp"
#include "ebb/site.hpp"

namespace ebb {

// Requests in one step of the time ahead.
struct ServingAhead {
  // Watts that they take if they give up nothing, if flexible ones wait, if standard ones are slow
  // as well, and if everything that is allowed is done.
  std::array<double, 4> watts{};
  double flexible_gpus = 0;  // That flexible requests keep busy if none waits.
  // Watts that are saved if one in ten flexible requests waits. That is often much more than a
  // tenth of what all of them save, because the others share fewer servers.
  double first_tenth_saves = 0;
};

// How the time ahead is divided.
struct Steps {
  explicit Steps(double seconds);

  std::size_t count;
  double seconds;  // Of each step.
};

// What the planner has to know about this moment and the time ahead.
struct Outlook {
  double seconds = 0;                 // Until the event ends.
  double target = 0;                  // For the whole site, in watts.
  std::vector<ServingAhead> serving;  // For every step.
  std::vector<TrainingSeen> training;
  std::size_t paused = 0;  // Jobs that stand still now, from the last one on.
  double building_scale = 1;
  double cooling = 0;       // Power of the cooling now.
  double water_kelvin = 0;  // How much warmer the water is than without any load.
  double battery_joules = 0;
};

// The best course from now on. Everything but `paused` is about the first step.
struct Course {
  bool found = false;
  std::size_t paused = 0;
  double machines = 0;  // What all machines may draw.
  double serving_effort = 0;
  double battery_watts = 0;  // What the battery gives.
  double warmer_kelvin = 0;  // How much warmer than usual the water may get.
  double shortfall = 0;      // How far the target is out of reach at the worst moment.
  double lost = 0;           // GPU time that training is expected to lose, in seconds.
  double postponed = 0;      // The same for all work. Requests that people wait for count more.
  int tried = 0;             // Problems that were solved for this.
};

class SitePlanner {
 public:
  explicit SitePlanner(const SiteConfig& site);

  Course plan(const Outlook& outlook) const;

  // What the battery can give for longer. The rest follows the power from second to second.
  double steady_battery(double target) const;

  // How far the target would be out of reach at the worst moment if the site followed this course
  // for one step, without slowing requests that somebody waits for, and then the best one.
  double shortfall_after(const Outlook& outlook, const Course& course) const;

 private:
  // The same number of paused jobs until `change`, and another one from then on.
  struct Pauses {
    std::size_t first = 0;
    std::size_t then = 0;
    std::size_t change = 0;  // A step.

    std::size_t at(std::size_t step) const { return step < change ? first : then; }
  };

  struct Problem {
    std::vector<horizon::Step> steps;
    horizon::State start{};
    double machines = 0;  // What all machines would draw in the first step if they gave up nothing.
  };

  // The least that the machines can do with if nobody waits, with this many paused jobs.
  double least_machines(const Outlook& outlook, std::size_t paused) const;
  double pause_cost(const Outlook& outlook, const Pauses& pauses) const;
  Problem describe(const Outlook& outlook, const Pauses& pauses) const;

  SiteConfig site_;
};

}  // namespace ebb
