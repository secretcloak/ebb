// One simulated AI server, round by round.
#pragma once

#include <array>
#include <cstdint>
#include <deque>
#include <memory>
#include <vector>

#include "ebb/hardware.hpp"
#include "ebb/request.hpp"

namespace ebb {

struct ServingLimits {
  int max_running = 512;                 // Requests answered at the same time.
  int prompt_tokens_per_round = 2048;    // Longer prompts are read over several rounds.
  std::int64_t memory_tokens = 400'000;  // Prompt and answer tokens that fit in GPU memory.
};

struct Completion {
  Request request;
  double first_token = 0;  // When the first token was ready, in seconds.
  double finish = 0;
};

// A request that is being answered.
struct Progress {
  Request request;
  int tokens = 0;  // How much of the answer is written.
};

class Server {
 public:
  enum class State : std::uint8_t { kAwake, kSleeping, kWaking, kBroken };

  Server(std::shared_ptr<const Hardware> hardware, const ServingLimits& limits);

  // Queues a request. Its arrival may be later than now(), but not earlier than the last one given
  // with the same priority.
  void submit(const Request& request);

  // Takes back the requests that were not started yet, for the priorities whose bit is set.
  void withdraw(unsigned priorities, std::vector<Request>& out);

  // Runs until `until`, adding finished requests to `done`. Returns the energy used, in joules.
  double advance(double until, std::vector<Completion>& done);

  // Clock as a share of full speed. Takes effect at the next round.
  void set_clock(double share);

  // Sleeps once the current work is finished. No new requests may be submitted until wake().
  void sleep_when_empty();
  void wake();

  // Stops at once and draws no power. All its requests, started or not, are added to `out`; what
  // was done for them is lost.
  void crash(std::vector<Request>& out);

  // Restarts a broken server, which takes as long as waking up.
  void repair();

  // Adds every request that has the first token of its answer, but not the last.
  void progress(std::vector<Progress>& out) const;

  double now() const { return now_; }
  double clock() const { return clock_; }
  State state() const { return state_; }
  bool leaving() const { return leaving_; }
  bool empty() const { return waiting_count_ == 0 && reading_.empty() && running_.empty(); }
  int running() const { return static_cast<int>(running_.size()); }
  int waiting() const { return waiting_count_ + static_cast<int>(reading_.size()); }
  std::int64_t waiting_prompt_tokens() const { return waiting_prompt_tokens_; }

 private:
  struct Running {
    std::uint64_t last_round;  // The round that gives this request its final token.
    double first_token;
    Request request;
  };
  struct Reading {
    Request request;
    int tokens_left;
  };

  const Request* next_waiting() const;
  double next_arrival() const;
  void start_round();
  void finish_round(std::vector<Completion>& done);

  std::shared_ptr<const Hardware> hardware_;
  ServingLimits limits_;
  State state_ = State::kAwake;
  bool leaving_ = false;
  double clock_ = 1.0;
  double now_ = 0;
  double awake_at_ = 0;

  bool in_round_ = false;
  double round_end_ = 0;
  double round_watts_ = 0;
  std::uint64_t round_ = 0;

  std::array<std::deque<Request>, kPriorities> waiting_;
  int waiting_count_ = 0;
  std::int64_t waiting_prompt_tokens_ = 0;
  std::int64_t memory_used_ = 0;
  std::deque<Reading> reading_;
  std::vector<Running> running_;  // A heap: the request that finishes first is at the front.
};

}  // namespace ebb
