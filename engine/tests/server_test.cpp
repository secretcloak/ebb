#include "ebb/server.hpp"

#include <doctest/doctest.h>

#include <algorithm>
#include <array>
#include <memory>

#include "ebb/random.hpp"

using ebb::Completion;
using ebb::Hardware;
using ebb::Priority;
using ebb::Request;
using ebb::Server;
using ebb::ServingLimits;

namespace {

Request request(double arrival, int prompt, int answer, Priority priority = Priority::kUrgent) {
  return {arrival, static_cast<std::uint16_t>(prompt), static_cast<std::uint16_t>(answer), priority,
          0};
}

const Hardware kHardware;
const auto kShared = std::make_shared<const Hardware>();

}  // namespace

TEST_CASE("one request takes the time and energy that the hardware model says") {
  Server server(kShared, {});
  std::vector<Completion> done;
  server.submit(request(1.0, 1000, 100));
  const double joules = server.advance(10.0, done);
  REQUIRE(done.size() == 1);

  const double reading = kHardware.answering_seconds(0, 1) + kHardware.prompt_seconds(1000, 1);
  const double answering = 99 * kHardware.answering_seconds(1, 1);
  CHECK(done[0].first_token == doctest::Approx(1.0 + reading));
  CHECK(done[0].finish == doctest::Approx(1.0 + reading + answering));

  const double busy = kHardware.answering_seconds(0, 1) * kHardware.answering_watts(0, 1) +
                      kHardware.prompt_seconds(1000, 1) * kHardware.prompt_reading_watts(1) +
                      answering * kHardware.answering_watts(1, 1);
  CHECK(joules == doctest::Approx(busy + (10.0 - reading - answering) * kHardware.idle_watts));
}

TEST_CASE("every request is answered exactly once, and energy does not depend on the step") {
  std::vector<Request> requests;
  ebb::Random random(4);
  double t = 0;
  for (int i = 0; i < 3000; ++i) {
    t += random.exponential(0.1);
    requests.push_back(request(t, 1 + static_cast<int>(random.below(7000)),
                               1 + static_cast<int>(random.below(400)),
                               static_cast<Priority>(random.below(3))));
  }
  double energy[2] = {};
  std::vector<double> finish[2];
  for (const int way : {0, 1}) {
    Server server(kShared, {});
    for (const auto& r : requests) server.submit(r);
    std::vector<Completion> done;
    const double step = way == 0 ? 2000.0 : 0.37;
    for (double now = 0; now < 2000.0;) {
      now = std::min(2000.0, now + step);
      energy[way] += server.advance(now, done);
    }
    CHECK(server.empty());
    REQUIRE(done.size() == requests.size());
    for (const auto& c : done) {
      REQUIRE(c.first_token > c.request.arrival);
      REQUIRE(c.finish >= c.first_token);
      finish[way].push_back(c.finish);
    }
  }
  CHECK(energy[0] == doctest::Approx(energy[1]).epsilon(1e-9));
  for (std::size_t i = 0; i < finish[0].size(); ++i) {
    REQUIRE(finish[0][i] == doctest::Approx(finish[1][i]).epsilon(1e-9));
  }
}

TEST_CASE("urgent requests go first when several are waiting") {
  Server server(kShared, {.max_running = 1});
  std::vector<Completion> done;
  server.submit(request(0, 100, 50, Priority::kFlexible));
  server.submit(request(0, 100, 50, Priority::kStandard));
  server.submit(request(0.1, 100, 50, Priority::kUrgent));
  server.advance(20, done);
  REQUIRE(done.size() == 3);
  // The standard request was alone at time zero, so it had already started.
  CHECK(done[0].request.priority == Priority::kStandard);
  CHECK(done[1].request.priority == Priority::kUrgent);
  CHECK(done[2].request.priority == Priority::kFlexible);
}

TEST_CASE("the limits on running requests and memory hold") {
  Server server(kShared,
                {.max_running = 8, .prompt_tokens_per_round = 512, .memory_tokens = 10'000});
  std::vector<Completion> done;
  for (int i = 0; i < 50; ++i) server.submit(request(0, 2000, 300));
  int most = 0;
  for (double t = 0.05; t < 200; t += 0.05) {
    server.advance(t, done);
    most = std::max(most, server.running());
  }
  CHECK(most == 4);  // Four requests of 2,300 tokens fit in 10,000.
  CHECK(done.size() == 50);
  CHECK_THROWS_AS(server.submit(request(200, 9000, 2000)), std::invalid_argument);
}

TEST_CASE("slowing the clock saves power, and is free for answers only down to the threshold") {
  CHECK(kHardware.answering_seconds(1, 0.6) == doctest::Approx(kHardware.answering_seconds(1, 1)));
  CHECK(kHardware.answering_seconds(1, 0.45) > 1.2 * kHardware.answering_seconds(1, 1));
  CHECK(kHardware.answering_seconds(256, 0.8) ==
        doctest::Approx(kHardware.answering_seconds(256, 1) / 0.8));
  double previous = 0;
  for (double clock = 0.4; clock <= 1.0; clock += 0.05) {
    const double watts = kHardware.answering_watts(100, clock);
    CHECK(watts > previous);
    previous = watts;
  }
}

TEST_CASE("a server finishes its work before it sleeps, and takes time to wake") {
  Server server(kShared, {});
  std::vector<Completion> done;
  server.submit(request(0, 500, 200));
  server.advance(0.5, done);
  server.sleep_when_empty();
  CHECK_THROWS_AS(server.submit(request(1, 10, 10)), std::logic_error);
  server.advance(60, done);
  CHECK(done.size() == 1);
  CHECK(server.state() == Server::State::kSleeping);
  CHECK(server.advance(70, done) == doctest::Approx(10 * kHardware.sleeping_watts));

  server.wake();
  server.submit(request(70, 500, 10));
  server.advance(70 + kHardware.wake_seconds, done);
  CHECK(done.size() == 1);
  server.advance(75 + kHardware.wake_seconds, done);
  REQUIRE(done.size() == 2);
  CHECK(done[1].first_token > 70 + kHardware.wake_seconds);
}

TEST_CASE("a server reports how far each answer has come") {
  Server server(kShared, {});
  server.submit(request(0.0, 100, 50));
  server.submit(request(0.1, 100, 400));
  std::vector<ebb::Progress> progress;
  std::vector<Completion> done;
  std::array<int, 2> before{};
  int seen_first = 0;
  while (done.size() < 2) {
    server.advance(server.now() + 0.05, done);
    progress.clear();
    server.progress(progress);
    for (const ebb::Progress& p : progress) {
      const std::size_t i = p.request.generated_tokens == 50 ? 0 : 1;
      CHECK(p.tokens >= before[i]);
      CHECK(p.tokens >= 1);
      CHECK(p.tokens < p.request.generated_tokens);
      before[i] = p.tokens;
      seen_first += i == 0;
    }
  }
  CHECK(seen_first > 5);
  CHECK(before[0] >= 45);
  CHECK(before[1] >= 390);
  progress.clear();
  server.progress(progress);
  CHECK(progress.empty());
}
