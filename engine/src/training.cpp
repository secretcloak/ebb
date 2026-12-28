#include "ebb/training.hpp"

#include <algorithm>
#include <array>
#include <cstddef>
#include <limits>
#include <stdexcept>

namespace ebb {
namespace {

// Tokens per second and GPU of Llama 3 8B on H100 GPUs limited to 200, 300, ... 700 watts.
constexpr double kFirstCap = 200;
constexpr double kCapStep = 100;
constexpr std::array<double, 6> kTokens = {9699.3, 17982.3, 24853.4, 27705.3, 29250.0, 30271.0};

// Shorter than any change that matters, and longer than what rounding leaves over.
constexpr double kInstant = 1e-6;

}  // namespace

double TrainingHardware::watts(double cap) const {
  return training_watts - gpus * (full_cap - std::clamp(cap, lowest_cap, full_cap));
}

double TrainingHardware::speed(double cap) const {
  const double place = (std::clamp(cap, lowest_cap, full_cap) - kFirstCap) / kCapStep;
  const auto below = std::min(static_cast<std::size_t>(place), kTokens.size() - 2);
  const double part = place - static_cast<double>(below);
  return (kTokens[below] + part * (kTokens[below + 1] - kTokens[below])) / kTokens.back();
}

TrainingJob::TrainingJob(const TrainingJobConfig& config, double since_save)
    : config_(config), left_(config.step_seconds), since_save_(since_save) {
  if (config.servers < 1) throw std::invalid_argument("training: a job needs a server");
  if (!(config.step_seconds > 0) || !(config.save_seconds > 0) || !(config.load_seconds > 0) ||
      !(config.save_every > 0)) {
    throw std::invalid_argument("training: every time must be longer than zero");
  }
}

double TrainingJob::watts() const {
  const TrainingHardware& server = config_.hardware;
  return config_.servers *
         (state_ == State::kTraining ? server.watts(order_.cap) : server.holding_watts);
}

double TrainingJob::until_change() const {
  switch (state_) {
    case State::kTraining:
      return left_ / config_.hardware.speed(order_.cap);
    case State::kSaving:
    case State::kLoading:
      return left_;
    case State::kPaused:
      break;
  }
  return std::numeric_limits<double>::infinity();
}

// Nothing would be lost now. Wait, or go on with the next step.
void TrainingJob::after_saved_point() {
  state_ = order_.pause ? State::kPaused : State::kTraining;
  left_ = config_.step_seconds;
}

void TrainingJob::finish_state() {
  switch (state_) {
    case State::kTraining:
      ++steps_;
      if (order_.pause || since_save_ >= config_.save_every - kInstant) {
        state_ = State::kSaving;
        left_ = config_.save_seconds;
      } else {
        left_ = config_.step_seconds;
      }
      break;
    case State::kSaving:
      saved_steps_ = steps_;
      since_save_ = 0;
      after_saved_point();
      break;
    case State::kLoading:
      after_saved_point();
      break;
    case State::kPaused:
      break;
  }
}

double TrainingJob::advance(double seconds) {
  double joules = 0;
  while (seconds > kInstant) {
    const double spent = std::min(seconds, until_change());
    joules += watts() * spent;
    seconds -= spent;
    if (state_ == State::kPaused) continue;
    if (state_ == State::kTraining) {
      since_save_ += spent;
      left_ -= spent * config_.hardware.speed(order_.cap);
    } else {
      left_ -= spent;
    }
    if (left_ <= kInstant) finish_state();
  }
  return joules;
}

void TrainingJob::obey(const TrainingOrder& order) {
  order_ = order;
  if (state_ == State::kPaused && !order.pause) after_saved_point();
}

void TrainingJob::crash() {
  repeated_steps_ += steps_ - saved_steps_;
  steps_ = saved_steps_;
  since_save_ = 0;
  state_ = State::kLoading;
  left_ = config_.load_seconds;
}

}  // namespace ebb
