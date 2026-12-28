#include "ebb/market.hpp"

#include <doctest/doctest.h>

#include <cstddef>
#include <random>
#include <vector>

using ebb::Bid;
using ebb::clear;
using ebb::Clearing;
using ebb::Payment;

namespace {

using Offers = std::vector<std::vector<Bid>>;

// Offers get more expensive with every step, and every site has other prices.
Offers random_offers(std::mt19937& random, std::size_t sites) {
  std::uniform_real_distribution<double> uniform(0.1, 1);
  Offers offers(sites);
  for (std::vector<Bid>& bids : offers) {
    double price = 0;
    double asked = 0;
    const double step = 10 * uniform(random);
    for (int b = 0; b < 6; ++b) {
      bids.push_back({100 - step * b, asked});
      price += uniform(random);
      asked += price * step;
    }
  }
  return offers;
}

std::vector<Bid> times(std::vector<Bid> bids, double factor) {
  for (Bid& bid : bids) bid.lost *= factor;
  return bids;
}

}  // namespace

TEST_CASE("the cheapest offers supply the cut") {
  const Offers offers{{{100, 0}, {80, 20}}, {{200, 0}, {150, 100}}, {{50, 0}, {0, 500}}};
  // Twenty watts at a price of 1 and thirty at 2.
  const Clearing one = clear(50, offers, 7, Payment::kOnePrice);
  CHECK(one.cut[0] == doctest::Approx(20));
  CHECK(one.cut[1] == doctest::Approx(30));
  CHECK(one.cut[2] == doctest::Approx(0));
  CHECK(one.price == doctest::Approx(2));
  CHECK(one.paid[0] == doctest::Approx(40));
  CHECK(one.paid[1] == doctest::Approx(60));
  CHECK(one.paid[2] == 0);
  CHECK(one.cost == doctest::Approx(80));
  CHECK(one.elsewhere == doctest::Approx(0));

  // Without the first site the second one would supply twenty more at a price of 2. Without the
  // second one, thirty would come from elsewhere at 7, which is less than the third one wants.
  const Clearing harm = clear(50, offers, 7, Payment::kHarm);
  CHECK(harm.cut == one.cut);
  CHECK(harm.paid[0] == doctest::Approx(40));
  CHECK(harm.paid[1] == doctest::Approx(210));
}

TEST_CASE("what nobody offers for less comes from elsewhere") {
  const Offers offers{{{100, 0}, {80, 20}, {60, 220}}};
  const Clearing some = clear(50, offers, 5, Payment::kOnePrice);
  CHECK(some.cut[0] == doctest::Approx(20));
  CHECK(some.elsewhere == doctest::Approx(30));
  CHECK(some.price == doctest::Approx(5));
  CHECK(some.cost == doctest::Approx(170));
  CHECK(clear(0, offers, 5, Payment::kHarm).paid[0] == 0);
  const Clearing nobody = clear(10, {{}}, 5, Payment::kHarm);
  CHECK(nobody.elsewhere == doctest::Approx(10));
  CHECK(nobody.paid[0] == 0);
}

TEST_CASE("nobody is paid less than they asked for") {
  std::mt19937 random(5);
  for (int round = 0; round < 50; ++round) {
    const Offers offers = random_offers(random, 4);
    for (const Payment payment : {Payment::kOnePrice, Payment::kHarm}) {
      const Clearing c = clear(60, offers, 6, payment);
      double all = c.elsewhere;
      for (std::size_t i = 0; i < offers.size(); ++i) {
        CHECK(c.paid[i] >= ebb::lost_at(100 - c.cut[i], offers[i]) - 1e-9);
        all += c.cut[i];
      }
      CHECK(all == doctest::Approx(60));
    }
  }
}

TEST_CASE("asking for the true cost is best if a site is paid the harm of its absence") {
  std::mt19937 random(6);
  double most_gained = 0;
  for (int round = 0; round < 50; ++round) {
    const Offers truth = random_offers(random, 4);
    const auto gain = [&](double factor, Payment payment) {
      Offers offers = truth;
      offers[0] = times(offers[0], factor);
      const Clearing c = clear(60, offers, 6, payment);
      return c.paid[0] - ebb::lost_at(100 - c.cut[0], truth[0]);
    };
    for (const double factor : {0.2, 0.5, 0.8, 0.95, 1.05, 1.3, 2.0, 5.0}) {
      CHECK(gain(factor, Payment::kHarm) <= gain(1, Payment::kHarm) + 1e-9);
      most_gained =
          std::max(most_gained, gain(factor, Payment::kOnePrice) - gain(1, Payment::kOnePrice));
    }
  }
  // With one price for all it is not.
  CHECK(most_gained > 1);
}
