#include "ebb/random.hpp"

#include <bit>
#include <cmath>

#include "ebb/math.hpp"

namespace ebb {

std::uint64_t mix64(std::uint64_t value) {
  value += 0x9e3779b97f4a7c15ULL;
  value = (value ^ (value >> 30)) * 0xbf58476d1ce4e5b9ULL;
  value = (value ^ (value >> 27)) * 0x94d049bb133111ebULL;
  return value ^ (value >> 31);
}

Random::Random(std::uint64_t seed) {
  for (auto& word : state_) {
    word = mix64(seed);
    seed += 0x9e3779b97f4a7c15ULL;
  }
}

std::uint64_t Random::next() {
  const std::uint64_t result = std::rotl(state_[1] * 5, 7) * 9;
  const std::uint64_t t = state_[1] << 17;
  state_[2] ^= state_[0];
  state_[3] ^= state_[1];
  state_[1] ^= state_[2];
  state_[0] ^= state_[3];
  state_[2] ^= t;
  state_[3] = std::rotl(state_[3], 45);
  return result;
}

double Random::uniform() { return static_cast<double>(next() >> 11) * 0x1.0p-53; }

std::uint32_t Random::below(std::uint32_t bound) {
  // Lemire's method, with rejection so that every value is equally likely.
  std::uint64_t product = (next() >> 32) * bound;
  auto low = static_cast<std::uint32_t>(product);
  if (low < bound) {
    const std::uint32_t threshold = (0U - bound) % bound;
    while (low < threshold) {
      product = (next() >> 32) * bound;
      low = static_cast<std::uint32_t>(product);
    }
  }
  return static_cast<std::uint32_t>(product >> 32);
}

double Random::exponential(double mean) { return -mean * ln(1.0 - uniform()); }

double Random::normal() {
  // Marsaglia's polar method. It needs no sine or cosine, whose last digit differs by platform.
  for (;;) {
    const double u = 2.0 * uniform() - 1.0;
    const double v = 2.0 * uniform() - 1.0;
    const double r = u * u + v * v;
    if (r > 0.0 && r < 1.0) return u * std::sqrt(-2.0 * ln(r) / r);
  }
}

std::uint64_t Random::poisson(double mean) {
  if (mean <= 0.0) return 0;
  // Small means: multiply uniforms (Knuth). Large means: split into parts that are small enough,
  // which stays exact because a sum of Poisson counts is a Poisson count.
  constexpr double kPart = 32.0;
  std::uint64_t total = 0;
  while (mean > 0.0) {
    const double part = mean < kPart ? mean : kPart;
    mean -= part;
    const double limit = ebb::exp(-part);
    double product = uniform();
    while (product > limit) {
      ++total;
      product *= uniform();
    }
  }
  return total;
}

}  // namespace ebb
