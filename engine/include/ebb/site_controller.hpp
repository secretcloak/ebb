// Runs a whole site through a grid event: decides what training gives up, and leaves the rest of
// the cut to the controller of the fleet.
//
// The gentlest order is: hold flexible requests, slow the training jobs, stop them one after the
// other, and only then slow requests that somebody waits for.
//
// The limit of the grid counts for the building as well, and cooling follows the machines minutes
// later. So the machines may never use more than what is left once cooling has caught up with them,
// and in the first minutes they have to make up for cooling that still runs as before. Letting the
// cooling water get a little warmer during the event takes over a part of that.
//
// A battery covers whatever is above the limit in the same second. The machines still go all the
// way down, so it only has to last until they are there. It is charged again after the event, where
// there is room below the earlier peak.
//
// There are two ways to decide. The simple one goes through a fixed list of levels. The other one
// plans the rest of the event every half a minute and then follows that plan every second, with the
// power limit of the training GPUs to make up for what turned out differently.
#pragma once

#include <cstddef>
#include <future>
#include <optional>
#include <vector>

#include "ebb/bids.hpp"
#include "ebb/building.hpp"
#include "ebb/controller.hpp"
#include "ebb/site.hpp"
#include "ebb/site_planner.hpp"
#include "ebb/training.hpp"

namespace ebb {

struct SiteControllerConfig {
  ControllerConfig serving;
  double most_serving_effort = 1.0;  // What requests give up before training gives up more.
  double ease_seconds = 300;         // Training gets power back only if it will last.
  double cool_down_seconds = 1800;   // In which the cooling water gets back to normal afterwards.
  bool plan_ahead = false;
  double replan_seconds = 30;
  // A plan can take a tenth of a second. If that is too long for the caller, all but the first plan
  // of an event are made in another thread, and followed from the first step after they are ready.
  bool plan_in_background = false;
};

class SiteController {
 public:
  SiteController(const SiteControllerConfig& config, const SiteConfig& site);

  // Asks for at most `watts` from `now` until `seconds` later, for the whole site.
  void start_event(double now, double watts, double seconds);

  // Changes the limit of an event that is going on.
  void change_target(double watts);

  // What the site would lose until the end of the event at `count` levels of power, from as much as
  // it wants down to the least that it can keep. Only during an event, and with a plan.
  std::vector<Bid> bids(int count) const;

  // How much work is expected, minute by minute from `now` on, in any unit. Without this, a plan
  // takes it that there will be as much as at the moment.
  void expect_traffic(double now, std::vector<double> minutes);

  // Lets somebody else choose the course for the next `seconds`, such as a controller that has
  // learned to. It is taken only if the target can still be reached afterwards, and otherwise the
  // plan stays. Either way the limit is kept every second. Returns whether it was taken.
  bool propose(const Course& course, double seconds);

  // What a plan knows after the last step. Only during an event. If it is `settled`, all servers
  // without work count as asleep already.
  Outlook outlook(bool settled = false) const;

  // Ends the event early.
  void end_event() { serving_.end_event(); }

  // Looks at the site and says how it should run from now on. Call it about once every period.
  // Throws std::invalid_argument if it is not told about every training job.
  SiteOrders step(const SiteObservation& seen);

  // The same for a simulated site, which used `power` on average since the last call.
  void step(Site& site, const SitePower& power) {
    site.apply(step(site.observe(config_.serving.period_seconds, power)));
  }

  Phase phase() const { return serving_.phase(); }
  double target_watts() const { return target_; }

  // How far the deepest allowed cut would still be above the target.
  double shortfall_watts() const;

  // How much training gives up: 0 is nothing, and at the last level every job is stopped. With a
  // plan it is the number of stopped jobs.
  std::size_t training_level() const { return level_; }
  std::size_t deepest_training_level() const {
    return config_.plan_ahead ? jobs_.size() : levels_.size() - 1;
  }
  double waiting_gpus() const { return serving_.waiting_gpus(); }
  const Course& course() const { return course_; }

  // Like those of the controller of a fleet.
  std::vector<double> save() const;
  void restore(const std::vector<double>& saved, double shift);

  const Controller& serving() const { return serving_; }

 private:
  struct Level {
    std::vector<TrainingOrder> orders;
    std::vector<double> watts;  // Of each job.
  };

  // What all jobs will draw at this level. A job that does not listen just goes on as it is.
  double watts_at(const Level& level, const SiteObservation& seen) const;

  // What the machines may draw so that the whole site stays within the target, now and later.
  double machines_within_target(const SiteObservation& seen) const;
  void learn(const SiteObservation& seen);
  BatteryOrder use_battery(const SiteObservation& seen) const;

  // The gentlest level that asks for no more than `effort` of the requests.
  std::size_t gentlest(const SiteObservation& seen, double effort) const;
  void choose_level(const SiteObservation& seen);

  // The other way.
  void take(const Course& course);
  void plan();
  double traffic_at(double time) const;
  double extra_watts(const SiteObservation& seen) const;
  void follow_plan(const SiteObservation& seen);

  SiteControllerConfig config_;
  Controller serving_;
  std::vector<Level> levels_;
  std::size_t level_ = 0;
  std::optional<BuildingConfig> building_;
  std::optional<BatteryConfig> battery_;
  double target_ = 0;           // Of the whole site.
  double machines_target_ = 0;  // What that leaves for the machines.
  double warmer_ = 0;           // How much warmer the cooling water may be, in kelvin.
  // Measured power of the building as a multiple of the expected one. Hot days need more cooling.
  double building_scale_ = 1;
  std::optional<WaterWatch> water_;
  // Average power of the site in about the last minute, without its battery.
  double minute_watts_ = 0;
  double ceiling_ = 0;       // Its highest value before the event.
  double longest_step_ = 0;  // Of any job, in seconds.
  double obeyed_at_ = 0;     // When the jobs will have done what they were told.
  double tight_until_ = 0;   // Until then a gentler level would not last.

  SitePlanner planner_;
  std::vector<TrainingJobConfig> jobs_;
  Course course_;
  SiteObservation seen_;  // Of the last step.
  double plan_again_at_ = 0;
  std::shared_future<Course> coming_;  // The plan that is being made.
  // Not if there is another event by now, or somebody else has chosen a course.
  bool coming_counts_ = false;
  double event_end_ = 0;
  std::vector<double> traffic_;  // Expected, for every minute from this moment on:
  double traffic_from_ = 0;
  double cap_ = 0;  // Of the GPUs of all jobs that run, in watts.
  std::vector<TrainingOrder> told_;
};

}  // namespace ebb
