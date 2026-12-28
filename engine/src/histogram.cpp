#include "ebb/histogram.hpp"

#include <algorithm>
#include <cmath>

#include "ebb/math.hpp"

namespace ebb {
namespace {

constexpr double kSmallest = 0.001;
constexpr double kLogGrowth = 0.019802627296179713;  // ln 1.02

}  // namespace

void Histogram::add(double seconds) {
  const double position = ln(std::max(seconds, kSmallest) / kSmallest) / kLogGrowth;
  ++buckets_[static_cast<std::size_t>(std::min(position, kBuckets - 1.0))];
  ++count_;
  sum_ += seconds;
}

void Histogram::merge(const Histogram& other) {
  for (std::size_t i = 0; i < buckets_.size(); ++i) buckets_[i] += other.buckets_[i];
  count_ += other.count_;
  sum_ += other.sum_;
}

void Histogram::clear() { *this = Histogram(); }

double Histogram::mean() const { return count_ == 0 ? 0.0 : sum_ / static_cast<double>(count_); }

double Histogram::quantile(double q) const {
  if (count_ == 0) return 0.0;
  const double wanted = std::clamp(q, 0.0, 1.0) * static_cast<double>(count_);
  std::uint64_t seen = 0;
  for (std::size_t i = 0; i < buckets_.size(); ++i) {
    seen += buckets_[i];
    if (seen > 0 && static_cast<double>(seen) >= wanted) {
      return kSmallest * ebb::exp((static_cast<double>(i) + 0.5) * kLogGrowth);
    }
  }
  return kSmallest * ebb::exp(kBuckets * kLogGrowth);
}

}  // namespace ebb
