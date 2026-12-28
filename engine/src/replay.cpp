#include "ebb/replay.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

constexpr std::uint32_t kMagic = 0x52424245;  // "EBBR" in little-endian order.
constexpr std::uint16_t kVersion = 1;
constexpr int kSecondsPerHour = 3600;

class Reader {
 public:
  explicit Reader(std::span<const std::byte> bytes) : bytes_(bytes) {}

  template <typename T>
  T number() {
    std::uint64_t value = 0;
    for (std::size_t i = 0; i < sizeof(T); ++i) value |= std::uint64_t{byte()} << (8 * i);
    return static_cast<T>(value);
  }

  // Seven bits per byte, lowest first; the top bit says that more follow.
  std::uint32_t varint() {
    std::uint64_t value = 0;
    for (int shift = 0; shift < 35; shift += 7) {
      const std::uint8_t part = byte();
      value |= std::uint64_t{part & 0x7FU} << shift;
      if ((part & 0x80U) == 0) {
        if (value > std::numeric_limits<std::uint32_t>::max()) break;
        return static_cast<std::uint32_t>(value);
      }
    }
    throw std::runtime_error("replay: a number is too large");
  }

  std::string text(std::size_t length) {
    require(length);
    std::string out(length, '\0');
    for (char& c : out) c = static_cast<char>(byte());
    return out;
  }

  // Fails early, so that a damaged length cannot make us reserve a huge amount of memory.
  void require(std::size_t count) const {
    if (count > bytes_.size() - at_) throw std::runtime_error("replay: the file is cut short");
  }

  bool finished() const { return at_ == bytes_.size(); }

 private:
  std::uint8_t byte() {
    require(1);
    return std::to_integer<std::uint8_t>(bytes_[at_++]);
  }

  std::span<const std::byte> bytes_;
  std::size_t at_ = 0;
};

}  // namespace

Replay Replay::parse(std::span<const std::byte> bytes) {
  Reader in(bytes);
  if (in.number<std::uint32_t>() != kMagic) throw std::runtime_error("replay: not a replay file");
  if (in.number<std::uint16_t>() != kVersion) {
    throw std::runtime_error("replay: unknown file version");
  }
  Replay replay;
  replay.bin_seconds_ = in.number<std::uint16_t>();
  if (replay.bin_seconds_ == 0 || kSecondsPerHour % replay.bin_seconds_ != 0) {
    throw std::runtime_error("replay: a bin must divide an hour");
  }
  const auto service_count = in.number<std::uint8_t>();
  if (service_count == 0) throw std::runtime_error("replay: no services");

  for (int s = 0; s < service_count; ++s) {
    ServiceRecording service;
    service.name = in.text(in.number<std::uint8_t>());
    service.start = in.number<std::int64_t>();
    double total = 0;
    for (double& share : service.mix) {
      share = in.number<std::uint16_t>() / 10'000.0;
      total += share;
    }
    if (std::abs(total - 1.0) > 1e-9) throw std::runtime_error("replay: shares must add up to 1");

    const auto bins = in.number<std::uint32_t>();
    in.require(bins);
    service.counts.resize(bins);
    for (auto& count : service.counts) count = in.varint();

    const auto hours = in.number<std::uint32_t>();
    const std::uint32_t bins_per_hour = kSecondsPerHour / replay.bin_seconds_;
    if (hours != (std::uint64_t{bins} + bins_per_hour - 1) / bins_per_hour) {
      throw std::runtime_error("replay: hours and bins disagree");
    }
    service.hour_offsets.push_back(0);
    for (std::uint32_t h = 0; h < hours; ++h) {
      const auto count = in.number<std::uint16_t>();
      in.require(std::size_t{count} * 4);
      for (int i = 0; i < count; ++i) {
        const auto context = in.number<std::uint16_t>();
        const auto generated = in.number<std::uint16_t>();
        service.sizes.push_back({context, generated});
      }
      service.hour_offsets.push_back(static_cast<std::uint32_t>(service.sizes.size()));
    }
    for (std::uint32_t b = 0; b < bins; ++b) {
      const std::uint32_t h = b / bins_per_hour;
      if (service.counts[b] > 0 && service.hour_offsets[h] == service.hour_offsets[h + 1]) {
        throw std::runtime_error("replay: an hour has requests but no sizes");
      }
    }
    replay.services_.push_back(std::move(service));
  }
  if (!in.finished()) throw std::runtime_error("replay: unexpected bytes at the end");
  return replay;
}

std::int64_t Replay::common_start() const {
  std::int64_t latest = services_.front().start;
  for (const auto& service : services_) latest = std::max(latest, service.start);
  return latest;
}

std::int64_t Replay::common_end() const {
  std::int64_t earliest = services_.front().end(bin_seconds_);
  for (const auto& service : services_) earliest = std::min(earliest, service.end(bin_seconds_));
  return earliest;
}

Playback::Playback(std::shared_ptr<const Replay> replay, std::int64_t start, double scale,
                   std::uint64_t seed)
    : replay_(std::move(replay)), start_(start), scale_(scale), random_(seed) {
  if (!(scale >= 0.0) || !std::isfinite(scale)) {
    throw std::invalid_argument("playback: scale must be zero or more");
  }
  for (const auto& service : replay_->services()) {
    if ((start - service.start) % replay_->bin_seconds() != 0) {
      throw std::invalid_argument("playback: start must fall on a bin boundary");
    }
  }
}

void Playback::load_next_bin() {
  pending_.clear();
  next_pending_ = 0;
  const int width = replay_->bin_seconds();
  const std::int64_t bins_per_hour = kSecondsPerHour / width;
  const double bin_start = static_cast<double>(next_bin_ * width);

  for (std::size_t s = 0; s < replay_->services().size(); ++s) {
    const ServiceRecording& service = replay_->services()[s];
    const std::int64_t bin = (start_ - service.start) / width + next_bin_;
    if (start_ + next_bin_ * width < service.start) continue;
    if (bin >= static_cast<std::int64_t>(service.counts.size())) continue;

    // Scaling keeps the recorded ups and downs at their recorded relative size. Real traffic at
    // ten times the volume would be smoother, so this errs on the hard side.
    const double wanted = service.counts[static_cast<std::size_t>(bin)] * scale_;
    auto count = static_cast<std::uint64_t>(wanted);
    if (random_.uniform() < wanted - static_cast<double>(count)) ++count;

    const auto hour = static_cast<std::size_t>(bin / bins_per_hour);
    const std::uint32_t first = service.hour_offsets[hour];
    const std::uint32_t sizes = service.hour_offsets[hour + 1] - first;
    for (std::uint64_t i = 0; i < count; ++i) {
      Request request;
      request.arrival = bin_start + random_.uniform() * width;
      const RequestSize size = service.sizes[first + random_.below(sizes)];
      request.context_tokens = size.context_tokens;
      request.generated_tokens = size.generated_tokens;
      const double label = random_.uniform();
      request.priority = label < service.mix[0]                    ? Priority::kUrgent
                         : label < service.mix[0] + service.mix[1] ? Priority::kStandard
                                                                   : Priority::kFlexible;
      request.service = static_cast<std::uint8_t>(s);
      pending_.push_back(request);
    }
  }
  // Stable, so that the order never depends on how a standard library sorts equal keys.
  std::stable_sort(pending_.begin(), pending_.end(),
                   [](const Request& a, const Request& b) { return a.arrival < b.arrival; });
  ++next_bin_;
}

void Playback::take_until(double until, std::vector<Request>& out) {
  for (;;) {
    while (next_pending_ < pending_.size() && pending_[next_pending_].arrival < until) {
      out.push_back(pending_[next_pending_++]);
    }
    if (next_pending_ < pending_.size()) return;
    if (static_cast<double>(next_bin_ * replay_->bin_seconds()) >= until) return;
    load_next_bin();
  }
}

}  // namespace ebb
