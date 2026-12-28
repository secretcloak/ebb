#include "ebb/random.hpp"

#include <doctest/doctest.h>

#include <array>
#include <cmath>

using ebb::Random;

namespace {

template <typename Draw>
std::array<double, 2> mean_and_variance(Draw draw, int count) {
  double sum = 0;
  double squares = 0;
  for (int i = 0; i < count; ++i) {
    const double x = draw();
    sum += x;
    squares += x * x;
  }
  const double mean = sum / count;
  return {mean, squares / count - mean * mean};
}

}  // namespace

TEST_CASE("the same seed gives the same numbers, on every platform") {
  // Fixed expected values: if they change, saved results no longer reproduce.
  Random random(42);
  CHECK(random.next() == 0x15780b2e0c2ec716ULL);
  CHECK(random.next() == 0x6104d9866d113a7eULL);
}

TEST_CASE("different seeds give different streams") {
  Random a(1);
  Random b(2);
  int equal = 0;
  for (int i = 0; i < 1000; ++i) equal += a.next() == b.next();
  CHECK(equal == 0);
}

TEST_CASE("uniform numbers stay in range and are spread evenly") {
  Random random(7);
  const auto [mean, variance] = mean_and_variance(
      [&] {
        const double x = random.uniform();
        REQUIRE(x >= 0.0);
        REQUIRE(x < 1.0);
        return x;
      },
      200'000);
  CHECK(mean == doctest::Approx(0.5).epsilon(0.01));
  CHECK(variance == doctest::Approx(1.0 / 12.0).epsilon(0.02));
}

TEST_CASE("bounded integers cover every value about equally often") {
  Random random(9);
  std::array<int, 7> seen{};
  for (int i = 0; i < 70'000; ++i) ++seen.at(random.below(7));
  for (const int count : seen) CHECK(std::abs(count - 10'000) < 500);
}

TEST_CASE("exponential, normal and Poisson draws have the right mean and variance") {
  Random random(11);
  const auto wait = mean_and_variance([&] { return random.exponential(3.0); }, 200'000);
  CHECK(wait[0] == doctest::Approx(3.0).epsilon(0.02));
  CHECK(wait[1] == doctest::Approx(9.0).epsilon(0.04));

  const auto normal = mean_and_variance([&] { return random.normal(); }, 200'000);
  CHECK(std::abs(normal[0]) < 0.01);
  CHECK(normal[1] == doctest::Approx(1.0).epsilon(0.02));

  for (const double mean : {0.3, 12.0, 250.0}) {
    const auto count =
        mean_and_variance([&] { return static_cast<double>(random.poisson(mean)); }, 100'000);
    CHECK(count[0] == doctest::Approx(mean).epsilon(0.02));
    CHECK(count[1] == doctest::Approx(mean).epsilon(0.04));
  }
  CHECK(random.poisson(0.0) == 0);
}
