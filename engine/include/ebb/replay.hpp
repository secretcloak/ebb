// Compact recordings of real AI traffic, and the requests that are played back from them.
//
// A recording keeps two things about each service: how many requests arrived in every ten-second
// bin, and a sample of real request sizes for every hour. `python/ebb/replay.py` writes the files
// and describes the format.
#pragma once

#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <span>
#include <string>
#include <vector>

#include "ebb/random.hpp"

namespace ebb {

// How soon a request needs its answer. The public recordings carry no such label, so Ebb adds one.
enum class Priority : std::uint8_t {
  kUrgent = 0,    // Someone is waiting. Never slowed on purpose.
  kStandard = 1,  // May run slower during a grid event.
  kFlexible = 2,  // May wait until the event is over.
};
inline constexpr int kPriorities = 3;

struct Request {
  double arrival = 0;  // Seconds from the start of the playback.
  std::uint16_t context_tokens = 0;
  std::uint16_t generated_tokens = 0;
  Priority priority = Priority::kUrgent;
  std::uint8_t service = 0;
};

struct RequestSize {
  std::uint16_t context_tokens = 0;
  std::uint16_t generated_tokens = 0;
};

struct ServiceRecording {
  std::string name;
  std::int64_t start = 0;                   // Unix time of the first bin.
  std::array<double, kPriorities> mix{};    // Share of requests given each priority.
  std::vector<std::uint32_t> counts;        // Requests in each bin.
  std::vector<std::uint32_t> hour_offsets;  // Where each hour's sizes start, plus the end.
  std::vector<RequestSize> sizes;

  std::int64_t end(int bin_seconds) const {
    return start + static_cast<std::int64_t>(counts.size()) * bin_seconds;
  }
};

class Replay {
 public:
  // Reads a recording. Throws std::runtime_error if the bytes are damaged or cut short.
  static Replay parse(std::span<const std::byte> bytes);

  int bin_seconds() const { return bin_seconds_; }
  const std::vector<ServiceRecording>& services() const { return services_; }

  // The period that every service covers, in Unix time.
  std::int64_t common_start() const;
  std::int64_t common_end() const;

 private:
  int bin_seconds_ = 0;
  std::vector<ServiceRecording> services_;
};

// Plays a recording back as single requests, in order of arrival.
//
// The same recording, start, scale and seed always give the same requests, whatever the fleet does
// with them. That lets a run with a grid event be compared with its exact twin without one.
class Playback {
 public:
  // `scale` multiplies the traffic: 10 turns every recorded request into ten.
  Playback(std::shared_ptr<const Replay> replay, std::int64_t start, double scale,
           std::uint64_t seed);

  // Appends the requests that arrive before `until`, in seconds from the start. Each request is
  // returned once.
  void take_until(double until, std::vector<Request>& out);

 private:
  void load_next_bin();

  std::shared_ptr<const Replay> replay_;
  std::int64_t start_;
  double scale_;
  Random random_;
  std::int64_t next_bin_ = 0;
  std::vector<Request> pending_;
  std::size_t next_pending_ = 0;
};

}  // namespace ebb
