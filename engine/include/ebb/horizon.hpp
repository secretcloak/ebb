// Solves for the best course of a small system over the coming hour.
//
// Every step has a state x, such as the energy left in a battery, and inputs u, such as the power
// that the battery gives. The solver minimises
//
//   sum over all steps of   price * u + curvature * u^2 / 2
//
// where   x[k+1] = a * x[k] + b * u[k] + drift     and, in every step,   row * (x, u) <= limit.
//
// This is an interior-point method with Mehrotra's correction. Its Newton steps go backwards
// through time once and forwards once (a Riccati recursion), so an hour in 60 steps takes about a
// millisecond, and the engine needs no library for it.
#pragma once

#include <array>
#include <vector>

namespace ebb::horizon {

inline constexpr int kStates = 2;
inline constexpr int kInputs = 10;

using State = std::array<double, kStates>;
using Input = std::array<double, kInputs>;

// state * x + input * u <= limit
struct Row {
  State state{};
  Input input{};
  double limit = 0;
};

struct Step {
  Input price{};
  Input curvature{};  // More than zero, so that there is only one best answer.
  std::array<State, kStates> a{};
  std::array<Input, kStates> b{};
  State drift{};
  std::vector<Row> rows;

  void add(const Row& row) { rows.push_back(row); }
};

struct Solution {
  bool solved = false;
  int rounds = 0;
  double cost = 0;
  std::vector<State> states;  // One more than there are steps.
  std::vector<Input> inputs;
  std::vector<std::vector<double>> prices;  // What relaxing each row by one would save.
  std::vector<State> worth;                 // What more of each state at that time would save.
};

// Works best if all numbers are around one.
Solution solve(const State& start, const std::vector<Step>& steps);

}  // namespace ebb::horizon
