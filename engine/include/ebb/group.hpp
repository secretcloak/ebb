// Several simulated data centers, each with its own controller. They can move work between each
// other, and keep one limit together.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>

#include "ebb/bids.hpp"
#include "ebb/random.hpp"
#include "ebb/replay.hpp"
#include "ebb/sharing.hpp"
#include "ebb/site.hpp"
#include "ebb/site_controller.hpp"

namespace ebb {

struct GroupSite {
  SiteConfig config;
  std::int64_t start = 0;  // The moment of the recording at which it starts. Its hours differ from
                           // those of the others if it is in another time zone.
  double most_watts = 0;   // That its grid connection allows. Zero: as much as it wants.
};

// A copy of a group is an independent twin.
class Group {
 public:
  Group(const std::vector<GroupSite>& sites, std::shared_ptr<const Replay> replay,
        const SiteControllerConfig& controller, const SharingConfig& sharing);

  // Without it, every site has to manage alone.
  void share_work(bool on) { shares_work_ = on; }

  // Asks all sites together for at most `watts`, from now until `seconds` later. Every few minutes
  // each site says what it would lose at different levels of power, and the limit is divided so
  // that they lose the least together. If one of them uses more than its part, the others make up
  // for it.
  void start_event(double watts, double seconds);

  // From now on this site does not hear from anybody any more, and goes on as usual.
  void cut_off(std::size_t i) { cut_off_.at(i) = true; }

  // Runs all sites and their controllers for one second. Returns the power of each site.
  const std::vector<SitePower>& second();

  std::size_t size() const { return sites_.size(); }
  Site& site(std::size_t i) { return sites_[i]; }
  const Site& site(std::size_t i) const { return sites_[i]; }
  SiteController& controller(std::size_t i) { return controllers_[i]; }
  const SiteController& controller(std::size_t i) const { return controllers_[i]; }

  // The share of the requests of each priority that goes from one site to another right now.
  const std::vector<WorkSharing::Shares>& shares() const { return shares_; }

  // Requests that were answered elsewhere so far.
  std::uint64_t moved() const { return moved_; }

 private:
  void send(std::size_t from);
  void divide_limit();
  SharingSite seen(std::size_t i) const;

  std::vector<Site> sites_;
  std::vector<SiteController> controllers_;
  std::vector<double> most_watts_;
  WorkSharing sharing_;
  double way_seconds_;
  bool shares_work_ = true;
  std::vector<WorkSharing::Shares> shares_;
  std::vector<SitePower> power_;
  double limit_ = 0;  // Of all sites together. Zero if there is no such event.
  double limit_end_ = 0;
  double bid_again_in_ = 0;
  double divide_again_in_ = 0;
  std::vector<std::vector<Bid>> bids_;
  std::vector<double> recent_;  // Average power of each site in about the last half a minute.
  std::vector<bool> cut_off_;
  Random random_{7};
  std::uint64_t moved_ = 0;
};

}  // namespace ebb
