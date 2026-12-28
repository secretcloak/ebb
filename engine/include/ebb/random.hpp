// Repeatable random numbers.
//
// The standard library's distributions may give different numbers on different compilers. A run in
// the browser has to match the same run in Python, bit for bit, so the engine has its own.
#pragma once

#include <array>
#include <cstdint>

namespace ebb {

// xoshiro256** by Blackman and Vigna, seeded with splitmix64.
class Random {
 public:
  explicit Random(std::uint64_t seed);

  std::uint64_t next();

  // Uniform in [0, 1).
  double uniform();

  // Uniform integer in [0, bound). `bound` must be positive.
  std::uint32_t below(std::uint32_t bound);

  // Exponential with the given mean.
  double exponential(double mean);

  // Standard normal.
  double normal();

  // Number of events in a Poisson process with the given mean.
  std::uint64_t poisson(double mean);

 private:
  std::array<std::uint64_t, 4> state_{};
};

// Mixes a value into a well-spread 64-bit hash. Used to give a request the same label in every run.
std::uint64_t mix64(std::uint64_t value);

}  // namespace ebb
