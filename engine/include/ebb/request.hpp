// One request to an AI model.
#pragma once

#include <cstdint>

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

}  // namespace ebb
