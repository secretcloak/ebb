// Several data centers that move work between each other.
//
// While the grid asks one of them for less power, others answer a part of its new requests. That
// is worth much more than it costs: the first one can let whole servers sleep, and at the others
// the servers run anyway, so a few more requests hardly need more power.
//
// Whoever takes work keeps to two limits: the power that its own grid connection allows, and how
// much slower its answers may get. Requests that are already being answered never move.
#pragma once

#include <array>
#include <cstddef>
#include <vector>

#include "ebb/fleet.hpp"
#include "ebb/planner.hpp"
#include "ebb/settings.hpp"

namespace ebb {

struct SharingConfig {
  // The share of each priority that may be answered elsewhere. Some may not, because of where
  // their data has to stay.
  std::array<double, kPriorities> most_away{0.0, 1.0, 1.0};
  double way_seconds = 0.1;    // To another site and back.
  double slowdown = 1.20;      // How much longer an answer may take at a site that takes work.
  double most_reading = 0.75;  // The share of the time that its servers may spend on prompts.
  double demand_seconds = 30;  // Demand and power are averaged over about this long.
  double decide_seconds = 5;   // Between two decisions.
};

// What each site tells the others.
struct SharingSite {
  std::array<Totals, kPriorities> offered{};   // Everything that arrived there first.
  std::array<Totals, kPriorities> answered{};  // What it answers itself, wherever it came from.
  double watts = 0;                            // Of its servers.
  double most_watts = 0;                       // That its servers may use.
  int working = 0;
  bool gives = false;  // Has to use less power, so it gives work away.
  bool takes = true;   // Not while it has to use less itself, or catches up on what had to wait.
};

class WorkSharing {
 public:
  // The share of the requests of each priority that a site sends to each other one.
  using Shares = std::vector<std::array<double, kPriorities>>;

  WorkSharing(const SharingConfig& config, const std::vector<FleetConfig>& fleets);

  // Call it once every `seconds`. Returns, for each site, the shares that go to each site.
  const std::vector<Shares>& step(double seconds, const std::vector<SharingSite>& seen);

  const SharingConfig& config() const { return config_; }

 private:
  struct Site {
    Hardware hardware;
    std::array<Totals, kPriorities> last_offered{};
    std::array<Totals, kPriorities> last_answered{};
    std::array<Demand, kPriorities> own{};  // What arrives there first.
    Demand carried;                         // What it answers.
    std::array<double, kPriorities> answer_length{};
    double watts = 0;
  };

  void measure(double seconds, const std::vector<SharingSite>& seen);

  // The largest share of `more` that this site can take on top of `taken`.
  double room(std::size_t site, const SharingSite& seen, const Demand& taken,
              const Demand& more) const;

  SharingConfig config_;
  std::vector<Site> sites_;
  std::vector<Shares> shares_;
  double measured_ = 0;  // Seconds.
  double decide_in_ = 0;
};

}  // namespace ebb
