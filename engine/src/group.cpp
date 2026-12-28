#include "ebb/group.hpp"

#include <algorithm>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

// Of the power that a machine draws, the building needs about this much more: what it loses on
// the way there, and the cooling.
constexpr double kBuildingShare = 0.35;

// While several sites keep a limit together: how often they say what the power is worth to them,
// how often the limit is divided again, over which time their power is averaged for that, how long
// a site may take to follow, and what stays free.
constexpr double kBidSeconds = 300;
constexpr double kDivideSeconds = 10;
constexpr double kRecentSeconds = 30;
constexpr int kBids = 12;
constexpr double kFree = 0.002;

std::vector<FleetConfig> fleets(const std::vector<GroupSite>& sites) {
  std::vector<FleetConfig> all;
  for (const GroupSite& site : sites) all.push_back(site.config.fleet);
  return all;
}

}  // namespace

Group::Group(const std::vector<GroupSite>& sites, std::shared_ptr<const Replay> replay,
             const SiteControllerConfig& controller, const SharingConfig& sharing)
    : sharing_(sharing, fleets(sites)),
      way_seconds_(sharing.way_seconds),
      shares_(sites.size(), WorkSharing::Shares(sites.size())),
      power_(sites.size()),
      bids_(sites.size()),
      recent_(sites.size()),
      cut_off_(sites.size()) {
  if (sites.empty()) throw std::invalid_argument("group: it needs at least one site");
  for (const GroupSite& site : sites) {
    sites_.emplace_back(site.config, replay, site.start);
    controllers_.emplace_back(controller, site.config);
    most_watts_.push_back(site.most_watts);
  }
}

SharingSite Group::seen(std::size_t i) const {
  const Fleet& fleet = sites_[i].fleet();
  SharingSite out;
  out.offered = fleet.offered();
  for (const Priority p : {Priority::kUrgent, Priority::kStandard, Priority::kFlexible}) {
    out.answered[static_cast<std::size_t>(p)] = fleet.totals(p);
  }
  out.watts = power_[i].serving;
  const double left = most_watts_[i] - power_[i].total();
  out.most_watts = most_watts_[i] > 0 ? out.watts + left / (1 + kBuildingShare) : 1e18;
  out.working = fleet.working();
  out.gives = controllers_[i].phase() == Phase::kEvent;
  out.takes = controllers_[i].phase() == Phase::kNormal && !cut_off_[i];
  return out;
}

void Group::start_event(double watts, double seconds) {
  double all = 0;
  for (const double recent : recent_) all += recent;
  if (all <= 0) throw std::logic_error("group: nobody knows yet how much power the sites use");
  limit_ = watts;
  limit_end_ = sites_.front().now() + seconds;
  bid_again_in_ = 0;
  divide_again_in_ = 0;
  for (std::size_t i = 0; i < sites_.size(); ++i) {
    if (cut_off_[i]) continue;
    controllers_[i].start_event(sites_[i].now(), watts * recent_[i] / all, seconds);
  }
}

void Group::divide_limit() {
  bid_again_in_ -= 1;
  divide_again_in_ -= 1;
  if (bid_again_in_ <= 0) {
    bid_again_in_ = kBidSeconds;
    divide_again_in_ = 0;
    for (std::size_t i = 0; i < sites_.size(); ++i) {
      bids_[i] = cut_off_[i] ? std::vector<Bid>{} : controllers_[i].bids(kBids);
    }
  }
  if (divide_again_in_ > 0) return;
  divide_again_in_ = kDivideSeconds;
  double left = limit_ * (1 - kFree);
  for (std::size_t i = 0; i < sites_.size(); ++i) {
    // Nobody can count on a site that does not answer, or that does not do what it said.
    left -=
        bids_[i].empty() ? recent_[i] : std::max(0.0, recent_[i] - controllers_[i].target_watts());
  }
  const Division division = divide(left, bids_);
  // If that is not enough, everybody has to try a little more than they offered.
  const double more = division.missing > 0 ? std::max(0.0, left) / (left + division.missing) : 1;
  for (std::size_t i = 0; i < sites_.size(); ++i) {
    if (!bids_[i].empty()) controllers_[i].change_target(more * division.watts[i]);
  }
}

void Group::send(std::size_t from) {
  std::vector<std::vector<Request>> to(sites_.size());
  for (const Request& request : sites_[from].fleet().take_leaving()) {
    const auto p = static_cast<std::size_t>(request.priority);
    double all = 0;
    for (const auto& share : shares_[from]) all += share[p];
    double pick = random_.uniform() * all;
    std::size_t chosen = from;
    for (std::size_t i = 0; i < sites_.size() && pick >= 0; ++i) {
      if (shares_[from][i][p] <= 0) continue;
      chosen = i;
      pick -= shares_[from][i][p];
    }
    to[chosen].push_back(request);
    ++moved_;
  }
  for (std::size_t i = 0; i < sites_.size(); ++i) {
    if (!to[i].empty()) sites_[i].fleet().receive(to[i], way_seconds_);
  }
}

const std::vector<SitePower>& Group::second() {
  // First the sites that give work away, so that it arrives in the same second.
  std::vector<std::size_t> order;
  for (const bool gives : {true, false}) {
    for (std::size_t i = 0; i < sites_.size(); ++i) {
      if ((controllers_[i].phase() == Phase::kEvent) == gives) order.push_back(i);
    }
  }
  std::vector<SharingSite> all(sites_.size());
  for (const std::size_t i : order) {
    power_[i] = sites_[i].advance(1);
    send(i);
    recent_[i] += (recent_[i] > 0 ? 1 / kRecentSeconds : 1) * (power_[i].total() - recent_[i]);
    if (!cut_off_[i]) controllers_[i].step(sites_[i], power_[i]);
    all[i] = seen(i);
  }
  if (limit_ > 0 && sites_.front().now() < limit_end_) divide_limit();
  if (shares_work_) {
    shares_ = sharing_.step(1, all);
    for (std::size_t i = 0; i < sites_.size(); ++i) {
      std::array<double, kPriorities> away{};
      for (const auto& to : shares_[i]) {
        for (std::size_t p = 0; p < kPriorities; ++p) away[p] += to[p];
      }
      sites_[i].fleet().send_away(away);
    }
  }
  return power_;
}

}  // namespace ebb
