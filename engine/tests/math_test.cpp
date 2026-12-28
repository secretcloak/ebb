#include "ebb/math.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <cmath>

#include "ebb/random.hpp"

TEST_CASE("logarithm and exponential match the standard library closely") {
  ebb::Random random(3);
  double worst_ln = 0;
  double worst_exp = 0;
  for (int i = 0; i < 200'000; ++i) {
    const double x = std::ldexp(1.0 + random.uniform(), static_cast<int>(random.below(80)) - 40);
    worst_ln = std::max(worst_ln, std::abs(ebb::ln(x) - std::log(x)));
    const double y = 60.0 * random.uniform() - 30.0;
    worst_exp = std::max(worst_exp, std::abs(ebb::exp(y) / std::exp(y) - 1.0));
  }
  CHECK(worst_ln < 1e-14);
  CHECK(worst_exp < 1e-14);
}

TEST_CASE("the edges behave") {
  CHECK(ebb::ln(1.0) == 0.0);
  CHECK(ebb::exp(0.0) == 1.0);
  CHECK(ebb::exp(-1000.0) == 0.0);
  CHECK(std::isinf(ebb::exp(1000.0)));
  CHECK(ebb::pow(0.0, 2.0) == 0.0);
  CHECK(ebb::pow(0.0, 0.0) == 1.0);
  CHECK(ebb::pow(2.0, 10.0) == doctest::Approx(1024.0).epsilon(1e-14));
}
