#include "ebb/market.hpp"

#include <algorithm>
#include <cstddef>

namespace ebb {
namespace {

struct Result {
  Division division;
  std::vector<double> cut;
  std::vector<double> cost;
  double all = 0;
};

Result cheapest(double cut, std::vector<std::vector<Bid>> offers, double elsewhere_price) {
  // The last offer is the one from elsewhere. It is always enough.
  offers.push_back({{cut, 0}, {0, cut * elsewhere_price}});
  std::vector<double> highest;
  double usual = 0;
  for (const std::vector<Bid>& bids : offers) {
    // Less power for less money is not an offer to use more.
    const Division free = divide(1e30, {bids});
    highest.push_back(free.watts.front());
    usual += highest.back();
  }
  Result out;
  out.division = divide(usual - cut, offers);
  for (std::size_t i = 0; i < offers.size(); ++i) {
    out.cut.push_back(highest[i] - out.division.watts[i]);
    out.cost.push_back(lost_at(out.division.watts[i], offers[i]));
    out.all += out.cost.back();
  }
  return out;
}

}  // namespace

Clearing clear(double cut, const std::vector<std::vector<Bid>>& offers, double elsewhere_price,
               Payment payment) {
  Clearing out;
  out.cut.assign(offers.size(), 0);
  out.paid.assign(offers.size(), 0);
  if (cut <= 0) return out;
  const Result best = cheapest(cut, offers, elsewhere_price);
  out.cut.assign(best.cut.begin(), best.cut.end() - 1);
  out.elsewhere = best.cut.back();
  out.price = best.division.price;
  out.cost = best.all;
  for (std::size_t i = 0; i < offers.size(); ++i) {
    if (out.cut[i] <= 0) continue;
    if (payment == Payment::kOnePrice) {
      out.paid[i] = out.price * out.cut[i];
    } else {
      std::vector<std::vector<Bid>> others = offers;
      others[i].clear();
      out.paid[i] = cheapest(cut, others, elsewhere_price).all - (best.all - best.cost[i]);
    }
  }
  return out;
}

}  // namespace ebb
