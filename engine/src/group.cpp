#include "ebb/group.hpp"

#include <algorithm>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

// Of the power that a machine draws, the building needs about this much more: what it loses on
// the way there, and the cooling.
constexpr double kBuildingShare = 0.35;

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
      power_(sites.size()) {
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
  out.takes = controllers_[i].phase() == Phase::kNormal;
  return out;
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
    controllers_[i].step(sites_[i], power_[i]);
    all[i] = seen(i);
  }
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
