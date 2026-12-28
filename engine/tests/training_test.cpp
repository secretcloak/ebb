#include "ebb/training.hpp"

#include <doctest/doctest.h>

#include <stdexcept>

using ebb::TrainingHardware;
using ebb::TrainingJob;
using ebb::TrainingJobConfig;
using State = ebb::TrainingJob::State;

namespace {

constexpr ebb::TrainingOrder kPause{700, true};

TrainingJobConfig small() {
  TrainingJobConfig config;
  config.servers = 2;
  return config;
}

}  // namespace

TEST_CASE("a power limit saves more power than it costs speed, down to 400 watts") {
  const TrainingHardware server;
  CHECK(server.watts(700) == 7920);
  CHECK(server.speed(700) == 1);
  CHECK(server.watts(400) == 5520);
  CHECK(server.speed(400) == doctest::Approx(24853.4 / 30271.0));
  CHECK(server.speed(450) > server.speed(400));
  CHECK(server.speed(450) < server.speed(500));
  CHECK(server.speed(100) == server.speed(200));  // The card accepts no lower limit.
  double best = 0;
  double best_cap = 0;
  for (double cap = 200; cap <= 700; cap += 50) {
    const double work_per_joule = server.speed(cap) / server.watts(cap);
    if (work_per_joule > best) {
      best = work_per_joule;
      best_cap = cap;
    }
  }
  CHECK(best_cap >= 400);
  CHECK(best_cap <= 500);
}

TEST_CASE("a job counts its steps and saves now and then") {
  TrainingJobConfig config = small();
  config.save_every = 100;
  TrainingJob job(config);
  CHECK(job.advance(99) == doctest::Approx(99 * 2 * 7920));
  CHECK(job.steps() == 19);
  job.advance(2);
  CHECK(job.state() == State::kSaving);
  CHECK(job.saved_steps() == 0);
  job.advance(18);
  CHECK(job.state() == State::kTraining);
  CHECK(job.saved_steps() == 20);

  // Many short periods are the same as a long one.
  TrainingJob other(config);
  for (int i = 0; i < 1190; ++i) other.advance(0.1);
  CHECK(other.steps() == job.steps());
  CHECK(other.saved_steps() == job.saved_steps());
}

TEST_CASE("a paused job finishes its step, saves, waits, and loses nothing") {
  TrainingJob job(small());
  job.advance(52);
  job.obey(kPause);
  CHECK(job.state() == State::kTraining);
  job.advance(3);
  CHECK(job.state() == State::kSaving);
  CHECK(job.watts() == 2 * 2276);
  job.advance(18);
  CHECK(job.state() == State::kPaused);
  CHECK(job.steps() == 11);
  CHECK(job.saved_steps() == 11);
  CHECK(job.advance(3600) == doctest::Approx(3600.0 * 2 * 2276));
  CHECK(job.steps() == 11);
  job.obey({});
  CHECK(job.state() == State::kTraining);
  job.advance(50);
  CHECK(job.steps() == 21);
  CHECK(job.repeated_steps() == 0);
}

TEST_CASE("a job that is told to go on while it saves does not wait") {
  TrainingJob job(small());
  job.obey(kPause);
  job.advance(10);
  CHECK(job.state() == State::kSaving);
  job.obey({});
  job.advance(13 + 5);
  CHECK(job.state() == State::kTraining);
  CHECK(job.steps() == 2);
}

TEST_CASE("a crash costs the steps since the last checkpoint, and nothing after a pause") {
  TrainingJob job(small());
  job.advance(500);
  job.crash();
  CHECK(job.steps() == 0);
  CHECK(job.repeated_steps() == 100);
  job.advance(1980);
  CHECK(job.state() == State::kTraining);

  job.advance(500);
  job.obey(kPause);
  job.advance(60);
  REQUIRE(job.state() == State::kPaused);
  const auto steps = job.steps();
  job.crash();
  CHECK(job.state() == State::kLoading);
  job.advance(1980);
  CHECK(job.state() == State::kPaused);  // It still waits for the end of the event.
  CHECK(job.steps() == steps);
  CHECK(job.repeated_steps() == 100);
}

TEST_CASE("a slower job uses less power and does less") {
  TrainingJob job(small());
  job.obey({400, false});
  CHECK(job.advance(1000) == doctest::Approx(1000.0 * 2 * 5520));
  CHECK(job.steps() == 164);
}

TEST_CASE("a job that makes no sense is refused") {
  TrainingJobConfig config;
  config.servers = 0;
  CHECK_THROWS_AS(TrainingJob{config}, std::invalid_argument);
  config = {};
  config.step_seconds = 0;
  CHECK_THROWS_AS(TrainingJob{config}, std::invalid_argument);
}
