#include "ebb/fleet.hpp"

#include <algorithm>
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
  list_working();
}

Fleet::Range Fleet::pool(Priority priority) const {
  if (!settings_.pooled) return {0, working_.size()};
  const auto urgent = static_cast<std::size_t>(settings_.urgent_servers);
  const auto standard = static_cast<std::size_t>(settings_.standard_servers);
  const auto flexible = static_cast<std::size_t>(settings_.flexible_servers);
  if (priority == Priority::kUrgent) return {0, urgent};
  if (priority == Priority::kFlexible && flexible > 0) {
    return {working_.size() - standard - flexible, flexible};
  }
  return {working_.size() - standard, standard};
}

// Which unused servers may sleep: first those that already do, then those furthest from the pools,
// because the nearest are needed first when a pool grows.
std::vector<bool> Fleet::choose_sleepers() const {
  std::vector<bool> chosen(working_.size(), false);
  if (!settings_.pooled) return chosen;
  const auto first = static_cast<std::size_t>(settings_.urgent_servers);
  const std::size_t last = pool(Priority::kFlexible).first;
  int left = settings_.sleeping_servers;
  for (std::size_t i = first; i < last && left > 0; ++i) {
    if (servers_[working_[i]].state() == Server::State::kSleeping ||
        servers_[working_[i]].leaving()) {
      chosen[i] = true;
      --left;
    }
  }
  const std::size_t middle = (first + last) / 2;
  for (std::size_t step = 0; step < last - first && left > 0; ++step) {
    const std::size_t offset = (step + 1) / 2;
    const std::size_t i = step % 2 == 0 ? middle + offset : middle - offset;
    if (i >= first && i < last && !chosen[i]) {
      chosen[i] = true;
      --left;
    }
  }
  return chosen;
}

void Fleet::apply(const Settings& settings) {
  if (settings.pooled &&
      (settings.urgent_servers < 1 || settings.standard_servers < 1 ||
       settings.flexible_servers < 0 ||
       settings.urgent_servers + settings.standard_servers + settings.flexible_servers >
           static_cast<int>(working_.size()))) {
    throw std::invalid_argument(
        "fleet: the pools must fit, with a server each for urgent and "
        "standard requests");
  }
  settings_ = settings;
  const std::vector<bool> may_sleep = choose_sleepers();
  std::vector<Request> displaced;
  for (std::size_t i = 0; i < working_.size(); ++i) {
    unsigned takes = 0;  // One bit for each priority.
    for (unsigned p = 0; p < kPriorities; ++p) {
      const Range range = pool(static_cast<Priority>(p));
      if (i >= range.first && i < range.first + range.count) takes |= 1U << p;
    }
    Server& server = servers_[working_[i]];
    server.withdraw(~takes, displaced);
    if (may_sleep[i]) {
      server.sleep_when_empty();
    } else {
      server.wake();
    }
    server.set_clock((takes & 1U) != 0   ? 1.0
                     : (takes & 2U) != 0 ? settings.standard_clock
                     : (takes & 4U) != 0 ? settings.flexible_clock
                                         : settings.draining_clock);
  }
  for (const Request& request : displaced) place(request);
}

// Gives a request to the less busy of two servers picked at random from its pool. This spreads work
// almost as well as looking at every server, and it is what large load balancers do. Servers that
// are still waking up are passed over.
void Fleet::place(const Request& request) {
  const Range range = pool(request.priority);
  const auto pick = [&] {
    std::size_t i = range.first + random_.below(static_cast<std::uint32_t>(range.count));
    for (int tries = 0; tries < 50 && servers_[working_[i]].state() != Server::State::kAwake;
         ++tries) {
      i = range.first + random_.below(static_cast<std::uint32_t>(range.count));
    }
    return i;
  };
  const std::size_t a = pick();
  const std::size_t b = pick();
  servers_[working_[pressure(servers_[working_[b]]) < pressure(servers_[working_[a]]) ? b : a]]
      .submit(request);
}

void Fleet::list_working() {
  working_.clear();
  for (std::size_t i = 0; i < servers_.size(); ++i) {
    if (servers_[i].state() != Server::State::kBroken) working_.push_back(i);
  }
}

void Fleet::break_servers(int first, int count) {
  const int last = first + count;
  if (first < 0 || count < 0 || last > static_cast<int>(servers_.size())) {
    throw std::invalid_argument("fleet: there are no servers with these numbers");
  }
  int left = 0;
  for (const std::size_t i : working_) {
    const int number = static_cast<int>(i);
    left += number < first || number >= last;
  }
  if (left < 2) throw std::invalid_argument("fleet: at least two servers must be left");

  std::vector<Request> lost;
  for (int i = first; i < last; ++i) servers_[static_cast<std::size_t>(i)].crash(lost);
  list_working();
  Settings settings = settings_;
  if (settings.pooled) {
    int excess =
        settings.urgent_servers + settings.standard_servers + settings.flexible_servers - working();
    const auto shrink = [&](int& pool, int least) {
      const int fewer = std::clamp(excess, 0, std::max(0, pool - least));
      pool -= fewer;
      excess -= fewer;
    };
    shrink(settings.flexible_servers, 0);
    shrink(settings.standard_servers, 1);
    shrink(settings.urgent_servers, 1);
  }
  apply(settings);
  for (const Request& request : lost) place(request);
}

void Fleet::repair() {
  for (Server& server : servers_) server.repair();
  list_working();
  apply(settings_);
}

int Fleet::asleep() const {
  int count = 0;
  for (const Server& server : servers_) count += server.state() == Server::State::kSleeping;
  return count;
}

void Fleet::tick() {
  ++ticks_;
  arrivals_.clear();
  playback_.take_until(now(), arrivals_);
  const bool holding = settings_.flexible_per_second >= 0.0;
  for (const Request& request : arrivals_) {
    const auto p = static_cast<std::size_t>(request.priority);
    ++quality_[p].arrived;
    ++totals_[p].requests;
    totals_[p].prompt_tokens += request.context_tokens;
    if (holding && request.priority == Priority::kFlexible) {
      held_.push_back(request);
    } else {
      place(request);
    }
  }
  unfinished_ += static_cast<std::int64_t>(arrivals_.size());

  release_credit_ = holding ? release_credit_ + settings_.flexible_per_second * kTick
                            : static_cast<double>(held_.size());
  while (release_credit_ >= 1.0 && !held_.empty()) {
    place(held_.front());
    held_.pop_front();
    release_credit_ -= 1.0;
  }
  if (held_.empty()) release_credit_ = 0.0;

  done_.clear();
  for (Server& server : servers_) joules_ += server.advance(now(), done_);
  for (const Completion& c : done_) {
    const auto p = static_cast<std::size_t>(c.request.priority);
    ++totals_[p].finished;
    totals_[p].finished_answer_tokens += c.request.generated_tokens;
    quality_[p].answered_tokens += c.request.generated_tokens;
    quality_[p].first_token.add(c.first_token - c.request.arrival);
    quality_[p].total.add(c.finish - c.request.arrival);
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
