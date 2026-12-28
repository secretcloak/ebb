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
      random_(mix64(config.seed)),
      choice_(mix64(config.seed + 1)) {
  if (config.servers < 1) throw std::invalid_argument("fleet: it needs at least one server");
  const auto hardware = std::make_shared<const Hardware>(config.hardware);
  servers_.assign(static_cast<std::size_t>(config.servers), Server(hardware, config.limits));
  list_working();
}

void Fleet::apply(const Settings& settings) {
  std::vector<bool> resting;
  for (const std::size_t i : working_) {
    resting.push_back(servers_[i].state() == Server::State::kSleeping || servers_[i].leaving());
  }
  const std::vector<Duty> all = duties(settings, resting);
  settings_ = settings;
  std::vector<Request> displaced;
  for (std::size_t i = 0; i < all.size(); ++i) {
    unsigned refused = 0;  // One bit for each priority.
    for (std::size_t p = 0; p < kPriorities; ++p) refused |= all[i].takes[p] ? 0U : 1U << p;
    Server& server = servers_[working_[i]];
    server.withdraw(refused, displaced);
    if (all[i].sleeps) {
      server.sleep_when_empty();
    } else {
      server.wake();
    }
    server.set_clock(all[i].clock);
  }
  for (const Request& request : displaced) place(request);
}

// Gives a request to the less busy of two servers picked at random from its pool. This spreads work
// almost as well as looking at every server, and it is what large load balancers do. Servers that
// are still waking up are passed over.
void Fleet::place(const Request& request) {
  const Range range = pool(settings_, working_.size(), request.priority);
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
  apply(fit(settings_, working()));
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

Observation Fleet::observe(double seconds, double watts) const {
  return {now(), seconds, watts, working(), asleep(), held(), settings_, totals_, sent_};
}

void Fleet::tick() {
  ++ticks_;
  arrivals_.clear();
  playback_.take_until(now(), arrivals_);
  std::erase_if(arrivals_, [&](const Request& request) {
    const auto p = static_cast<std::size_t>(request.priority);
    ++offered_[p].requests;
    offered_[p].prompt_tokens += request.context_tokens;
    if (away_[p] <= 0 || choice_.uniform() >= away_[p]) return false;
    ++sent_[p].requests;
    sent_[p].prompt_tokens += request.context_tokens;
    leaving_.push_back(request);
    return true;
  });
  while (!coming_.empty() && coming_.front().arrival + way_ <= now()) {
    arrivals_.push_back(coming_.front());
    coming_.pop_front();
  }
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

void Fleet::receive(std::span<const Request> requests, double delay) {
  way_ = delay;
  coming_.insert(coming_.end(), requests.begin(), requests.end());
  std::stable_sort(coming_.begin(), coming_.end(),
                   [](const Request& a, const Request& b) { return a.arrival < b.arrival; });
}

double Fleet::advance(double seconds) {
  const auto ticks = static_cast<std::int64_t>(std::llround(seconds / kTick));
  if (ticks < 1) throw std::invalid_argument("fleet: the shortest step is 0.1 seconds");
  joules_ = 0;
  for (std::int64_t i = 0; i < ticks; ++i) tick();
  return joules_ / (static_cast<double>(ticks) * kTick);
}

}  // namespace ebb
