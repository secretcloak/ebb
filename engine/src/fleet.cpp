#include "ebb/fleet.hpp"

#include <cmath>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

// Unread prompt tokens hold up a server about as much as one more running request per this many.
constexpr std::int64_t kPromptTokensPerRequest = 250;

std::int64_t pressure(const Server& server) {
  return server.running() + server.waiting() +
         server.waiting_prompt_tokens() / kPromptTokensPerRequest;
}

}  // namespace

Fleet::Fleet(const FleetConfig& config, std::shared_ptr<const Replay> replay, std::int64_t start)
    : playback_(std::move(replay), start, config.traffic_scale, config.seed),
      random_(mix64(config.seed)) {
  if (config.servers < 1) throw std::invalid_argument("fleet: it needs at least one server");
  const auto hardware = std::make_shared<const Hardware>(config.hardware);
  servers_.assign(static_cast<std::size_t>(config.servers), Server(hardware, config.limits));
}

// The less busy of two servers picked at random. This spreads work almost as well as looking at
// every server, and it is what large load balancers do.
std::size_t Fleet::choose_server() {
  const auto count = static_cast<std::uint32_t>(servers_.size());
  const std::size_t a = random_.below(count);
  const std::size_t b = random_.below(count);
  return pressure(servers_[b]) < pressure(servers_[a]) ? b : a;
}

void Fleet::tick() {
  ++ticks_;
  arrivals_.clear();
  playback_.take_until(now(), arrivals_);
  for (const Request& request : arrivals_) {
    servers_[choose_server()].submit(request);
    ++quality_[static_cast<std::size_t>(request.priority)].arrived;
  }
  unfinished_ += static_cast<std::int64_t>(arrivals_.size());

  done_.clear();
  for (Server& server : servers_) joules_ += server.advance(now(), done_);
  for (const Completion& c : done_) {
    ServiceQuality& quality = quality_[static_cast<std::size_t>(c.request.priority)];
    quality.answered_tokens += c.request.generated_tokens;
    quality.first_token.add(c.first_token - c.request.arrival);
    quality.total.add(c.finish - c.request.arrival);
  }
  unfinished_ -= static_cast<std::int64_t>(done_.size());
}

double Fleet::advance(double seconds) {
  const auto ticks = static_cast<std::int64_t>(std::llround(seconds / kTick));
  if (ticks < 1) throw std::invalid_argument("fleet: the shortest step is 0.1 seconds");
  joules_ = 0;
  for (std::int64_t i = 0; i < ticks; ++i) tick();
  return joules_ / (static_cast<double>(ticks) * kTick);
}

}  // namespace ebb
