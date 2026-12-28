// A small steady recording for tests.
#pragma once

#include <cstddef>
#include <cstdint>
#include <memory>
#include <vector>

#include "ebb/replay.hpp"

inline constexpr std::int64_t kReplayStart = 1'715'472'000;

// Two hours of one service with the same number of requests in every ten-second bin.
inline std::shared_ptr<const ebb::Replay> steady_replay(std::uint8_t per_bin) {
  std::vector<std::byte> out;
  const auto number = [&](std::uint64_t value, int bytes) {
    for (int i = 0; i < bytes; ++i) out.push_back(static_cast<std::byte>(value >> (8 * i)));
  };
  number(0x52424245, 4);
  number(1, 2);
  number(10, 2);
  number(1, 1);
  number(1, 1);
  number('x', 1);
  number(static_cast<std::uint64_t>(kReplayStart), 8);
  number(5000, 2);
  number(2500, 2);
  number(2500, 2);
  number(720, 4);
  for (int i = 0; i < 720; ++i) number(per_bin, 1);
  number(2, 4);
  for (int hour = 0; hour < 2; ++hour) {
    number(4, 2);
    for (const int prompt : {200, 900, 1800, 5000}) {
      number(static_cast<std::uint64_t>(prompt), 2);
      number(static_cast<std::uint64_t>(prompt / 20 + 20), 2);
    }
  }
  return std::make_shared<const ebb::Replay>(ebb::Replay::parse(out));
}
