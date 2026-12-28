// Divides a power limit between several sites so that all of them together lose the least work.
//
// Every site says what it would lose at some levels of power, in seconds of GPU time. The site that
// loses the least for the next watt gives it up first, and so on until the limit is reached. In the
// end the next watt costs the same everywhere, and that is its price.
#pragma once

#include <vector>

namespace ebb {

struct Bid {
  double watts = 0;
  double lost = 0;  // Work, compared with a site that may use as much power as it wants.
};

struct Division {
  std::vector<double> watts;  // For each site.
  double price = 0;           // What the last watt cost.
  double missing = 0;         // Watts above the limit if everybody gives all they offered.
};

// The bids of each site can have any order. A site without any gets no watts, and what it uses
// anyway has to be taken off `watts` before. If two bids are not on a convex curve, both can only
// be used in part, and the watts between them count as if they were.
Division divide(double watts, const std::vector<std::vector<Bid>>& sites);

// What a site loses at this power according to its bids. Above its highest bid that is nothing, and
// below the lowest one as much as there.
double lost_at(double watts, const std::vector<Bid>& bids);

}  // namespace ebb
