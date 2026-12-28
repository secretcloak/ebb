#include "ebb/settings.hpp"

#include <algorithm>
#include <stdexcept>

namespace ebb {
namespace {

// Which unused servers may sleep: first those that already do, then those furthest from the pools,
// because the nearest are needed first when a pool grows.
void choose_sleepers(const Settings& settings, const std::vector<bool>& resting,
                     std::vector<Duty>& out) {
  const auto first = static_cast<std::size_t>(settings.urgent_servers);
  const std::size_t last = std::min(pool(settings, out.size(), Priority::kFlexible).first,
                                    pool(settings, out.size(), Priority::kStandard).first);
  int left = settings.sleeping_servers;
  for (std::size_t i = first; i < last && left > 0; ++i) {
    if (resting[i]) {
      out[i].sleeps = true;
      --left;
    }
  }
  const std::size_t middle = (first + last) / 2;
  for (std::size_t step = 0; step < last - first && left > 0; ++step) {
    const std::size_t offset = (step + 1) / 2;
    const std::size_t i = step % 2 == 0 ? middle + offset : middle - offset;
    if (i >= first && i < last && !out[i].sleeps) {
      out[i].sleeps = true;
      --left;
    }
  }
}

}  // namespace

Range pool(const Settings& settings, std::size_t servers, Priority priority) {
  if (!settings.pooled) return {0, servers};
  const auto urgent = static_cast<std::size_t>(settings.urgent_servers);
  const auto standard = static_cast<std::size_t>(settings.standard_servers);
  const auto flexible = static_cast<std::size_t>(settings.flexible_servers);
  if (priority == Priority::kUrgent) return {0, urgent};
  if (priority == Priority::kFlexible && flexible > 0) {
    return {servers - standard - flexible, flexible};
  }
  return {servers - standard, standard};
}

Settings fit(const Settings& settings, int servers) {
  Settings out = settings;
  if (!settings.pooled) return out;
  if (servers < 2) {
    out = {};
    out.flexible_per_second = settings.flexible_per_second;
    return out;
  }
  int excess = out.urgent_servers + out.standard_servers + out.flexible_servers - servers;
  const auto shrink = [&](int& pool, int least) {
    const int fewer = std::clamp(excess, 0, std::max(0, pool - least));
    pool -= fewer;
    excess -= fewer;
  };
  shrink(out.flexible_servers, 0);
  shrink(out.standard_servers, 1);
  shrink(out.urgent_servers, 1);
  return out;
}

std::vector<Duty> duties(const Settings& settings, const std::vector<bool>& resting) {
  if (settings.pooled &&
      (settings.urgent_servers < 1 || settings.standard_servers < 1 ||
       settings.flexible_servers < 0 ||
       settings.urgent_servers + settings.standard_servers + settings.flexible_servers >
           static_cast<int>(resting.size()))) {
    throw std::invalid_argument(
        "settings: the pools must fit, with a server each for urgent and standard requests");
  }
  std::vector<Duty> out(resting.size());
  for (std::size_t p = 0; p < kPriorities; ++p) {
    const Range range = pool(settings, out.size(), static_cast<Priority>(p));
    for (std::size_t i = range.first; i < range.first + range.count; ++i) out[i].takes[p] = true;
  }
  for (Duty& duty : out) {
    duty.clock = duty.takes[0]   ? settings.urgent_clock
                 : duty.takes[1] ? settings.standard_clock
                 : duty.takes[2] ? settings.flexible_clock
                                 : settings.draining_clock;
  }
  if (settings.pooled) choose_sleepers(settings, resting, out);
  return out;
}

}  // namespace ebb
