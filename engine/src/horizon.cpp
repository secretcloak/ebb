#include "ebb/horizon.hpp"

#include <algorithm>
#include <cmath>
#include <cstddef>

namespace ebb::horizon {
namespace {

constexpr int kMostRounds = 60;
constexpr double kSmallEnough = 1e-7;

using Matrix = std::array<Input, kInputs>;

double dot(const State& a, const State& b) {
  double sum = 0;
  for (int i = 0; i < kStates; ++i) sum += a[i] * b[i];
  return sum;
}

double dot(const Input& a, const Input& b) {
  double sum = 0;
  for (int i = 0; i < kInputs; ++i) sum += a[i] * b[i];
  return sum;
}

// Most rows are about one or two inputs, so the others are left out.
struct Terms {
  std::array<int, kInputs> input{};
  int count = 0;
  bool state = false;

  explicit Terms(const Row& row) : state(row.state != State{}) {
    for (int i = 0; i < kInputs; ++i) {
      if (row.input[i] != 0) input[count++] = i;
    }
  }
};

double value(const Row& row, const Terms& terms, const State& x, const Input& u) {
  double sum = terms.state ? dot(row.state, x) : 0;
  for (int t = 0; t < terms.count; ++t) sum += row.input[terms.input[t]] * u[terms.input[t]];
  return sum;
}

// Replaces the lower half of a symmetric matrix, which must be positive definite, by its Cholesky
// factor.
void factor(Matrix& m) {
  for (int j = 0; j < kInputs; ++j) {
    double pivot = m[j][j];
    for (int k = 0; k < j; ++k) pivot -= m[j][k] * m[j][k];
    m[j][j] = std::sqrt(std::max(pivot, 1e-14));
    for (int i = j + 1; i < kInputs; ++i) {
      double sum = m[i][j];
      for (int k = 0; k < j; ++k) sum -= m[i][k] * m[j][k];
      m[i][j] = sum / m[j][j];
    }
  }
}

void solve_factored(const Matrix& m, Input& v) {
  for (int i = 0; i < kInputs; ++i) {
    for (int k = 0; k < i; ++k) v[i] -= m[i][k] * v[k];
    v[i] /= m[i][i];
  }
  for (int i = kInputs - 1; i >= 0; --i) {
    for (int k = i + 1; k < kInputs; ++k) v[i] -= m[k][i] * v[k];
    v[i] /= m[i][i];
  }
}

// The cost of being in state x is x * curve * x / 2 + slope * x.
struct Ahead {
  std::array<State, kStates> curve{};
  State slope{};
};

// What the way back found out about a step, for the way forward.
struct Stage {
  Matrix factored{};
  std::array<Input, kStates> feedback{};  // Change of the inputs for each state.
  Input fixed{};                          // And without any change of the state.
};

class Solver {
 public:
  Solver(const State& start, const std::vector<Step>& steps) : steps_(steps), n_(steps.size()) {
    found_.states.assign(n_ + 1, start);
    found_.inputs.assign(n_, Input{});
    found_.worth.assign(n_ + 1, State{});
    stages_.resize(n_);
    ahead_.resize(n_ + 1);
    gaps_.resize(n_);
    dx_.assign(n_ + 1, State{});
    du_.assign(n_, Input{});
    for (std::size_t k = 0; k < n_; ++k) {
      const std::size_t rows = steps[k].rows.size();
      slack_.emplace_back(rows);
      found_.prices.emplace_back(rows, 1.0);
      dslack_.emplace_back(rows);
      dprice_.emplace_back(rows);
      target_.emplace_back(rows);
      count_ += rows;
      terms_.emplace_back(steps[k].rows.begin(), steps[k].rows.end());
      for (std::size_t r = 0; r < rows; ++r) {
        const Row& row = steps[k].rows[r];
        slack_[k][r] =
            std::max(0.1, row.limit - value(row, terms_[k][r], found_.states[k], found_.inputs[k]));
      }
    }
  }

  Solution run() {
    for (found_.rounds = 0; found_.rounds < kMostRounds; ++found_.rounds) {
      const double off = measure();
      const double mean = complementarity();
      if (off < kSmallEnough && mean < kSmallEnough) {
        found_.solved = true;
        break;
      }
      // First see how far a step straight to the edge gets, and then aim for a point inside.
      for (std::size_t k = 0; k < n_; ++k) {
        for (std::size_t r = 0; r < target_[k].size(); ++r) {
          target_[k][r] = slack_[k][r] * found_.prices[k][r];
        }
      }
      step(true);
      const double free = room();
      const double after = complementarity(free);
      const double ratio = after / mean;
      const double aim = ratio * ratio * ratio * mean;
      for (std::size_t k = 0; k < n_; ++k) {
        for (std::size_t r = 0; r < target_[k].size(); ++r) {
          target_[k][r] += dslack_[k][r] * dprice_[k][r] - aim;
        }
      }
      step(false);
      move(std::min(1.0, 0.995 * room()));
    }
    for (std::size_t k = 0; k < n_; ++k) {
      for (int i = 0; i < kInputs; ++i) {
        const double u = found_.inputs[k][i];
        found_.cost += steps_[k].price[i] * u + 0.5 * steps_[k].curvature[i] * u * u;
      }
    }
    return std::move(found_);
  }

 private:
  // How far the present answer is from respecting all equations. The equations of the prices count
  // in units of the highest price, because no number can be more exact than its rounding.
  double measure() {
    double off = 0;
    double unbalanced = 0;
    double highest = 1;
    for (const State& worth : found_.worth) {
      for (const double number : worth) highest = std::max(highest, std::abs(number));
    }
    for (std::size_t k = 0; k < n_; ++k) {
      const Step& step = steps_[k];
      for (int i = 0; i < kStates; ++i) {
        gaps_[k][i] = dot(step.a[i], found_.states[k]) + dot(step.b[i], found_.inputs[k]) +
                      step.drift[i] - found_.states[k + 1][i];
        off = std::max(off, std::abs(gaps_[k][i]));
      }
      for (std::size_t r = 0; r < step.rows.size(); ++r) {
        off = std::max(off, std::abs(miss(k, r)));
      }
      Input slope;
      for (int i = 0; i < kInputs; ++i) {
        slope[i] = step.price[i] + step.curvature[i] * found_.inputs[k][i];
        for (int j = 0; j < kStates; ++j) slope[i] += step.b[j][i] * found_.worth[k + 1][j];
      }
      for (std::size_t r = 0; r < step.rows.size(); ++r) {
        const Terms& terms = terms_[k][r];
        for (int t = 0; t < terms.count; ++t) {
          slope[terms.input[t]] += step.rows[r].input[terms.input[t]] * found_.prices[k][r];
        }
      }
      for (const double number : slope) unbalanced = std::max(unbalanced, std::abs(number));
    }
    return std::max(off, unbalanced / highest);
  }

  double miss(std::size_t k, std::size_t r) const {
    const Row& row = steps_[k].rows[r];
    return value(row, terms_[k][r], found_.states[k], found_.inputs[k]) + slack_[k][r] - row.limit;
  }

  // The average product of a row's room and its price, after a share of the last step.
  double complementarity(double share = 0) const {
    double sum = 0;
    for (std::size_t k = 0; k < n_; ++k) {
      for (std::size_t r = 0; r < slack_[k].size(); ++r) {
        sum +=
            (slack_[k][r] + share * dslack_[k][r]) * (found_.prices[k][r] + share * dprice_[k][r]);
      }
    }
    return count_ == 0 ? 0 : sum / static_cast<double>(count_);
  }

  // Newton's method for all equations at once. The second time only `target_` has changed.
  void step(bool first) {
    ahead_[n_] = {};
    for (std::size_t k = n_; k-- > 0;) go_back(k, first);
    dx_[0] = {};
    for (std::size_t k = 0; k < n_; ++k) go_forward(k);
  }

  void go_back(std::size_t k, bool first) {
    const Step& step = steps_[k];
    Stage& stage = stages_[k];
    const Ahead& next = ahead_[k + 1];
    Ahead& here = ahead_[k];
    here = {};
    Input slope;
    std::array<Input, kStates> cross{};
    if (first) stage.factored = {};
    for (int i = 0; i < kInputs; ++i) {
      slope[i] = step.price[i] + step.curvature[i] * found_.inputs[k][i];
      if (first) stage.factored[i][i] = step.curvature[i];
    }
    for (std::size_t r = 0; r < step.rows.size(); ++r) {
      const Row& row = step.rows[r];
      const double price = found_.prices[k][r];
      const double stiff = price / slack_[k][r];
      const double pull = price + (price * miss(k, r) - target_[k][r]) / slack_[k][r];
      const Terms& terms = terms_[k][r];
      if (terms.state) {
        for (int i = 0; i < kStates; ++i) {
          here.slope[i] += row.state[i] * pull;
          for (int j = 0; j < kStates; ++j) {
            here.curve[i][j] += stiff * row.state[i] * row.state[j];
          }
          for (int t = 0; t < terms.count; ++t) {
            cross[i][terms.input[t]] += stiff * row.state[i] * row.input[terms.input[t]];
          }
        }
      }
      for (int t = 0; t < terms.count; ++t) {
        const int i = terms.input[t];
        slope[i] += row.input[i] * pull;
        if (!first) continue;
        for (int s = 0; s <= t; ++s) {
          const int j = terms.input[s];
          stage.factored[i][j] += stiff * row.input[i] * row.input[j];
        }
      }
    }
    // Add what the state after this step costs.
    State pushed = next.slope;  // With the gap in the equation of the state.
    std::array<Input, kStates> curve_b{};
    std::array<State, kStates> curve_a{};
    for (int i = 0; i < kStates; ++i) {
      pushed[i] += dot(next.curve[i], gaps_[k]);
      for (int l = 0; l < kStates; ++l) {
        for (int j = 0; j < kInputs; ++j) curve_b[i][j] += next.curve[i][l] * step.b[l][j];
        for (int j = 0; j < kStates; ++j) curve_a[i][j] += next.curve[i][l] * step.a[l][j];
      }
    }
    for (int l = 0; l < kStates; ++l) {
      for (int i = 0; i < kInputs; ++i) {
        slope[i] += step.b[l][i] * pushed[l];
        if (!first) continue;
        for (int j = 0; j <= i; ++j) stage.factored[i][j] += step.b[l][i] * curve_b[l][j];
      }
      for (int i = 0; i < kStates; ++i) {
        here.slope[i] += step.a[l][i] * pushed[l];
        for (int j = 0; j < kStates; ++j) here.curve[i][j] += step.a[l][i] * curve_a[l][j];
        for (int j = 0; j < kInputs; ++j) cross[i][j] += step.a[l][i] * curve_b[l][j];
      }
    }
    if (first) {
      factor(stage.factored);
      for (int i = 0; i < kStates; ++i) {
        stage.feedback[i] = cross[i];
        solve_factored(stage.factored, stage.feedback[i]);
        for (double& number : stage.feedback[i]) number = -number;
      }
    }
    stage.fixed = slope;
    solve_factored(stage.factored, stage.fixed);
    for (double& number : stage.fixed) number = -number;
    for (int i = 0; i < kStates; ++i) {
      here.slope[i] += dot(cross[i], stage.fixed);
      for (int j = 0; j < kStates; ++j) here.curve[i][j] += dot(cross[i], stage.feedback[j]);
    }
  }

  void go_forward(std::size_t k) {
    const Step& step = steps_[k];
    du_[k] = stages_[k].fixed;
    for (int i = 0; i < kStates; ++i) {
      for (int j = 0; j < kInputs; ++j) du_[k][j] += stages_[k].feedback[i][j] * dx_[k][i];
    }
    for (int i = 0; i < kStates; ++i) {
      dx_[k + 1][i] = dot(step.a[i], dx_[k]) + dot(step.b[i], du_[k]) + gaps_[k][i];
    }
    for (std::size_t r = 0; r < step.rows.size(); ++r) {
      dslack_[k][r] = -miss(k, r) - value(step.rows[r], terms_[k][r], dx_[k], du_[k]);
      dprice_[k][r] = -(target_[k][r] + found_.prices[k][r] * dslack_[k][r]) / slack_[k][r];
    }
  }

  // The largest share of the last step after which every room and price is still positive.
  double room() const {
    double share = 1.0;
    const auto limit = [&](double number, double change) {
      if (change < 0) share = std::min(share, -number / change);
    };
    for (std::size_t k = 0; k < n_; ++k) {
      for (std::size_t r = 0; r < slack_[k].size(); ++r) {
        limit(slack_[k][r], dslack_[k][r]);
        limit(found_.prices[k][r], dprice_[k][r]);
      }
    }
    return share;
  }

  void move(double share) {
    for (std::size_t k = 0; k <= n_; ++k) {
      for (int i = 0; i < kStates; ++i) {
        const double worth = ahead_[k].slope[i] + dot(ahead_[k].curve[i], dx_[k]);
        found_.worth[k][i] += share * (worth - found_.worth[k][i]);
        found_.states[k][i] += share * dx_[k][i];
      }
      if (k == n_) break;
      for (int i = 0; i < kInputs; ++i) found_.inputs[k][i] += share * du_[k][i];
      for (std::size_t r = 0; r < slack_[k].size(); ++r) {
        slack_[k][r] += share * dslack_[k][r];
        found_.prices[k][r] += share * dprice_[k][r];
      }
    }
  }

  const std::vector<Step>& steps_;
  std::size_t n_;
  std::size_t count_ = 0;
  Solution found_;
  std::vector<std::vector<Terms>> terms_;
  std::vector<std::vector<double>> slack_;  // The room that every row has left.
  std::vector<std::vector<double>> dslack_;
  std::vector<std::vector<double>> dprice_;
  std::vector<std::vector<double>> target_;
  std::vector<State> dx_;
  std::vector<Input> du_;
  std::vector<State> gaps_;
  std::vector<Stage> stages_;
  std::vector<Ahead> ahead_;
};

}  // namespace

Solution solve(const State& start, const std::vector<Step>& steps) {
  return Solver(start, steps).run();
}

}  // namespace ebb::horizon
