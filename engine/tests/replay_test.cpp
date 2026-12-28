#include "ebb/replay.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <string>

using ebb::Playback;
using ebb::Priority;
using ebb::Replay;
using ebb::Request;

namespace {

constexpr std::int64_t kStart = 1'715'472'000;

class Bytes {
 public:
  template <typename T>
  Bytes& number(T value) {
    for (std::size_t i = 0; i < sizeof(T); ++i) {
      data.push_back(static_cast<std::byte>(static_cast<std::uint64_t>(value) >> (8 * i)));
    }
    return *this;
  }
  Bytes& text(const std::string& value) {
    for (const char c : value) data.push_back(static_cast<std::byte>(c));
    return *this;
  }
  std::vector<std::byte> data;
};

// One service with 720 ten-second bins: 100 requests in each bin of the first hour, 300 after that.
std::vector<std::byte> two_hours() {
  Bytes out;
  out.text("EBBR").number<std::uint16_t>(1).number<std::uint16_t>(10).number<std::uint8_t>(1);
  out.number<std::uint8_t>(4).text("chat").number<std::int64_t>(kStart);
  out.number<std::uint16_t>(5000).number<std::uint16_t>(2000).number<std::uint16_t>(3000);
  out.number<std::uint32_t>(720);
  for (int i = 0; i < 360; ++i) out.number<std::uint8_t>(100);
  for (int i = 0; i < 360; ++i) out.number<std::uint8_t>(0xAC).number<std::uint8_t>(0x02);
  out.number<std::uint32_t>(2);
  out.number<std::uint16_t>(1).number<std::uint16_t>(1000).number<std::uint16_t>(50);
  out.number<std::uint16_t>(2).number<std::uint16_t>(2000).number<std::uint16_t>(60);
  out.number<std::uint16_t>(3000).number<std::uint16_t>(70);
  return out.data;
}

std::vector<Request> play(double scale, std::uint64_t seed, double until, double step) {
  Playback playback(std::make_shared<Replay>(Replay::parse(two_hours())), kStart, scale, seed);
  std::vector<Request> out;
  for (double t = step; t < until + step; t += step) playback.take_until(std::min(t, until), out);
  return out;
}

}  // namespace

TEST_CASE("a replay file is read back exactly") {
  const Replay replay = Replay::parse(two_hours());
  REQUIRE(replay.services().size() == 1);
  const auto& service = replay.services()[0];
  CHECK(service.name == "chat");
  CHECK(service.counts[0] == 100);
  CHECK(service.counts[719] == 300);
  CHECK(service.mix[2] == doctest::Approx(0.3));
  CHECK(replay.common_start() == kStart);
  CHECK(replay.common_end() == kStart + 7200);
}

TEST_CASE("a file cut short anywhere is refused") {
  const auto good = two_hours();
  for (std::size_t length = 0; length < good.size(); ++length) {
    CHECK_THROWS_AS(Replay::parse(std::span(good).first(length)), std::runtime_error);
  }
  auto longer = good;
  longer.push_back(std::byte{0});
  CHECK_THROWS_AS(Replay::parse(longer), std::runtime_error);
}

TEST_CASE("playback returns requests in order, scaled, with the hour's own sizes") {
  const auto requests = play(2.5, 1, 7200, 7200);
  CHECK(requests.size() == 360 * 250 + 360 * 750);
  CHECK(std::is_sorted(requests.begin(), requests.end(),
                       [](const auto& a, const auto& b) { return a.arrival < b.arrival; }));
  int labels[3] = {};
  for (const auto& r : requests) {
    const bool first_hour = r.arrival < 3600;
    REQUIRE((r.context_tokens == 1000) == first_hour);
    ++labels[static_cast<int>(r.priority)];
  }
  const auto total = static_cast<double>(requests.size());
  CHECK(labels[0] / total == doctest::Approx(0.5).epsilon(0.02));
  CHECK(labels[1] / total == doctest::Approx(0.2).epsilon(0.02));
  CHECK(labels[2] / total == doctest::Approx(0.3).epsilon(0.02));
}

TEST_CASE("the requests do not depend on how often they are asked for") {
  const auto once = play(0.37, 5, 7200, 7200);
  const auto often = play(0.37, 5, 7200, 0.7);
  REQUIRE(once.size() == often.size());
  for (std::size_t i = 0; i < once.size(); ++i) {
    REQUIRE(once[i].arrival == often[i].arrival);
    REQUIRE(once[i].priority == often[i].priority);
  }
}

TEST_CASE("playback past the end of the recording is silent") {
  Playback playback(std::make_shared<Replay>(Replay::parse(two_hours())), kStart + 7190, 1.0, 1);
  std::vector<Request> out;
  playback.take_until(1000, out);
  CHECK(out.size() == 300);
}
