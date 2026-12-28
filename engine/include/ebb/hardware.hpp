// How fast one AI server works, and how much power it draws while doing so.
//
// The unit is one server with four NVIDIA H100 SXM GPUs that share one copy of a 70-billion
// parameter model. docs/assumptions.md says where every number comes from.
#pragma once

namespace ebb {

struct Hardware {
  int gpus = 4;

  // The server works in rounds. A round gives one new token to every running request, and may also
  // read some of the prompts of waiting requests.
  double round_seconds = 0.01677;          // Fixed cost of a round.
  double seconds_per_running = 0.0000458;  // Added for each running request.
  double seconds_per_prompt_token = 0.00005;

  // Power of the whole server at full clock speed, in watts, including its two processors.
  double sleeping_watts = 420;         // GPUs on, model moved out of GPU memory.
  double idle_watts = 640;             // Model loaded, nothing to do.
  double answering_low_watts = 2044;   // Writing answers, few requests at once.
  double answering_high_watts = 2830;  // Writing answers, many requests at once.
  double answering_midpoint = 130;     // Running requests at which power is halfway between.
  double answering_steepness = 2.53;
  double prompt_watts = 3000;  // Reading prompts.

  // Slowing the GPU clock saves only the part of the power that depends on it.
  double fixed_watts = 1290;
  double linear_share = 0.5;  // The rest grows with the cube of the clock.
  double lowest_clock = 0.4;  // As a share of full speed.

  // Writing answers waits mostly for memory, so it slows down only below this clock share. The
  // threshold rises with the number of running requests, until every clock step counts.
  double free_clock = 0.57;
  double compute_bound_running = 128;

  double wake_seconds = 6;  // Moving the model back into GPU memory.

  // Watts while writing answers for `running` requests at clock share `clock`.
  double answering_watts(double running, double clock) const;
  double prompt_reading_watts(double clock) const;

  // Seconds of a round spent on answers and on prompts.
  double answering_seconds(double running, double clock) const;
  double prompt_seconds(double prompt_tokens, double clock) const;

 private:
  double at_clock(double full_watts, double clock) const;
};

}  // namespace ebb
