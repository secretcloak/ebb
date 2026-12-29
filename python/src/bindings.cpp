#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>
#include <nanobind/stl/array.h>
#include <nanobind/stl/optional.h>
#include <nanobind/stl/pair.h>
#include <nanobind/stl/shared_ptr.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/vector.h>

#include <limits>
#include <memory>
#include <span>
#include <stdexcept>
#include <utility>
#include <vector>

#include "ebb/controller.hpp"
#include "ebb/fleet.hpp"
#include "ebb/planner.hpp"
#include "ebb/random.hpp"
#include "ebb/replay.hpp"
#include "ebb/server.hpp"
#include "ebb/settings.hpp"
#include "ebb/site.hpp"
#include "ebb/site_controller.hpp"
#include "ebb/training.hpp"

namespace nb = nanobind;
using namespace nb::literals;

void bind_network(nb::module_& m);
void bind_group(nb::module_& m);

namespace {

// Hands a vector to numpy without copying it.
template <typename T>
nb::ndarray<nb::numpy, T, nb::ndim<1>> to_numpy(std::vector<T> values) {
  auto* owned = new std::vector<T>(std::move(values));
  nb::capsule owner(owned, [](void* p) noexcept { delete static_cast<std::vector<T>*>(p); });
  return nb::ndarray<nb::numpy, T, nb::ndim<1>>(owned->data(), {owned->size()}, owner);
}

nb::dict requests_until(ebb::Playback& playback, double until) {
  std::vector<ebb::Request> requests;
  playback.take_until(until, requests);
  std::vector<double> arrival;
  std::vector<std::uint16_t> context;
  std::vector<std::uint16_t> generated;
  std::vector<std::uint8_t> priority;
  std::vector<std::uint8_t> service;
  for (const auto& r : requests) {
    arrival.push_back(r.arrival);
    context.push_back(r.context_tokens);
    generated.push_back(r.generated_tokens);
    priority.push_back(static_cast<std::uint8_t>(r.priority));
    service.push_back(r.service);
  }
  nb::dict out;
  out["arrival"] = to_numpy(std::move(arrival));
  out["context_tokens"] = to_numpy(std::move(context));
  out["generated_tokens"] = to_numpy(std::move(generated));
  out["priority"] = to_numpy(std::move(priority));
  out["service"] = to_numpy(std::move(service));
  return out;
}

using Column = nb::ndarray<const double, nb::ndim<1>, nb::c_contig, nb::device::cpu>;

// Gives one server a list of requests and records its power until all of them are answered.
nb::dict run_server(const ebb::Hardware& hardware, const ebb::ServingLimits& limits,
                    const Column& arrival, const Column& prompt, const Column& answer,
                    double sample_seconds) {
  if (prompt.size() != arrival.size() || answer.size() != arrival.size()) {
    throw std::invalid_argument("arrival, prompt and answer must have the same length");
  }
  if (!(sample_seconds > 0)) throw std::invalid_argument("sample_seconds must be positive");
  ebb::Server server(std::make_shared<ebb::Hardware>(hardware), limits);
  for (std::size_t i = 0; i < arrival.size(); ++i) {
    server.submit({arrival.data()[i], static_cast<std::uint16_t>(prompt.data()[i]),
                   static_cast<std::uint16_t>(answer.data()[i]), ebb::Priority::kUrgent, 0});
  }
  std::vector<ebb::Completion> done;
  std::vector<double> watts;
  std::vector<double> running;
  while (done.size() < arrival.size()) {
    const double joules =
        server.advance(static_cast<double>(watts.size() + 1) * sample_seconds, done);
    watts.push_back(joules / sample_seconds);
    running.push_back(server.running());
  }
  std::vector<double> arrived;
  std::vector<double> first_token;
  std::vector<double> finish;
  std::vector<double> tokens;
  for (const auto& c : done) {
    arrived.push_back(c.request.arrival);
    first_token.push_back(c.first_token);
    finish.push_back(c.finish);
    tokens.push_back(c.request.generated_tokens);
  }
  nb::dict out;
  out["watts"] = to_numpy(std::move(watts));
  out["running"] = to_numpy(std::move(running));
  out["arrival"] = to_numpy(std::move(arrived));
  out["first_token"] = to_numpy(std::move(first_token));
  out["finish"] = to_numpy(std::move(finish));
  out["generated_tokens"] = to_numpy(std::move(tokens));
  return out;
}

}  // namespace

NB_MODULE(_engine, m) {
  m.doc() = "The Ebb engine: the same C++ code that runs in the browser demo.";
  m.attr("__version__") = EBB_VERSION;
  m.def("mix64", &ebb::mix64, "value"_a, "Mix a value into a well-spread 64-bit hash.");

  nb::class_<ebb::ServiceRecording>(m, "ServiceRecording")
      .def_ro("name", &ebb::ServiceRecording::name)
      .def_ro("start", &ebb::ServiceRecording::start)
      .def_ro("mix", &ebb::ServiceRecording::mix)
      .def_prop_ro(
          "counts", [](const ebb::ServiceRecording& s) { return to_numpy(std::vector(s.counts)); },
          nb::rv_policy::move)
      .def_prop_ro(
          "mean_sizes",
          [](const ebb::ServiceRecording& s) {
            std::vector<std::array<double, 2>> means;
            for (std::size_t hour = 0; hour + 1 < s.hour_offsets.size(); ++hour) {
              std::array<double, 2> mean{};
              const double count = s.hour_offsets[hour + 1] - s.hour_offsets[hour];
              for (std::uint32_t i = s.hour_offsets[hour]; i < s.hour_offsets[hour + 1]; ++i) {
                mean[0] += s.sizes[i].context_tokens / count;
                mean[1] += s.sizes[i].generated_tokens / count;
              }
              means.push_back(mean);
            }
            return means;
          },
          "Mean prompt and answer tokens of a request, for every hour.");

  nb::class_<ebb::Replay>(m, "Replay", "A recording of real AI traffic.")
      .def_static(
          "parse",
          [](nb::bytes data) {
            return std::make_shared<ebb::Replay>(ebb::Replay::parse(
                {reinterpret_cast<const std::byte*>(data.c_str()), data.size()}));
          },
          "data"_a, "Read a replay file. Raises RuntimeError if it is damaged.")
      .def_prop_ro("bin_seconds", &ebb::Replay::bin_seconds)
      .def_prop_ro("services", &ebb::Replay::services, nb::rv_policy::reference_internal)
      .def_prop_ro("common_start", &ebb::Replay::common_start)
      .def_prop_ro("common_end", &ebb::Replay::common_end);

  nb::class_<ebb::Playback>(m, "Playback", "Plays a recording back as single requests.")
      .def(
          "__init__",
          [](ebb::Playback* self, std::shared_ptr<ebb::Replay> replay, std::int64_t start,
             double scale, std::uint64_t seed) {
            new (self) ebb::Playback(std::move(replay), start, scale, seed);
          },
          "replay"_a, "start"_a, "scale"_a = 1.0, "seed"_a = 0)
      .def("take_until", &requests_until, "until"_a,
           "Return the requests that arrive before `until` seconds and were not returned yet.");

  nb::class_<ebb::Hardware>(m, "Hardware", "Speed and power of one four-GPU server.")
      .def(nb::init<>())
      .def_rw("gpus", &ebb::Hardware::gpus)
      .def_rw("round_seconds", &ebb::Hardware::round_seconds)
      .def_rw("seconds_per_running", &ebb::Hardware::seconds_per_running)
      .def_rw("seconds_per_prompt_token", &ebb::Hardware::seconds_per_prompt_token)
      .def_rw("sleeping_watts", &ebb::Hardware::sleeping_watts)
      .def_rw("idle_watts", &ebb::Hardware::idle_watts)
      .def_rw("answering_low_watts", &ebb::Hardware::answering_low_watts)
      .def_rw("answering_high_watts", &ebb::Hardware::answering_high_watts)
      .def_rw("answering_midpoint", &ebb::Hardware::answering_midpoint)
      .def_rw("answering_steepness", &ebb::Hardware::answering_steepness)
      .def_rw("prompt_watts", &ebb::Hardware::prompt_watts)
      .def_rw("fixed_watts", &ebb::Hardware::fixed_watts)
      .def_rw("linear_share", &ebb::Hardware::linear_share)
      .def_rw("lowest_clock", &ebb::Hardware::lowest_clock)
      .def_rw("free_clock", &ebb::Hardware::free_clock)
      .def_rw("compute_bound_running", &ebb::Hardware::compute_bound_running)
      .def_rw("wake_seconds", &ebb::Hardware::wake_seconds)
      .def("answering_watts", &ebb::Hardware::answering_watts, "running"_a, "clock"_a = 1.0)
      .def("prompt_reading_watts", &ebb::Hardware::prompt_reading_watts, "clock"_a = 1.0);

  nb::class_<ebb::ServingLimits>(m, "ServingLimits", "How much work a server takes on at once.")
      .def(nb::init<>())
      .def_rw("max_running", &ebb::ServingLimits::max_running)
      .def_rw("prompt_tokens_per_round", &ebb::ServingLimits::prompt_tokens_per_round)
      .def_rw("memory_tokens", &ebb::ServingLimits::memory_tokens);

  m.def("run_server", &run_server, "hardware"_a, "limits"_a, "arrival"_a, "prompt"_a, "answer"_a,
        "sample_seconds"_a = 1.0,
        "Give one server a list of requests and record its power until all are answered.");

  nb::enum_<ebb::Priority>(m, "Priority", "How soon a request needs its answer.")
      .value("URGENT", ebb::Priority::kUrgent)
      .value("STANDARD", ebb::Priority::kStandard)
      .value("FLEXIBLE", ebb::Priority::kFlexible);

  nb::enum_<ebb::Server::State>(m, "ServerState")
      .value("AWAKE", ebb::Server::State::kAwake)
      .value("SLEEPING", ebb::Server::State::kSleeping)
      .value("WAKING", ebb::Server::State::kWaking)
      .value("BROKEN", ebb::Server::State::kBroken);

  nb::class_<ebb::Server>(m, "Server", "One simulated AI server.")
      .def(
          "__init__",
          [](ebb::Server* self, const ebb::Hardware& hardware, const ebb::ServingLimits& limits) {
            new (self) ebb::Server(std::make_shared<const ebb::Hardware>(hardware), limits);
          },
          "hardware"_a, "limits"_a)
      .def(
          "submit",
          [](ebb::Server& server, double arrival, std::uint16_t prompt, std::uint16_t answer,
             ebb::Priority priority) { server.submit({arrival, prompt, answer, priority, 0}); },
          "arrival"_a, "prompt_tokens"_a, "answer_tokens"_a, "priority"_a)
      .def(
          "advance",
          [](ebb::Server& server, double until) {
            std::vector<ebb::Completion> done;
            const double joules = server.advance(until, done);
            std::vector<double> arrivals;
            for (const auto& c : done) arrivals.push_back(c.request.arrival);
            return std::pair(joules, arrivals);
          },
          "until"_a, "Run until `until`. Returns the joules used and the arrivals now answered.")
      .def(
          "progress",
          [](const ebb::Server& server) {
            std::vector<ebb::Progress> progress;
            server.progress(progress);
            std::vector<std::pair<double, int>> out;
            for (const auto& p : progress) out.emplace_back(p.request.arrival, p.tokens);
            return out;
          },
          "The arrival of every request being answered, and how many tokens it has so far.")
      .def("set_clock", &ebb::Server::set_clock, "share"_a)
      .def("sleep_when_empty", &ebb::Server::sleep_when_empty)
      .def("wake", &ebb::Server::wake)
      .def_prop_ro("now", &ebb::Server::now)
      .def_prop_ro("clock", &ebb::Server::clock)
      .def_prop_ro("state", &ebb::Server::state)
      .def_prop_ro("empty", &ebb::Server::empty)
      .def_prop_ro("running", &ebb::Server::running)
      .def_prop_ro("waiting", &ebb::Server::waiting);

  nb::class_<ebb::Settings>(m, "Settings", "How a fleet is run. The default is a normal day.")
      .def(nb::init<>())
      .def_rw("pooled", &ebb::Settings::pooled)
      .def_rw("urgent_servers", &ebb::Settings::urgent_servers)
      .def_rw("standard_servers", &ebb::Settings::standard_servers)
      .def_rw("flexible_servers", &ebb::Settings::flexible_servers)
      .def_rw("urgent_clock", &ebb::Settings::urgent_clock)
      .def_rw("standard_clock", &ebb::Settings::standard_clock)
      .def_rw("flexible_clock", &ebb::Settings::flexible_clock)
      .def_rw("draining_clock", &ebb::Settings::draining_clock)
      .def_rw("sleeping_servers", &ebb::Settings::sleeping_servers)
      .def_rw("flexible_per_second", &ebb::Settings::flexible_per_second);

  m.def("fit", &ebb::fit, "settings"_a, "servers"_a,
        "The same settings for a fleet that now has this many working servers.");

  nb::class_<ebb::Duty>(m, "Duty", "What the settings mean for one server.")
      .def(
          "__init__",
          [](ebb::Duty* self, std::array<bool, ebb::kPriorities> takes, double clock, bool sleeps) {
            new (self) ebb::Duty{takes, clock, sleeps};
          },
          "takes"_a, "clock"_a, "sleeps"_a)
      .def_ro("takes", &ebb::Duty::takes)
      .def_ro("clock", &ebb::Duty::clock)
      .def_ro("sleeps", &ebb::Duty::sleeps);
  m.def("duties", &ebb::duties, "settings"_a, "resting"_a,
        "The duty of every working server. `resting` says which sleep or are about to.");

  nb::class_<ebb::Totals>(m, "Totals", "Work that has arrived since the start.")
      .def(
          "__init__",
          [](ebb::Totals* self, std::uint64_t requests, std::uint64_t prompt_tokens,
             std::uint64_t finished, std::uint64_t finished_answer_tokens) {
            new (self) ebb::Totals{requests, prompt_tokens, finished, finished_answer_tokens};
          },
          "requests"_a = 0, "prompt_tokens"_a = 0, "finished"_a = 0, "finished_answer_tokens"_a = 0)
      .def_rw("requests", &ebb::Totals::requests)
      .def_rw("prompt_tokens", &ebb::Totals::prompt_tokens)
      .def_rw("finished", &ebb::Totals::finished)
      .def_rw("finished_answer_tokens", &ebb::Totals::finished_answer_tokens);

  nb::class_<ebb::Observation>(m, "Observation", "Everything the controller gets to see.")
      .def(
          "__init__",
          [](ebb::Observation* self, double now, double seconds, double watts, int working,
             int asleep, std::int64_t held, const ebb::Settings& settings,
             const std::array<ebb::Totals, ebb::kPriorities>& totals) {
            new (self)
                ebb::Observation{now, seconds, watts, working, asleep, held, settings, totals, {}};
          },
          "now"_a, "seconds"_a, "watts"_a, "working"_a, "asleep"_a, "held"_a, "settings"_a,
          "totals"_a)
      .def_ro("now", &ebb::Observation::now)
      .def_ro("seconds", &ebb::Observation::seconds)
      .def_ro("watts", &ebb::Observation::watts)
      .def_ro("working", &ebb::Observation::working)
      .def_ro("asleep", &ebb::Observation::asleep)
      .def_ro("held", &ebb::Observation::held)
      .def_ro("settings", &ebb::Observation::settings)
      .def_ro("totals", &ebb::Observation::totals);

  nb::class_<ebb::Histogram>(m, "Histogram", "Percentiles of a stream of durations.")
      .def_prop_ro("count", &ebb::Histogram::count)
      .def(nb::init<>())
      .def("merge", &ebb::Histogram::merge, "other"_a)
      .def("mean", &ebb::Histogram::mean)
      .def("quantile", &ebb::Histogram::quantile, "q"_a);

  nb::class_<ebb::ServiceQuality>(m, "ServiceQuality", "What happened to one priority's requests.")
      .def_ro("arrived", &ebb::ServiceQuality::arrived)
      .def_ro("answered_tokens", &ebb::ServiceQuality::answered_tokens)
      .def_ro("first_token", &ebb::ServiceQuality::first_token)
      .def_ro("total", &ebb::ServiceQuality::total);

  nb::class_<ebb::FleetConfig>(m, "FleetConfig")
      .def(nb::init<>())
      .def_rw("servers", &ebb::FleetConfig::servers)
      .def_rw("hardware", &ebb::FleetConfig::hardware)
      .def_rw("limits", &ebb::FleetConfig::limits)
      .def_rw("traffic_scale", &ebb::FleetConfig::traffic_scale)
      .def_rw("seed", &ebb::FleetConfig::seed);

  nb::class_<ebb::Fleet>(m, "Fleet", "A data center full of simulated servers.")
      .def(
          "__init__",
          [](ebb::Fleet* self, const ebb::FleetConfig& config, std::shared_ptr<ebb::Replay> replay,
             std::int64_t start) { new (self) ebb::Fleet(config, std::move(replay), start); },
          "config"_a, "replay"_a, "start"_a)
      .def("advance", &ebb::Fleet::advance, "seconds"_a, nb::call_guard<nb::gil_scoped_release>(),
           "Run for `seconds` and return the average power in watts.")
      .def(
          "twin", [](const ebb::Fleet& fleet) { return ebb::Fleet(fleet); },
          "Return a copy that will receive exactly the same requests.")
      .def("quality", &ebb::Fleet::quality, "priority"_a, nb::rv_policy::reference_internal)
      .def("clear_quality", &ebb::Fleet::clear_quality)
      .def_prop_ro("now", &ebb::Fleet::now)
      .def("break_servers", &ebb::Fleet::break_servers, "first"_a, "count"_a)
      .def("repair", &ebb::Fleet::repair)
      .def_prop_ro("working", &ebb::Fleet::working)
      .def_prop_ro("held", &ebb::Fleet::held)
      .def_prop_ro("longest_hold", &ebb::Fleet::longest_hold)
      .def_prop_ro("asleep", &ebb::Fleet::asleep)
      .def_prop_ro("unfinished", &ebb::Fleet::unfinished);

  nb::class_<ebb::Demand>(m, "Demand", "Work arriving per second.")
      .def(nb::init<>())
      .def(
          "__init__",
          [](ebb::Demand* self, double requests, double prompt_tokens, double answer_tokens) {
            new (self) ebb::Demand{requests, prompt_tokens, answer_tokens};
          },
          "requests"_a, "prompt_tokens"_a, "answer_tokens"_a)
      .def_rw("requests", &ebb::Demand::requests)
      .def_rw("prompt_tokens", &ebb::Demand::prompt_tokens)
      .def_rw("answer_tokens", &ebb::Demand::answer_tokens);

  nb::class_<ebb::Plan>(m, "Plan", "How the fleet should run.")
      .def_ro("pooled", &ebb::Plan::pooled)
      .def_ro("urgent_servers", &ebb::Plan::urgent_servers)
      .def_ro("standard_servers", &ebb::Plan::standard_servers)
      .def_ro("urgent_clock", &ebb::Plan::urgent_clock)
      .def_ro("standard_clock", &ebb::Plan::standard_clock)
      .def_ro("flexible_servers", &ebb::Plan::flexible_servers)
      .def_ro("flexible_clock", &ebb::Plan::flexible_clock)
      .def_ro("flexible_per_second", &ebb::Plan::flexible_per_second)
      .def_ro("effort", &ebb::Plan::effort)
      .def_ro("watts", &ebb::Plan::watts)
      .def_ro("urgent_slowdown", &ebb::Plan::urgent_slowdown)
      .def_ro("standard_slowdown", &ebb::Plan::standard_slowdown);

  nb::class_<ebb::PlanLimits>(m, "PlanLimits")
      .def(nb::init<>())
      .def_rw("urgent_slowdown", &ebb::PlanLimits::urgent_slowdown)
      .def_rw("standard_slowdown", &ebb::PlanLimits::standard_slowdown)
      .def_rw("flexible_slowdown", &ebb::PlanLimits::flexible_slowdown)
      .def_rw("most_reading_share", &ebb::PlanLimits::most_reading_share)
      .def_rw("most_running", &ebb::PlanLimits::most_running)
      .def_rw("standard_from", &ebb::PlanLimits::standard_from)
      .def_rw("urgent_agreed", &ebb::PlanLimits::urgent_agreed)
      .def_rw("standard_agreed", &ebb::PlanLimits::standard_agreed)
      .def_rw("flexible_agreed", &ebb::PlanLimits::flexible_agreed);

  nb::class_<ebb::Planner>(m, "Planner", "Weighs ways to run a fleet within a power limit.")
      .def(nb::init<const ebb::Hardware&, const ebb::PlanLimits&, int>(), "hardware"_a, "limits"_a,
           "servers"_a)
      .def("normal", &ebb::Planner::normal, "demand"_a)
      .def("within", &ebb::Planner::within, "demand"_a, "watts"_a, "asleep"_a = 0)
      .def("catch_up", &ebb::Planner::catch_up, "demand"_a, "watts"_a, "asleep"_a = 0)
      .def("at_effort", &ebb::Planner::at_effort, "demand"_a, "effort"_a, "asleep"_a = 0);

  nb::class_<ebb::ControllerConfig>(m, "ControllerConfig")
      .def(nb::init<>())
      .def_rw("limits", &ebb::ControllerConfig::limits)
      .def_rw("period_seconds", &ebb::ControllerConfig::period_seconds)
      .def_rw("demand_seconds", &ebb::ControllerConfig::demand_seconds)
      .def_rw("safety_margin", &ebb::ControllerConfig::safety_margin)
      .def_rw("shortest_sleep", &ebb::ControllerConfig::shortest_sleep)
      .def_rw("spare_share", &ebb::ControllerConfig::spare_share);

  nb::enum_<ebb::Phase>(m, "Phase")
      .value("NORMAL", ebb::Phase::kNormal)
      .value("EVENT", ebb::Phase::kEvent)
      .value("RECOVERY", ebb::Phase::kRecovery);

  nb::class_<ebb::Controller>(m, "Controller", "Runs a fleet through a grid event.")
      .def(nb::init<const ebb::ControllerConfig&, const ebb::FleetConfig&>(), "config"_a, "fleet"_a)
      .def("start_event",
           nb::overload_cast<const ebb::Fleet&, double, double>(&ebb::Controller::start_event),
           "fleet"_a, "watts"_a, "seconds"_a)
      .def("start_event", nb::overload_cast<double, double, double>(&ebb::Controller::start_event),
           "now"_a, "watts"_a, "seconds"_a)
      .def("end_event", &ebb::Controller::end_event)
      .def("step", nb::overload_cast<ebb::Fleet&, double>(&ebb::Controller::step), "fleet"_a,
           "watts"_a)
      .def("step", nb::overload_cast<const ebb::Observation&>(&ebb::Controller::step), "seen"_a,
           "Say how the servers should run from now on, or None if they may stay as they are.")
      .def("save", &ebb::Controller::save,
           "Everything the controller remembers, so that another one can carry on.")
      .def("restore", &ebb::Controller::restore, "saved"_a, "shift"_a,
           "Carry on where a saved controller was. This clock is `shift` seconds ahead of its "
           "clock.")
      .def_prop_ro("phase", &ebb::Controller::phase)
      .def_prop_ro("plan", &ebb::Controller::plan)
      .def_prop_ro("target_watts", &ebb::Controller::target_watts)
      .def_prop_ro("shortfall_watts", &ebb::Controller::shortfall_watts)
      .def_prop_ro("ceiling_watts", &ebb::Controller::ceiling_watts)
      .def_prop_ro("demand", &ebb::Controller::demand);

  nb::class_<ebb::TrainingHardware>(m, "TrainingHardware", "One server with eight GPUs that train.")
      .def(nb::init<>())
      .def_rw("gpus", &ebb::TrainingHardware::gpus)
      .def_rw("full_cap", &ebb::TrainingHardware::full_cap)
      .def_rw("lowest_cap", &ebb::TrainingHardware::lowest_cap)
      .def_rw("training_watts", &ebb::TrainingHardware::training_watts)
      .def_rw("holding_watts", &ebb::TrainingHardware::holding_watts)
      .def("watts", &ebb::TrainingHardware::watts, "cap"_a)
      .def("speed", &ebb::TrainingHardware::speed, "cap"_a);

  nb::class_<ebb::TrainingJobConfig>(m, "TrainingJobConfig")
      .def(nb::init<>())
      .def_rw("hardware", &ebb::TrainingJobConfig::hardware)
      .def_rw("servers", &ebb::TrainingJobConfig::servers)
      .def_rw("step_seconds", &ebb::TrainingJobConfig::step_seconds)
      .def_rw("save_seconds", &ebb::TrainingJobConfig::save_seconds)
      .def_rw("save_every", &ebb::TrainingJobConfig::save_every)
      .def_rw("load_seconds", &ebb::TrainingJobConfig::load_seconds)
      .def_rw("can_slow", &ebb::TrainingJobConfig::can_slow);

  nb::class_<ebb::TrainingOrder>(m, "TrainingOrder", "What a training job is told to do.")
      .def(
          "__init__",
          [](ebb::TrainingOrder* self, double cap, bool pause) {
            new (self) ebb::TrainingOrder{cap, pause};
          },
          "cap"_a = 700.0, "pause"_a = false)
      .def_ro("cap", &ebb::TrainingOrder::cap)
      .def_ro("pause", &ebb::TrainingOrder::pause);

  nb::enum_<ebb::TrainingJob::State>(m, "TrainingState")
      .value("TRAINING", ebb::TrainingJob::State::kTraining)
      .value("SAVING", ebb::TrainingJob::State::kSaving)
      .value("PAUSED", ebb::TrainingJob::State::kPaused)
      .value("LOADING", ebb::TrainingJob::State::kLoading);

  nb::class_<ebb::TrainingJob>(m, "TrainingJob", "Many servers that train one model in step.")
      .def("obey", &ebb::TrainingJob::obey, "order"_a)
      .def("crash", &ebb::TrainingJob::crash)
      .def_prop_ro("order", &ebb::TrainingJob::order)
      .def_prop_ro("state", &ebb::TrainingJob::state)
      .def_prop_ro("watts", &ebb::TrainingJob::watts)
      .def_prop_ro("steps", &ebb::TrainingJob::steps)
      .def_prop_ro("saved_steps", &ebb::TrainingJob::saved_steps)
      .def_prop_ro("repeated_steps", &ebb::TrainingJob::repeated_steps);

  nb::class_<ebb::BuildingConfig>(m, "BuildingConfig",
                                  "Losses and cooling. Without `rated_watts` a site fills it in.")
      .def(nb::init<>())
      .def_rw("rated_watts", &ebb::BuildingConfig::rated_watts)
      .def_rw("fixed_loss", &ebb::BuildingConfig::fixed_loss)
      .def_rw("loss_share", &ebb::BuildingConfig::loss_share)
      .def_rw("pump_share", &ebb::BuildingConfig::pump_share)
      .def_rw("heat_per_watt", &ebb::BuildingConfig::heat_per_watt)
      .def_rw("delay_seconds", &ebb::BuildingConfig::delay_seconds)
      .def_rw("water_joules_per_kelvin", &ebb::BuildingConfig::water_joules_per_kelvin)
      .def_rw("band_kelvin", &ebb::BuildingConfig::band_kelvin)
      .def_rw("unload_seconds", &ebb::BuildingConfig::unload_seconds)
      .def_rw("most_warmer_kelvin", &ebb::BuildingConfig::most_warmer_kelvin);

  nb::class_<ebb::BuildingPower>(m, "BuildingPower", "Average power, in watts.")
      .def(
          "__init__",
          [](ebb::BuildingPower* self, double losses, double cooling) {
            new (self) ebb::BuildingPower{losses, cooling};
          },
          "losses"_a = 0.0, "cooling"_a = 0.0)
      .def_ro("losses", &ebb::BuildingPower::losses)
      .def_ro("cooling", &ebb::BuildingPower::cooling)
      .def_prop_ro("total", &ebb::BuildingPower::total);

  nb::class_<ebb::Building>(m, "Building", "The building around the machines of a site.")
      .def(nb::init<const ebb::BuildingConfig&>(), "config"_a)
      .def("advance", &ebb::Building::advance, "seconds"_a, "machines"_a,
           "Run for `seconds` while the machines draw `machines` watts.")
      .def("settle", &ebb::Building::settle, "machines"_a,
           "As if the machines had drawn this much for hours.")
      .def("allow_warmer", &ebb::Building::allow_warmer, "kelvin"_a)
      .def_static("steady", &ebb::Building::steady, "config"_a, "machines"_a,
                  "What the building draws in the long run while the machines draw this much.")
      .def_prop_ro("allowed_warmer", &ebb::Building::allowed_warmer)
      .def_prop_ro("water_kelvin", &ebb::Building::water_kelvin);

  nb::class_<ebb::BatteryConfig>(m, "BatteryConfig")
      .def(
          "__init__",
          [](ebb::BatteryConfig* self, double most_watts, double capacity_joules) {
            new (self) ebb::BatteryConfig{most_watts, capacity_joules};
          },
          "most_watts"_a, "capacity_joules"_a)
      .def_rw("most_watts", &ebb::BatteryConfig::most_watts)
      .def_rw("capacity_joules", &ebb::BatteryConfig::capacity_joules)
      .def_rw("lowest_share", &ebb::BatteryConfig::lowest_share)
      .def_rw("highest_share", &ebb::BatteryConfig::highest_share)
      .def_rw("one_way_share", &ebb::BatteryConfig::one_way_share)
      .def_rw("own_share", &ebb::BatteryConfig::own_share)
      .def_rw("charging_share", &ebb::BatteryConfig::charging_share);

  nb::class_<ebb::BatteryOrder>(m, "BatteryOrder",
                                "The levels of site power at which a battery helps and charges.")
      .def(
          "__init__",
          [](ebb::BatteryOrder* self, double cover_above, double charge_below) {
            new (self) ebb::BatteryOrder{cover_above, charge_below};
          },
          "cover_above"_a = std::numeric_limits<double>::infinity(), "charge_below"_a = 0.0)
      .def_ro("cover_above", &ebb::BatteryOrder::cover_above)
      .def_ro("charge_below", &ebb::BatteryOrder::charge_below);

  nb::class_<ebb::BatterySeen>(m, "BatterySeen", "What the controller sees of a battery.")
      .def(
          "__init__",
          [](ebb::BatterySeen* self, double watts, double left_joules, bool full) {
            new (self) ebb::BatterySeen{watts, left_joules, full};
          },
          "watts"_a = 0.0, "left_joules"_a = 0.0, "full"_a = true)
      .def_ro("watts", &ebb::BatterySeen::watts)
      .def_ro("left_joules", &ebb::BatterySeen::left_joules)
      .def_ro("full", &ebb::BatterySeen::full);

  nb::class_<ebb::Battery>(m, "Battery", "A battery next to the machines of a site.")
      .def(nb::init<const ebb::BatteryConfig&>(), "config"_a)
      .def("advance", &ebb::Battery::advance, "seconds"_a, "others"_a,
           "Run for `seconds` while the rest of the site draws `others` watts. Return what the "
           "battery adds.")
      .def("obey", &ebb::Battery::obey, "order"_a)
      .def_prop_ro("left_joules", &ebb::Battery::left_joules)
      .def_prop_ro("full", &ebb::Battery::full);

  nb::class_<ebb::SiteConfig>(m, "SiteConfig")
      .def(
          "__init__",
          [](ebb::SiteConfig* self, const ebb::FleetConfig& fleet,
             std::vector<ebb::TrainingJobConfig> training,
             const std::optional<ebb::BuildingConfig>& building,
             const std::optional<ebb::BatteryConfig>& battery) {
            new (self) ebb::SiteConfig{fleet, std::move(training), building, battery};
          },
          "fleet"_a = ebb::FleetConfig{}, "training"_a = std::vector<ebb::TrainingJobConfig>{},
          "building"_a = nb::none(), "battery"_a = nb::none())
      .def_rw("fleet", &ebb::SiteConfig::fleet)
      .def_rw("training", &ebb::SiteConfig::training)
      .def_rw("building", &ebb::SiteConfig::building, nb::arg().none())
      .def_rw("battery", &ebb::SiteConfig::battery, nb::arg().none());

  nb::class_<ebb::SitePower>(m, "SitePower", "Average power, in watts.")
      .def_ro("serving", &ebb::SitePower::serving)
      .def_ro("training", &ebb::SitePower::training)
      .def_ro("building", &ebb::SitePower::building)
      .def_ro("battery", &ebb::SitePower::battery)
      .def_prop_ro("machines", &ebb::SitePower::machines)
      .def_prop_ro("total", &ebb::SitePower::total);

  nb::class_<ebb::TrainingSeen>(m, "TrainingSeen", "What the controller sees of a training job.")
      .def(
          "__init__",
          [](ebb::TrainingSeen* self, double watts, bool listens) {
            new (self) ebb::TrainingSeen{watts, listens};
          },
          "watts"_a, "listens"_a)
      .def_ro("watts", &ebb::TrainingSeen::watts)
      .def_ro("listens", &ebb::TrainingSeen::listens);

  nb::class_<ebb::SiteObservation>(m, "SiteObservation",
                                   "Everything the controller of a site gets to see.")
      .def_ro("serving", &ebb::SiteObservation::serving)
      .def_ro("training", &ebb::SiteObservation::training)
      .def_ro("building", &ebb::SiteObservation::building)
      .def_ro("battery", &ebb::SiteObservation::battery);

  nb::class_<ebb::SiteOrders>(m, "SiteOrders", "What the controller of a site wants to change.")
      .def(
          "__init__",
          [](ebb::SiteOrders* self, const std::optional<ebb::Settings>& serving,
             std::vector<ebb::TrainingOrder> training, double warmer_kelvin,
             const ebb::BatteryOrder& battery) {
            new (self) ebb::SiteOrders{serving, std::move(training), warmer_kelvin, battery};
          },
          "serving"_a.none(), "training"_a, "warmer_kelvin"_a = 0.0,
          "battery"_a = ebb::BatteryOrder{})
      .def_ro("serving", &ebb::SiteOrders::serving)
      .def_ro("training", &ebb::SiteOrders::training)
      .def_ro("warmer_kelvin", &ebb::SiteOrders::warmer_kelvin)
      .def_ro("battery", &ebb::SiteOrders::battery);

  nb::class_<ebb::Site>(m, "Site",
                        "A fleet that answers requests, and the training jobs beside it.")
      .def(
          "__init__",
          [](ebb::Site* self, const ebb::SiteConfig& config, std::shared_ptr<ebb::Replay> replay,
             std::int64_t start) { new (self) ebb::Site(config, std::move(replay), start); },
          "config"_a, "replay"_a, "start"_a)
      .def("advance", &ebb::Site::advance, "seconds"_a, nb::call_guard<nb::gil_scoped_release>(),
           "Run for `seconds` and return the average power.")
      .def(
          "twin", [](const ebb::Site& site) { return ebb::Site(site); },
          "Return a copy that will receive exactly the same requests.")
      .def("observe", &ebb::Site::observe, "seconds"_a, "power"_a,
           "What a controller gets to see, given the average power of the last `seconds`.")
      .def("apply", &ebb::Site::apply, "orders"_a)
      .def_prop_ro("now", &ebb::Site::now)
      .def_prop_ro(
          "fleet", [](ebb::Site& site) -> ebb::Fleet& { return site.fleet(); },
          nb::rv_policy::reference_internal)
      .def_prop_ro(
          "training",
          [](nb::handle self) {
            nb::list jobs;
            for (ebb::TrainingJob& job : nb::cast<ebb::Site&>(self).training()) {
              jobs.append(nb::cast(&job, nb::rv_policy::reference_internal, self));
            }
            return jobs;
          },
          nb::sig("def training(self) -> list[TrainingJob]"))
      .def_prop_ro(
          "building", [](ebb::Site& site) { return site.building() ? &*site.building() : nullptr; },
          nb::rv_policy::reference_internal)
      .def_prop_ro(
          "battery", [](ebb::Site& site) { return site.battery() ? &*site.battery() : nullptr; },
          nb::rv_policy::reference_internal);

  nb::class_<ebb::ServingAhead>(m, "ServingAhead", "Requests in one step of the time ahead.")
      .def(
          "__init__",
          [](ebb::ServingAhead* self, const std::array<double, 4>& watts, double flexible_gpus,
             double first_tenth_saves) {
            new (self) ebb::ServingAhead{watts, flexible_gpus, first_tenth_saves};
          },
          "watts"_a, "flexible_gpus"_a, "first_tenth_saves"_a = 0)
      .def_ro("watts", &ebb::ServingAhead::watts)
      .def_ro("flexible_gpus", &ebb::ServingAhead::flexible_gpus)
      .def_ro("first_tenth_saves", &ebb::ServingAhead::first_tenth_saves);

  nb::class_<ebb::Outlook>(m, "Outlook", "What a plan knows about this moment and the time ahead.")
      .def(nb::init<>())
      .def_rw("seconds", &ebb::Outlook::seconds)
      .def_rw("target", &ebb::Outlook::target)
      .def_rw("serving", &ebb::Outlook::serving)
      .def_rw("training", &ebb::Outlook::training)
      .def_rw("paused", &ebb::Outlook::paused)
      .def_rw("building_scale", &ebb::Outlook::building_scale)
      .def_rw("cooling", &ebb::Outlook::cooling)
      .def_rw("water_kelvin", &ebb::Outlook::water_kelvin)
      .def_rw("battery_joules", &ebb::Outlook::battery_joules);

  nb::class_<ebb::Course>(m, "Course", "How a site runs from now on.")
      .def(nb::init<>())
      .def_rw("found", &ebb::Course::found)
      .def_rw("paused", &ebb::Course::paused)
      .def_rw("machines", &ebb::Course::machines)
      .def_rw("serving_effort", &ebb::Course::serving_effort)
      .def_rw("battery_watts", &ebb::Course::battery_watts)
      .def_rw("warmer_kelvin", &ebb::Course::warmer_kelvin)
      .def_rw("shortfall", &ebb::Course::shortfall)
      .def_rw("lost", &ebb::Course::lost)
      .def_rw("postponed", &ebb::Course::postponed)
      .def_rw("tried", &ebb::Course::tried);

  nb::class_<ebb::SitePlanner>(m, "SitePlanner", "Plans the rest of a grid event for a whole site.")
      .def(nb::init<const ebb::SiteConfig&>(), "site"_a)
      .def("plan", &ebb::SitePlanner::plan, "outlook"_a, nb::call_guard<nb::gil_scoped_release>())
      .def("shortfall_after", &ebb::SitePlanner::shortfall_after, "outlook"_a, "course"_a);

  nb::class_<ebb::SiteControllerConfig>(m, "SiteControllerConfig")
      .def(nb::init<>())
      .def_rw("serving", &ebb::SiteControllerConfig::serving)
      .def_rw("most_serving_effort", &ebb::SiteControllerConfig::most_serving_effort)
      .def_rw("ease_seconds", &ebb::SiteControllerConfig::ease_seconds)
      .def_rw("cool_down_seconds", &ebb::SiteControllerConfig::cool_down_seconds)
      .def_rw("plan_ahead", &ebb::SiteControllerConfig::plan_ahead)
      .def_rw("replan_seconds", &ebb::SiteControllerConfig::replan_seconds)
      .def_rw("plan_in_background", &ebb::SiteControllerConfig::plan_in_background);

  nb::class_<ebb::SiteController>(m, "SiteController", "Runs a whole site through a grid event.")
      .def(nb::init<const ebb::SiteControllerConfig&, const ebb::SiteConfig&>(), "config"_a,
           "site"_a)
      .def("start_event", &ebb::SiteController::start_event, "now"_a, "watts"_a, "seconds"_a)
      .def("bids", &ebb::SiteController::bids, "count"_a,
           "What the site would lose until the end of the event at some levels of power.")
      .def("change_target", &ebb::SiteController::change_target, "watts"_a)
      .def("end_event", &ebb::SiteController::end_event)
      .def("propose", &ebb::SiteController::propose, "course"_a, "seconds"_a,
           "Choose the course for the next `seconds`. Return whether it is safe and was taken.")
      .def("outlook", &ebb::SiteController::outlook, "settled"_a = false,
           "What a plan knows after the last step.")
      .def_prop_ro("course", &ebb::SiteController::course, nb::rv_policy::copy)
      .def("expect_traffic", &ebb::SiteController::expect_traffic, "now"_a, "minutes"_a,
           "How much work is expected in every minute from `now` on, in any unit.")
      .def("step", nb::overload_cast<ebb::Site&, const ebb::SitePower&>(&ebb::SiteController::step),
           "site"_a, "power"_a)
      .def(
          "step",
          [](ebb::SiteController& self, const ebb::Observation& serving,
             std::vector<ebb::TrainingSeen> training, const ebb::BuildingPower& building,
             const ebb::BatterySeen& battery) {
            return self.step(ebb::SiteObservation{serving, std::move(training), building, battery});
          },
          "serving"_a, "training"_a, "building"_a = ebb::BuildingPower{},
          "battery"_a = ebb::BatterySeen{},
          "Say how the servers and training jobs should run from now on.")
      .def("save", &ebb::SiteController::save,
           "Everything the controller remembers, so that another one can carry on.")
      .def("restore", &ebb::SiteController::restore, "saved"_a, "shift"_a)
      .def_prop_ro("phase", &ebb::SiteController::phase)
      .def_prop_ro("target_watts", &ebb::SiteController::target_watts)
      .def_prop_ro("shortfall_watts", &ebb::SiteController::shortfall_watts)
      .def_prop_ro("waiting_gpus", &ebb::SiteController::waiting_gpus,
                   "GPUs that the flexible requests that wait now would have kept busy.")
      .def_prop_ro("training_level", &ebb::SiteController::training_level)
      .def_prop_ro("deepest_training_level", &ebb::SiteController::deepest_training_level)
      .def_prop_ro("serving", &ebb::SiteController::serving, nb::rv_policy::reference_internal);

  bind_network(m);
  bind_group(m);
}
