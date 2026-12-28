// A training job: hundreds of GPUs that work in step on one model, for weeks.
//
// Such a job is all or nothing. Its servers wait for each other after every step, so it cannot
// give up some of them, but all of them can slow down together, or stop together after a step.
// docs/assumptions.md says where every number comes from.
#pragma once

#include <cstdint>

namespace ebb {

// One server with eight NVIDIA H100 SXM GPUs.
struct TrainingHardware {
  int gpus = 8;
  double full_cap = 700;           // Watts that a GPU may draw at most.
  double lowest_cap = 200;         // The lowest limit that the card accepts.
  double training_watts = 7920;    // Whole server, without a limit.
  double holding_watts = 2276;     // The job is loaded but does nothing.

  // Watts of a training server, and speed as a share of full speed, if no GPU may draw more than
  // `cap` watts.
  double watts(double cap) const;
  double speed(double cap) const;
};

struct TrainingJobConfig {
  TrainingHardware hardware;
  int servers = 64;             // 512 GPUs.
  double step_seconds = 5;      // One step at full speed. It cannot be interrupted.
  double save_seconds = 18;     // Writing a checkpoint. The job waits meanwhile.
  double save_every = 8000;     // Seconds between two checkpoints.
  double load_seconds = 1980;   // Starting again from a checkpoint.
  bool can_slow = true;         // False if nothing can limit the power of its GPUs.
};

// What a job is told to do.
struct TrainingOrder {
  double cap = 700;    // The most that a GPU may draw, in watts.
  bool pause = false;  // Finish the step, save, and wait with the model loaded.

  bool operator==(const TrainingOrder&) const = default;
};

class TrainingJob {
 public:
  enum class State : std::uint8_t { kTraining, kSaving, kPaused, kLoading };

  // The job is in the middle of its work, `since_save` seconds after its last checkpoint.
  explicit TrainingJob(const TrainingJobConfig& config, double since_save = 0);

  // Runs for `seconds` and returns the energy used, in joules.
  double advance(double seconds);

  void obey(const TrainingOrder& order);
  const TrainingOrder& order() const { return order_; }

  // A server fails. All servers go back to the last checkpoint, so the steps since then are lost.
  void crash();

  State state() const { return state_; }
  const TrainingJobConfig& config() const { return config_; }

  // Power of the whole job at this moment.
  double watts() const;

  // Steps that count, those that a checkpoint holds, and those that had to be done twice.
  std::int64_t steps() const { return steps_; }
  std::int64_t saved_steps() const { return saved_steps_; }
  std::int64_t repeated_steps() const { return repeated_steps_; }

 private:
  double until_change() const;
  void finish_state();
  void after_saved_point();

  TrainingJobConfig config_;
  TrainingOrder order_;
  State state_ = State::kTraining;
  double left_;          // Seconds until the state or step is over, at full speed.
  double since_save_;    // Seconds of training since the last checkpoint.
  std::int64_t steps_ = 0;
  std::int64_t saved_steps_ = 0;
  std::int64_t repeated_steps_ = 0;
};

}  // namespace ebb
