// Percentiles of a long stream of durations, in a small fixed amount of memory.
#pragma once

#include <array>
#include <cstdint>

namespace ebb {

// Buckets grow by 2% each, from a millisecond to about a day, so a percentile is within 1%.
class Histogram {
 public:
  void add(double seconds);
  void merge(const Histogram& other);
  void clear();

  std::uint64_t count() const { return count_; }
  double mean() const;

  // The duration that a share `q` of the entries stays below. Zero if there are no entries.
  double quantile(double q) const;

 private:
  static constexpr int kBuckets = 924;
  std::array<std::uint32_t, kBuckets> buckets_{};
  std::uint64_t count_ = 0;
  double sum_ = 0;
};

}  // namespace ebb
