#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>
#include <nanobind/stl/array.h>
#include <nanobind/stl/shared_ptr.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/vector.h>

#include <memory>
#include <span>
#include <stdexcept>
#include <utility>
#include <vector>

#include "ebb/fleet.hpp"
#include "ebb/random.hpp"
#include "ebb/replay.hpp"
#include "ebb/server.hpp"

namespace nb = nanobind;
using namespace nb::literals;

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
          nb::rv_policy::move);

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

  nb::class_<ebb::Histogram>(m, "Histogram", "Percentiles of a stream of durations.")
      .def_prop_ro("count", &ebb::Histogram::count)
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
      .def_prop_ro("unfinished", &ebb::Fleet::unfinished);
}
