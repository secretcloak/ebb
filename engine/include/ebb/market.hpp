// A market for power cuts. The grid needs a cut, sites offer parts of it at a price, and the
// cheapest offers win.
//
// An offer is a list of bids: what the site wants to be paid for staying at some level of power
// instead of its highest one. Offers can have any order, see `divide`.
#pragma once

#include <vector>

#include "ebb/bids.hpp"

namespace ebb {

enum class Payment {
  kOnePrice,  // Every watt gets the price of the most expensive one that was needed. Most real
              // power markets work like this. A large site can gain if it asks for too much.
  kHarm,      // A site gets what the cut would cost the grid more without it. Then no site gains by
              // asking for anything but what the cut costs it (Vickrey, Clarke and Groves).
};

struct Clearing {
  std::vector<double> cut;   // Watts, for each site.
  std::vector<double> paid;  // To each site, in the unit of the offers.
  double price = 0;          // Of the last watt.
  double elsewhere = 0;      // Watts that the grid gets elsewhere, because nobody offers them for
                             // less.
  double cost = 0;           // Of the whole cut, if the offers are true.
};

// `elsewhere_price` is what the grid pays for a watt if it has to get it from somewhere else, such
// as a power plant that runs only for this.
Clearing clear(double cut, const std::vector<std::vector<Bid>>& offers, double elsewhere_price,
               Payment payment);

}  // namespace ebb
