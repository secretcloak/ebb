#include <nanobind/nanobind.h>
#include <nanobind/ndarray.h>
#include <nanobind/stl/array.h>
#include <nanobind/stl/shared_ptr.h>
#include <nanobind/stl/string.h>
#include <nanobind/stl/vector.h>

#include <memory>
#include <span>
#include <utility>
#include <vector>

#include "ebb/random.hpp"
#include "ebb/replay.hpp"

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
}
