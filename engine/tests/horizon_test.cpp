#include "ebb/horizon.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <cmath>
#include <cstdint>
#include <vector>

#include "ebb/random.hpp"

using namespace ebb::horizon;

namespace {

Step keeps_state() {
  Step step;
  step.curvature.fill(1.0);
  for (int i = 0; i < kStates; ++i) step.a[i][i] = 1;
  return step;
}

void bound(Step& step, int input, double lowest, double highest) {
  Row low;
  low.input[input] = -1;
  low.limit = -lowest;
  step.add(low);
  Row high;
  high.input[input] = 1;
  high.limit = highest;
  step.add(high);
}

// For a problem like this one, an answer that passes these checks is the best one.
void check_best(const State& start, const std::vector<Step>& steps, const Solution& found) {
  constexpr double kClose = 1e-5;
  CHECK(found.states[0] == start);
  double worst = 0;
  for (std::size_t k = 0; k < steps.size(); ++k) {
    const Step& step = steps[k];
    for (int i = 0; i < kStates; ++i) {
      double next = step.drift[i];
      for (int j = 0; j < kStates; ++j) next += step.a[i][j] * found.states[k][j];
      for (int j = 0; j < kInputs; ++j) next += step.b[i][j] * found.inputs[k][j];
      worst = std::max(worst, std::abs(next - found.states[k + 1][i]));
    }
    Input by_input = step.price;
    State by_state{};
    for (int i = 0; i < kInputs; ++i) by_input[i] += step.curvature[i] * found.inputs[k][i];
    for (int j = 0; j < kStates; ++j) {
      for (int i = 0; i < kInputs; ++i) by_input[i] += step.b[j][i] * found.worth[k + 1][j];
      for (int i = 0; i < kStates; ++i) by_state[i] += step.a[j][i] * found.worth[k + 1][j];
    }
    for (std::size_t r = 0; r < step.rows.size(); ++r) {
      const Row& row = step.rows[r];
      double used = -row.limit;
      for (int i = 0; i < kStates; ++i) used += row.state[i] * found.states[k][i];
      for (int i = 0; i < kInputs; ++i) used += row.input[i] * found.inputs[k][i];
      worst = std::max({worst, used, -found.prices[k][r], std::abs(used * found.prices[k][r])});
      for (int i = 0; i < kInputs; ++i) by_input[i] += row.input[i] * found.prices[k][r];
      for (int i = 0; i < kStates; ++i) by_state[i] += row.state[i] * found.prices[k][r];
    }
    for (const double slope : by_input) worst = std::max(worst, std::abs(slope));
    if (k == 0) continue;  // The first state is given.
    for (int i = 0; i < kStates; ++i) {
      worst = std::max(worst, std::abs(by_state[i] - found.worth[k][i]));
    }
  }
  CHECK(worst < kClose);
}

}  // namespace

TEST_CASE("a small battery goes where it saves the most") {
  // It has two units, and may give one at a time. They are worth 1, 3, 2 and 0.5.
  std::vector<Step> steps;
  for (const double worth : {1.0, 3.0, 2.0, 0.5}) {
    Step step = keeps_state();
    step.curvature[0] = 1e-4;
    step.price[0] = -worth;
    step.b[0][0] = -1;
    bound(step, 0, 0, 1);
    Row enough;
    enough.state[0] = -1;
    enough.input[0] = 1;
    step.add(enough);
    steps.push_back(step);
  }
  const State start{2, 0};
  const Solution found = solve(start, steps);
  REQUIRE(found.solved);
  check_best(start, steps, found);
  CHECK(found.inputs[0][0] == doctest::Approx(0).epsilon(1e-3));
  CHECK(found.inputs[1][0] == doctest::Approx(1).epsilon(1e-3));
  CHECK(found.inputs[2][0] == doctest::Approx(1).epsilon(1e-3));
  CHECK(found.inputs[3][0] == doctest::Approx(0).epsilon(1e-3));
  CHECK(found.cost == doctest::Approx(-5).epsilon(1e-3));
}

TEST_CASE("the solver finds the best answer to 200 random problems") {
  ebb::Random random(7);
  const auto number = [&](double low, double high) {
    return low + (high - low) * random.uniform();
  };
  int most_rounds = 0;
  for (int problem = 0; problem < 200; ++problem) {
    const State start{number(0, 1), number(0, 1)};
    std::vector<Step> steps;
    const int length = 1 + static_cast<int>(number(0, 60));
    // This course respects every row, so that there is an answer.
    State x = start;
    for (int k = 0; k < length; ++k) {
      Step step;
      Input u;
      for (int i = 0; i < kInputs; ++i) {
        u[i] = number(0, 1);
        step.price[i] = number(-1, 1);
        step.curvature[i] = number(0, 1) < 0.5 ? 1e-3 : number(0.1, 1);
        bound(step, i, 0, 1 + number(0, 1));
      }
      State next{};
      for (int i = 0; i < kStates; ++i) {
        step.a[i][i] = number(0.8, 1);
        step.a[i][1 - i] = number(-0.1, 0.1);
        for (int j = 0; j < kInputs; ++j) step.b[i][j] = number(-0.2, 0.2);
        step.drift[i] = number(-0.1, 0.1);
        next[i] = step.drift[i];
        for (int j = 0; j < kStates; ++j) next[i] += step.a[i][j] * x[j];
        for (int j = 0; j < kInputs; ++j) next[i] += step.b[i][j] * u[j];
      }
      for (int r = 0; r < 4; ++r) {
        Row row;
        row.limit = number(0, 0.3);
        for (int i = 0; i < kStates; ++i) row.limit += (row.state[i] = number(-1, 1)) * x[i];
        for (int i = 0; i < kInputs; ++i) row.limit += (row.input[i] = number(-1, 1)) * u[i];
        step.add(row);
      }
      steps.push_back(step);
      x = next;
    }
    const Solution found = solve(start, steps);
    REQUIRE(found.solved);
    check_best(start, steps, found);
    most_rounds = std::max(most_rounds, found.rounds);
  }
  CHECK(most_rounds < 40);
}

TEST_CASE("the solver says so if there is no answer") {
  Step step = keeps_state();
  bound(step, 0, 0, 1);
  Row impossible;
  impossible.input[0] = -1;
  impossible.limit = -2;
  step.add(impossible);
  CHECK_FALSE(solve({}, {step}).solved);
}
