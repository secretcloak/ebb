#include "ebb/planner.hpp"

#include <doctest/doctest.h>

#include <array>

using ebb::Demand;
using ebb::Plan;
using ebb::Planner;

namespace {

constexpr int kServers = 250;

// Close to a busy hour of the real traffic.
const std::array<Demand, ebb::kPriorities> kBusy{
    Demand{150, 330'000, 14'000}, Demand{75, 160'000, 8'000}, Demand{75, 140'000, 9'000}};

int pooled(const Plan& plan) {
  return plan.urgent_servers + plan.standard_servers + plan.flexible_servers;
}

}  // namespace

TEST_CASE("more effort never predicts more power, and respects every limit") {
  const ebb::PlanLimits limits;
  const Planner planner({}, limits, kServers);
  double last = 1e12;
  for (int i = 0; i <= 30; ++i) {
    const Plan plan = planner.at_effort(kBusy, i / 10.0, 0);
    CAPTURE(i);
    // Servers come in whole numbers, so allow the power of one of them.
    CHECK(plan.watts <= last + 3000);
    CHECK(plan.urgent_slowdown <= limits.urgent_slowdown + 1e-6);
    CHECK(plan.standard_slowdown <= limits.standard_slowdown + 1e-6);
    CHECK(pooled(plan) <= kServers);
    last = plan.watts;
  }
}

TEST_CASE("requests that are answered elsewhere do not make the others any faster") {
  const std::array<Demand, ebb::kPriorities> left{kBusy[0], {}, {}};
  Planner planner({}, {}, kServers);
  Demand elsewhere = kBusy[1];
  elsewhere += kBusy[2];
  planner.set_elsewhere(elsewhere);
  // With all flexible requests held back, there are enough servers for everybody.
  const Plan plan = planner.at_effort(left, 1, kServers);
  const Plan all = Planner({}, {}, kServers).at_effort(kBusy, 1, kServers);
  CHECK(plan.urgent_servers == all.urgent_servers);
  CHECK(plan.urgent_slowdown == doctest::Approx(all.urgent_slowdown));
  // The servers of the others can sleep.
  CHECK(plan.watts < 0.9 * all.watts);
}

TEST_CASE("a plan stays within its limit and does no more than it must") {
  const Planner planner({}, {}, kServers);
  const double gentle = planner.at_effort(kBusy, 0, 0).watts;
  const double deepest = planner.at_effort(kBusy, 3, 0).watts;
  REQUIRE(deepest < 0.85 * gentle);
  double last_effort = 3;
  for (const double share : {0.1, 0.4, 0.7, 0.95}) {
    const double limit = deepest + share * (gentle - deepest);
    const Plan plan = planner.within(kBusy, limit, 0);
    CHECK(plan.watts <= limit);
    CHECK(plan.effort < last_effort);
    last_effort = plan.effort;
  }
}

TEST_CASE("an impossible limit gives the deepest cut allowed, and says what it will use") {
  const Planner planner({}, {}, kServers);
  const Plan plan = planner.within(kBusy, 1000, 0);
  CHECK(plan.effort == 3);
  CHECK(plan.watts > 1000);
}

TEST_CASE("catching up starts more held work when there is more room") {
  const Planner planner({}, {}, kServers);
  const double normal = planner.normal(kBusy).watts;
  const Plan tight = planner.catch_up(kBusy, 0.9 * normal, 0);
  const Plan roomy = planner.catch_up(kBusy, 1.05 * normal, 0);
  CHECK(tight.flexible_per_second >= kBusy[2].requests);
  CHECK(roomy.flexible_per_second > tight.flexible_per_second);
  CHECK(roomy.watts <= 1.05 * normal);
  CHECK(roomy.urgent_slowdown <= 1.01);
}

namespace {

ebb::PlanLimits agreement() {
  ebb::PlanLimits limits;
  limits.urgent_agreed = 1.1;
  limits.standard_agreed = 1.4;
  limits.flexible_agreed = 4.0;
  return limits;
}

}  // namespace

TEST_CASE("slowdowns that users agreed to save power before any request has to wait") {
  const Planner planner({}, agreement(), kServers);
  const double usual = planner.normal(kBusy).watts;
  double last = 1.02 * usual;
  CHECK(planner.at_effort(kBusy, -1, 0).watts > 0.9 * usual);
  for (int i = -10; i <= 0; ++i) {
    const Plan plan = planner.at_effort(kBusy, i / 10.0, 0);
    CAPTURE(i);
    CHECK(plan.watts <= 1.05 * last);  // Near a normal day, one more pool can cost a little.
    CHECK(plan.urgent_slowdown <= 1.1 + 1e-6);
    CHECK(plan.standard_slowdown <= 1.4 + 1e-6);
    CHECK(plan.flexible_per_second > kBusy[2].requests);
    CHECK(pooled(plan) <= kServers);
    last = plan.watts;
  }
  CHECK(last < 0.9 * Planner({}, {}, kServers).at_effort(kBusy, 0, 0).watts);
}

TEST_CASE("a plan slows answers no more than it must") {
  const Planner planner({}, agreement(), kServers);
  const double least = planner.at_effort(kBusy, -1, 0).watts;
  const double most = planner.at_effort(kBusy, 0, 0).watts;
  const Plan plan = planner.within(kBusy, 0.5 * (least + most), 0);
  CHECK(plan.effort > -1);
  CHECK(plan.effort < 0);
  CHECK(plan.watts <= 0.5 * (least + most));
  CHECK(plan.watts > 0.95 * 0.5 * (least + most));
}

TEST_CASE("without an agreement there is nothing below effort zero") {
  const Planner planner({}, {}, kServers);
  CHECK(planner.at_effort(kBusy, -1, 0).watts == planner.at_effort(kBusy, 0, 0).watts);
  CHECK(planner.within(kBusy, 1e9, 0).effort == 0);
  // What it costs to let flexible requests wait does not depend on an agreement either.
  CHECK(planner.flexible_servers(kBusy) ==
        Planner({}, agreement(), kServers).flexible_servers(kBusy));
}
