#include "ebb/bids.hpp"

#include <algorithm>
#include <cstddef>

namespace ebb {
namespace {

// What the next watts cost, from one bid to another one with less power.
struct Piece {
  std::size_t site = 0;
  double watts = 0;
  double price = 0;
};

double price(const Bid& more, const Bid& less) {
  return (less.lost - more.lost) / (more.watts - less.watts);
}

// The lower convex hull, from the most power to the least.
std::vector<Bid> hull(std::vector<Bid> bids) {
  std::sort(bids.begin(), bids.end(), [](const Bid& a, const Bid& b) {
    return a.watts > b.watts || (a.watts == b.watts && a.lost < b.lost);
  });
  std::vector<Bid> out;
  for (const Bid& bid : bids) {
    if (!out.empty() && bid.watts == out.back().watts) continue;
    // Whoever loses less with less power can do the same with more.
    for (Bid& more : out) more.lost = std::min(more.lost, bid.lost);
    while (out.size() > 1 && price(out.back(), bid) <= price(out[out.size() - 2], out.back())) {
      out.pop_back();
    }
    out.push_back(bid);
  }
  return out;
}

}  // namespace

double lost_at(double watts, const std::vector<Bid>& bids) {
  const std::vector<Bid> all = hull(bids);
  if (all.empty()) return 0;
  // The first bid costs nothing extra: a site without a limit is there anyway.
  const double free = all.front().lost;
  for (std::size_t b = 1; b < all.size(); ++b) {
    if (watts > all[b].watts) {
      const double less = std::max(0.0, all[b - 1].watts - watts);
      return all[b - 1].lost - free + less * price(all[b - 1], all[b]);
    }
  }
  return all.back().lost - free;
}

Division divide(double watts, const std::vector<std::vector<Bid>>& sites) {
  Division out;
  std::vector<Piece> pieces;
  double all = 0;
  for (std::size_t i = 0; i < sites.size(); ++i) {
    const std::vector<Bid> bids = hull(sites[i]);
    out.watts.push_back(bids.empty() ? 0 : bids.front().watts);
    all += out.watts.back();
    for (std::size_t b = 1; b < bids.size(); ++b) {
      pieces.push_back({i, bids[b - 1].watts - bids[b].watts, price(bids[b - 1], bids[b])});
    }
  }
  // The pieces of one site are in order already, and stay so.
  std::stable_sort(pieces.begin(), pieces.end(),
                   [](const Piece& a, const Piece& b) { return a.price < b.price; });
  for (const Piece& piece : pieces) {
    if (all <= watts) break;
    const double less = std::min(piece.watts, all - watts);
    out.watts[piece.site] -= less;
    out.price = piece.price;
    all -= less;
  }
  out.missing = std::max(0.0, all - watts);
  return out;
}

}  // namespace ebb
