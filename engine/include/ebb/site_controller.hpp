// Runs a whole site through a grid event: decides what training gives up, and leaves the rest of
// the cut to the controller of the fleet.
//
// The gentlest order is: hold flexible requests, slow the training jobs, stop them one after the
// other, and only then slow requests that somebody waits for.
#pragma once

#include <cstddef>
#include <optional>
#include <vector>

#include "ebb/controller.hpp"
#include "ebb/site.hpp"
#include "ebb/training.hpp"

namespace ebb {

struct SiteControllerConfig {
  ControllerConfig serving;
  double most_serving_effort = 1.0;  // What requests give up before training gives up more.
  double ease_seconds = 300;         // Training gets power back only if it will last.
};

class SiteController {
 public:
  SiteController(const SiteControllerConfig& config, const SiteConfig& site);

  // Asks for at most `watts` from `now` until `seconds` later, for the whole site.
  void start_event(double now, double watts, double seconds);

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
  double shortfall_watts() const { return serving_.shortfall_watts(); }

  // How much training gives up: 0 is nothing, and at the last level every job is stopped.
  std::size_t training_level() const { return level_; }
  std::size_t deepest_training_level() const { return levels_.size() - 1; }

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

  // The gentlest level that asks for no more than `effort` of the requests.
  std::size_t gentlest(const SiteObservation& seen, double effort) const;
  void choose_level(const SiteObservation& seen);

  SiteControllerConfig config_;
  Controller serving_;
  std::vector<Level> levels_;
  std::size_t level_ = 0;
  double target_ = 0;
  double longest_step_ = 0;  // Of any job, in seconds.
  double obeyed_at_ = 0;     // When the jobs will have done what they were told.
  double tight_until_ = 0;   // Until then a gentler level would not last.
};

}  // namespace ebb
