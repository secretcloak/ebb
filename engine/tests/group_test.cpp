#include "ebb/group.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <vector>

#include "test_replay.hpp"

using ebb::Group;
using ebb::GroupSite;
using ebb::Phase;
using ebb::Priority;

namespace {

Group two_sites(double most_watts = 0) {
  GroupSite site;
  site.config.fleet.servers = 50;
  site.config.fleet.traffic_scale = 4;
  site.start = kReplayStart;
  GroupSite other = site;
  other.config.fleet.seed = 2;
  other.most_watts = most_watts;
  return Group({site, other}, steady_replay(120), {}, {});
}

double mean_watts(Group& group, std::size_t site, int seconds) {
  double sum = 0;
  for (int i = 0; i < seconds; ++i) sum += group.second()[site].total();
  return sum / seconds;
}

}  // namespace

TEST_CASE("another site helps to keep a cut, without passing its own limit") {
  Group group = two_sites();
  mean_watts(group, 0, 300);
  CHECK(group.moved() == 0);
  Group twin = group;
  const double usual = mean_watts(twin, 0, 60);
  for (Group* each : {&group, &twin}) {
    each->controller(0).start_event(each->site(0).now(), 0.7 * usual, 1200);
  }
  twin.share_work(false);
  mean_watts(group, 0, 120);
  mean_watts(twin, 0, 120);
  CHECK(mean_watts(group, 0, 1000) <= 0.7 * usual);
  CHECK(mean_watts(twin, 0, 1000) <= 0.7 * usual);
  CHECK(group.moved() > 1000);
  CHECK(twin.moved() == 0);
  // Nothing has to wait, because it is answered elsewhere.
  CHECK(group.site(0).fleet().held() < 0.1 * static_cast<double>(twin.site(0).fleet().held()));
  // Afterwards everybody answers their own requests again.
  mean_watts(group, 0, 300);
  const auto moved = group.moved();
  mean_watts(group, 0, 60);
  CHECK(group.controller(0).phase() != Phase::kEvent);
  CHECK(group.moved() == moved);
}

TEST_CASE("the fewer requests a site has to answer, the less power it needs") {
  Group group = two_sites();
  mean_watts(group, 0, 300);
  Group alone = group;
  alone.share_work(false);
  const auto serving = [](Group& each) {
    const double usual = each.second()[0].serving;
    // Small enough to be kept in any way.
    each.controller(0).start_event(each.site(0).now(), 0.95 * usual, 1200);
    mean_watts(each, 0, 300);
    double sum = 0;
    for (int i = 0; i < 300; ++i) sum += each.controller(0).serving().target_for(0, 50);
    return sum / 300;
  };
  CHECK(serving(group) < 0.9 * serving(alone));
}

TEST_CASE("a helper stops at the limit of its own connection") {
  Group alone = two_sites();
  alone.share_work(false);
  mean_watts(alone, 1, 300);
  const double usual = mean_watts(alone, 1, 300);
  const double limit = 1.01 * usual;
  Group group = two_sites(limit);
  mean_watts(group, 0, 300);
  group.controller(0).start_event(group.site(0).now(), 0.6 * usual, 1500);
  mean_watts(group, 1, 60);
  CHECK(mean_watts(group, 1, 1200) < 1.005 * limit);
  CHECK(group.moved() > 0);
}

TEST_CASE("several sites keep one limit together, even if one of them does not answer") {
  std::vector<GroupSite> sites(3);
  for (std::size_t i = 0; i < 3; ++i) {
    sites[i].config.fleet.servers = 40;
    sites[i].config.fleet.traffic_scale = 20 + static_cast<double>(i);
    sites[i].config.fleet.seed = i + 1;
    sites[i].start = kReplayStart;
  }
  ebb::SiteControllerConfig controller;
  controller.plan_ahead = true;
  Group group(sites, steady_replay(120), controller, {});
  CHECK_THROWS(group.start_event(1e5, 600));
  const auto all_watts = [](Group& each, int seconds) {
    double sum = 0;
    for (int i = 0; i < seconds; ++i) {
      for (const ebb::SitePower& power : each.second()) sum += power.total();
    }
    return sum / seconds;
  };
  all_watts(group, 300);
  const double usual = all_watts(group, 60);
  Group broken = group;
  broken.cut_off(2);
  for (Group* each : {&group, &broken}) {
    each->start_event(0.87 * usual, 1200);
    all_watts(*each, 60);
    // Requests that wait are work too, so no site offers its power for nothing.
    const std::vector<ebb::Bid> bids = each->controller(0).bids(5);
    REQUIRE(bids.size() > 2);
    for (std::size_t b = 1; b < bids.size(); ++b) CHECK(bids[b].lost > bids[b - 1].lost);
    CHECK(all_watts(*each, 1100) <= 0.87 * usual);
  }
  // The others give more instead.
  CHECK(broken.controller(2).phase() == Phase::kNormal);
  CHECK(broken.controller(0).target_watts() < group.controller(0).target_watts());
  CHECK(broken.controller(1).target_watts() < group.controller(1).target_watts());
}
