// Several data centers that move work between each other, for Python.
#include <nanobind/nanobind.h>
#include <nanobind/stl/array.h>
#include <nanobind/stl/shared_ptr.h>
#include <nanobind/stl/vector.h>

#include <cstddef>
#include <cstdint>
#include <memory>
#include <stdexcept>
#include <utility>
#include <vector>

#include "ebb/group.hpp"

namespace nb = nanobind;
using namespace nb::literals;

namespace {

std::size_t checked(const ebb::Group& group, std::size_t i) {
  if (i >= group.size()) throw std::out_of_range("group: there is no such site");
  return i;
}

}  // namespace

void bind_group(nb::module_& m) {
  nb::class_<ebb::SharingConfig>(m, "SharingConfig")
      .def(nb::init<>())
      .def_rw("most_away", &ebb::SharingConfig::most_away)
      .def_rw("way_seconds", &ebb::SharingConfig::way_seconds)
      .def_rw("slowdown", &ebb::SharingConfig::slowdown);

  nb::class_<ebb::GroupSite>(m, "GroupSite", "One of several data centers.")
      .def(
          "__init__",
          [](ebb::GroupSite* self, const ebb::SiteConfig& config, std::int64_t start,
             double most_watts) { new (self) ebb::GroupSite{config, start, most_watts}; },
          "config"_a, "start"_a, "most_watts"_a = 0.0);

  nb::class_<ebb::Group>(m, "Group", "Several data centers that move work between each other.")
      .def(
          "__init__",
          [](ebb::Group* self, const std::vector<ebb::GroupSite>& sites,
             std::shared_ptr<ebb::Replay> replay, const ebb::SiteControllerConfig& controller,
             const ebb::SharingConfig& sharing) {
            new (self) ebb::Group(sites, std::move(replay), controller, sharing);
          },
          "sites"_a, "replay"_a, "controller"_a, "sharing"_a)
      .def(
          "twin", [](const ebb::Group& group) { return ebb::Group(group); },
          "Return a copy that will receive exactly the same requests.")
      .def("share_work", &ebb::Group::share_work, "on"_a)
      .def("second", &ebb::Group::second, nb::call_guard<nb::gil_scoped_release>(),
           nb::rv_policy::copy, "Run all sites for one second and return the power of each.")
      .def("__len__", &ebb::Group::size)
      .def(
          "site",
          [](ebb::Group& group, std::size_t i) -> ebb::Site& {
            return group.site(checked(group, i));
          },
          "i"_a, nb::rv_policy::reference_internal)
      .def(
          "controller",
          [](ebb::Group& group, std::size_t i) -> ebb::SiteController& {
            return group.controller(checked(group, i));
          },
          "i"_a, nb::rv_policy::reference_internal)
      .def_prop_ro("shares", [](const ebb::Group& group) { return group.shares(); })
      .def_prop_ro("moved", &ebb::Group::moved);
}
