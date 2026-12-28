#include "ebb/sharing.hpp"

#include <algorithm>
#include <stdexcept>

namespace ebb {
namespace {

// Work that can wait moves first, and work that somebody waits for last.
constexpr std::array<Priority, kPriorities> kOrder = {Priority::kFlexible, Priority::kStandard,
                                                      Priority::kUrgent};
constexpr double kUsualAnswer = 200;  // Tokens, until the first answers are finished.
constexpr double kLittle = 1e-3;

}  // namespace

WorkSharing::WorkSharing(const SharingConfig& config, const std::vector<FleetConfig>& fleets)
    : config_(config), shares_(fleets.size(), Shares(fleets.size())) {
  for (const FleetConfig& fleet : fleets) {
    Site site;
    site.hardware = fleet.hardware;
    site.answer_length.fill(kUsualAnswer);
    sites_.push_back(site);
  }
}

void WorkSharing::measure(double seconds, const std::vector<SharingSite>& seen) {
  measured_ += seconds;
  const double w = seconds / std::min(measured_, config_.demand_seconds);
  for (std::size_t i = 0; i < sites_.size(); ++i) {
    Site& site = sites_[i];
    Demand carried;
    for (std::size_t p = 0; p < kPriorities; ++p) {
      const Totals& answered = seen[i].answered[p];
      if (answered.finished > 0) {
        site.answer_length[p] = static_cast<double>(answered.finished_answer_tokens) /
                                static_cast<double>(answered.finished);
      }
      const auto rate = [&](const Totals& now, const Totals& last) {
        const double requests = static_cast<double>(now.requests - last.requests) / seconds;
        return Demand{requests,
                      static_cast<double>(now.prompt_tokens - last.prompt_tokens) / seconds,
                      requests * site.answer_length[p]};
      };
      site.own[p] = site.own[p] * (1 - w);
      site.own[p] += rate(seen[i].offered[p], site.last_offered[p]) * w;
      carried += rate(answered, site.last_answered[p]);
    }
    site.carried = site.carried * (1 - w);
    site.carried += carried * w;
    site.watts += w * (seen[i].watts - site.watts);
    site.last_offered = seen[i].offered;
    site.last_answered = seen[i].answered;
  }
}

double WorkSharing::room(std::size_t i, const SharingSite& seen, const Demand& taken,
                         const Demand& more) const {
  const Site& site = sites_[i];
  const double servers = seen.working;
  Demand own;
  for (const Demand& demand : site.own) own += demand;
  const PoolForecast alone = forecast_pool(site.hardware, own, servers, 1.0);
  const PoolForecast now = forecast_pool(site.hardware, site.carried, servers, 1.0);
  const auto fits = [&](double share) {
    Demand all = own;
    all += taken;
    all += more * share;
    const PoolForecast then = forecast_pool(site.hardware, all, servers, 1.0);
    return then.keeps_up && then.token_seconds <= config_.slowdown * alone.token_seconds &&
           then.reading_share <= config_.most_reading &&
           site.watts + servers * (then.watts - now.watts) <= seen.most_watts;
  };
  if (fits(1)) return 1;
  double low = 0;
  double high = 1;
  while (high - low > kLittle) {
    const double middle = (low + high) / 2;
    (fits(middle) ? low : high) = middle;
  }
  return low;
}

const std::vector<WorkSharing::Shares>& WorkSharing::step(double seconds,
                                                          const std::vector<SharingSite>& seen) {
  if (seen.size() != sites_.size()) {
    throw std::invalid_argument("sharing: every site has to be seen");
  }
  measure(seconds, seen);
  decide_in_ -= seconds;
  if (decide_in_ > 0) return shares_;
  decide_in_ = config_.decide_seconds;

  shares_.assign(sites_.size(), Shares(sites_.size()));
  std::vector<Demand> taken(sites_.size());
  for (const Priority priority : kOrder) {
    const auto p = static_cast<std::size_t>(priority);
    for (std::size_t from = 0; from < sites_.size(); ++from) {
      if (!seen[from].gives) continue;
      double left = config_.most_away[p];
      for (std::size_t to = 0; to < sites_.size() && left > kLittle; ++to) {
        if (to == from || !seen[to].takes || seen[to].working < 1) continue;
        const Demand more = sites_[from].own[p] * left;
        const double share = left * room(to, seen[to], taken[to], more);
        if (share <= kLittle) continue;
        shares_[from][to][p] = share;
        taken[to] += sites_[from].own[p] * share;
        left -= share;
      }
    }
  }
  return shares_;
}

}  // namespace ebb
