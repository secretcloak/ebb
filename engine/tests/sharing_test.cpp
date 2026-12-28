#include "ebb/sharing.hpp"

#include <doctest/doctest.h>

#include <cstdint>
#include <vector>

using ebb::FleetConfig;
using ebb::Priority;
using ebb::SharingConfig;
using ebb::SharingSite;
using ebb::Totals;
using ebb::WorkSharing;

namespace {

constexpr auto kUrgent = static_cast<std::size_t>(Priority::kUrgent);
constexpr auto kStandard = static_cast<std::size_t>(Priority::kStandard);
constexpr auto kFlexible = static_cast<std::size_t>(Priority::kFlexible);

// Sites with 100 servers and steady traffic, of which each knows only what it measures.
struct Sites {
  explicit Sites(std::size_t count, const SharingConfig& config = {})
      : sharing(config, std::vector<FleetConfig>(count)), seen(count), each_second(count, 100) {
    for (SharingSite& site : seen) {
      site.working = 100;
      site.watts = 200'000;
      site.most_watts = 300'000;
    }
  }

  const std::vector<WorkSharing::Shares>& run(int seconds) {
    const std::vector<WorkSharing::Shares>* shares = nullptr;
    for (int second = 0; second < seconds; ++second) {
      for (std::size_t i = 0; i < seen.size(); ++i) {
        for (std::size_t p = 0; p < ebb::kPriorities; ++p) {
          for (Totals* totals : {&seen[i].offered[p], &seen[i].answered[p]}) {
            totals->requests += each_second[i];
            totals->prompt_tokens += 1000 * each_second[i];
            totals->finished += each_second[i];
            totals->finished_answer_tokens += 200 * each_second[i];
          }
        }
      }
      shares = &sharing.step(1, seen);
    }
    return *shares;
  }

  WorkSharing sharing;
  std::vector<SharingSite> seen;
  std::vector<std::uint64_t> each_second;
};

double away(const WorkSharing::Shares& shares, std::size_t priority) {
  double sum = 0;
  for (const auto& to : shares) sum += to[priority];
  return sum;
}

}  // namespace

TEST_CASE("work moves only while a site has to use less power") {
  Sites sites(2);
  sites.each_second = {40, 100};
  CHECK(away(sites.run(60)[0], kFlexible) == 0);
  sites.seen[0].gives = true;
  const auto shares = sites.run(60);
  CHECK(shares[0][1][kFlexible] == doctest::Approx(1));
  CHECK(shares[0][1][kStandard] == doctest::Approx(1));
  CHECK(shares[0][1][kUrgent] == 0);  // Not allowed, unless somebody says so.
  CHECK(away(shares[1], kFlexible) == 0);
  sites.seen[0].gives = false;
  CHECK(away(sites.run(10)[0], kFlexible) == 0);
}

TEST_CASE("a site that has to use less power itself takes nothing") {
  Sites sites(3);
  for (std::size_t i = 0; i < 2; ++i) {
    sites.seen[i].gives = true;
    sites.seen[i].takes = false;
  }
  const auto shares = sites.run(60);
  for (std::size_t from = 0; from < 2; ++from) {
    CHECK(shares[from][0][kFlexible] == 0);
    CHECK(shares[from][1][kFlexible] == 0);
    CHECK(shares[from][2][kFlexible] > 0);
  }
}

TEST_CASE("nobody takes more than its grid connection allows, and work that can wait goes first") {
  Sites sites(2);
  sites.seen[0].gives = true;
  sites.seen[1].most_watts = 201'000;
  const auto shares = sites.run(60);
  CHECK(shares[0][1][kFlexible] > 0.02);
  CHECK(shares[0][1][kFlexible] < 0.98);
  CHECK(shares[0][1][kStandard] < 0.01);
  sites.seen[1].most_watts = 199'000;
  CHECK(away(sites.run(10)[0], kFlexible) == 0);
}

TEST_CASE("a busy site takes only what does not slow its own answers") {
  Sites sites(2);
  sites.seen[0].gives = true;
  sites.each_second = {400, 100};
  const double quiet = away(sites.run(60)[0], kFlexible);
  Sites busy(2);
  busy.seen[0].gives = true;
  busy.each_second = {400, 400};
  CHECK(away(busy.run(60)[0], kFlexible) < quiet);
}

TEST_CASE("what one site cannot take goes to the next one") {
  Sites sites(3);
  sites.seen[0].gives = true;
  sites.seen[1].most_watts = 201'000;
  const auto shares = sites.run(60);
  CHECK(shares[0][1][kFlexible] > 0.02);
  CHECK(shares[0][2][kFlexible] > 0.02);
  CHECK(away(shares[0], kFlexible) == doctest::Approx(1).epsilon(0.01));
}
