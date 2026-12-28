#include "ebb/server.hpp"

#include <algorithm>
#include <limits>
#include <stdexcept>
#include <utility>

namespace ebb {
namespace {

constexpr double kNever = std::numeric_limits<double>::infinity();

}  // namespace

Server::Server(std::shared_ptr<const Hardware> hardware, const ServingLimits& limits)
    : hardware_(std::move(hardware)), limits_(limits) {}

void Server::submit(const Request& request) {
  if (state_ == State::kSleeping || state_ == State::kBroken || leaving_) {
    throw std::logic_error("server: it is broken, asleep or going to sleep");
  }
  if (request.context_tokens + request.generated_tokens > limits_.memory_tokens) {
    throw std::invalid_argument("server: the request can never fit in memory");
  }
  waiting_[static_cast<std::size_t>(request.priority)].push_back(request);
  ++waiting_count_;
  waiting_prompt_tokens_ += request.context_tokens;
}

void Server::withdraw(unsigned priorities, std::vector<Request>& out) {
  for (std::size_t p = 0; p < waiting_.size(); ++p) {
    if ((priorities >> p & 1U) == 0) continue;
    for (const Request& request : waiting_[p]) {
      waiting_prompt_tokens_ -= request.context_tokens;
      out.push_back(request);
    }
    waiting_count_ -= static_cast<int>(waiting_[p].size());
    waiting_[p].clear();
  }
}

void Server::set_clock(double share) { clock_ = std::clamp(share, hardware_->lowest_clock, 1.0); }

void Server::sleep_when_empty() {
  if (state_ != State::kSleeping && state_ != State::kBroken) leaving_ = true;
}

void Server::wake() {
  leaving_ = false;
  if (state_ == State::kSleeping) {
    state_ = State::kWaking;
    awake_at_ = now_ + hardware_->wake_seconds;
  }
}

void Server::crash(std::vector<Request>& out) {
  withdraw(~0U, out);
  for (const Reading& prompt : reading_) out.push_back(prompt.request);
  for (const Running& answer : running_) out.push_back(answer.request);
  reading_.clear();
  running_.clear();
  waiting_prompt_tokens_ = 0;
  memory_used_ = 0;
  in_round_ = false;
  leaving_ = false;
  state_ = State::kBroken;
}

void Server::repair() {
  if (state_ != State::kBroken) return;
  state_ = State::kWaking;
  awake_at_ = now_ + hardware_->wake_seconds;
}

// The most urgent request that has arrived, or null.
const Request* Server::next_waiting() const {
  for (const auto& queue : waiting_) {
    if (!queue.empty() && queue.front().arrival <= now_) return &queue.front();
  }
  return nullptr;
}

double Server::next_arrival() const {
  double earliest = kNever;
  for (const auto& queue : waiting_) {
    if (!queue.empty()) earliest = std::min(earliest, queue.front().arrival);
  }
  return earliest;
}

void Server::start_round() {
  int budget = limits_.prompt_tokens_per_round;
  const auto read = [&](Reading& prompt) {
    const int tokens = std::min(budget, prompt.tokens_left);
    prompt.tokens_left -= tokens;
    budget -= tokens;
    waiting_prompt_tokens_ -= tokens;
  };
  for (Reading& prompt : reading_) read(prompt);
  while (budget > 0) {
    const Request* next = next_waiting();
    if (next == nullptr) break;
    if (running_.size() + reading_.size() >= static_cast<std::size_t>(limits_.max_running)) break;
    const std::int64_t memory = next->context_tokens + next->generated_tokens;
    if (memory_used_ + memory > limits_.memory_tokens) break;
    memory_used_ += memory;
    reading_.push_back({*next, next->context_tokens});
    waiting_[static_cast<std::size_t>(next->priority)].pop_front();
    --waiting_count_;
    read(reading_.back());
  }

  const int prompt_tokens = limits_.prompt_tokens_per_round - budget;
  const auto running = static_cast<double>(running_.size());
  const double answering = hardware_->answering_seconds(running, clock_);
  const double reading = hardware_->prompt_seconds(prompt_tokens, clock_);
  const double energy = answering * hardware_->answering_watts(running, clock_) +
                        reading * hardware_->prompt_reading_watts(clock_);
  round_end_ = now_ + answering + reading;
  round_watts_ = energy / (answering + reading);
  ++round_;
  in_round_ = true;
}

void Server::finish_round(std::vector<Completion>& done) {
  in_round_ = false;
  const auto finishes_later = [](const Running& a, const Running& b) {
    return a.last_round > b.last_round;
  };
  const auto complete = [&](const Request& request, double first_token) {
    memory_used_ -= request.context_tokens + request.generated_tokens;
    done.push_back({request, first_token, now_});
  };

  while (!running_.empty() && running_.front().last_round <= round_) {
    std::pop_heap(running_.begin(), running_.end(), finishes_later);
    complete(running_.back().request, running_.back().first_token);
    running_.pop_back();
  }
  // The round that reads the end of a prompt also gives the first token of its answer.
  while (!reading_.empty() && reading_.front().tokens_left == 0) {
    const Request request = reading_.front().request;
    reading_.pop_front();
    if (request.generated_tokens <= 1) {
      complete(request, now_);
    } else {
      running_.push_back({round_ + request.generated_tokens - 1, now_, request});
      std::push_heap(running_.begin(), running_.end(), finishes_later);
    }
  }
}

void Server::progress(std::vector<Progress>& out) const {
  const std::uint64_t finished_rounds = in_round_ ? round_ - 1 : round_;
  for (const Running& r : running_) {
    const auto left = static_cast<int>(r.last_round - finished_rounds);
    out.push_back({r.request, r.request.generated_tokens - left});
  }
}

double Server::advance(double until, std::vector<Completion>& done) {
  double joules = 0;
  const auto pass_time = [&](double to, double watts) {
    joules += watts * (to - now_);
    now_ = to;
  };

  while (now_ < until) {
    if (in_round_) {
      if (round_end_ > until) {
        pass_time(until, round_watts_);
        break;
      }
      pass_time(round_end_, round_watts_);
      finish_round(done);
      continue;
    }
    if (state_ == State::kBroken) {
      now_ = until;
      break;
    }
    if (state_ == State::kSleeping) {
      pass_time(until, hardware_->sleeping_watts);
      break;
    }
    if (state_ == State::kWaking) {
      pass_time(std::min(until, awake_at_), hardware_->idle_watts);
      if (now_ >= awake_at_) state_ = State::kAwake;
      continue;
    }
    if (leaving_ && empty()) {
      leaving_ = false;
      state_ = State::kSleeping;
      continue;
    }
    if (!running_.empty() || !reading_.empty() || next_waiting() != nullptr) {
      start_round();
    } else {
      pass_time(std::min(until, next_arrival()), hardware_->idle_watts);
    }
  }
  return joules;
}

}  // namespace ebb
