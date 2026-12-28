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
#include "ebb/market.hpp"

namespace nb = nanobind;
using namespace nb::literals;

namespace {

std::size_t checked(const ebb::Group& group, std::size_t i) {
  if (i >= group.size()) throw std::out_of_range("group: there is no such site");
  return i;
}

}  // namespace

void bind_group(nb::module_& m) {
  nb::class_<ebb::Bid>(m, "Bid", "What a site would lose if it used no more than this.")
      .def(nb::init<double, double>(), "watts"_a, "lost"_a)
      .def_ro("watts", &ebb::Bid::watts)
      .def_ro("lost", &ebb::Bid::lost);

  nb::class_<ebb::Division>(m, "Division", "How several sites share one limit.")
      .def_ro("watts", &ebb::Division::watts)
      .def_ro("price", &ebb::Division::price)
      .def_ro("missing", &ebb::Division::missing);
  m.def("divide", &ebb::divide, "watts"_a, "sites"_a,
        "Divide a limit so that all sites together lose the least work.");
  m.def("lost_at", &ebb::lost_at, "watts"_a, "bids"_a,
        "What a site loses at this power according to its bids.");

  nb::enum_<ebb::Payment>(m, "Payment", "How the sites that supply a cut are paid.")
      .value("ONE_PRICE", ebb::Payment::kOnePrice,
             "Every watt gets the price of the most expensive one that was needed.")
      .value("HARM", ebb::Payment::kHarm,
             "Each site gets what the cut would cost the others more without it.");
  nb::class_<ebb::Clearing>(m, "Clearing", "Who supplies a cut, and what they get for it.")
      .def_ro("cut", &ebb::Clearing::cut)
      .def_ro("paid", &ebb::Clearing::paid)
      .def_ro("price", &ebb::Clearing::price)
      .def_ro("elsewhere", &ebb::Clearing::elsewhere)
      .def_ro("cost", &ebb::Clearing::cost);
  m.def("clear", &ebb::clear, "cut"_a, "offers"_a, "elsewhere_price"_a, "payment"_a,
        "Take the cheapest offers that supply a cut together.");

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
      .def("start_event", &ebb::Group::start_event, "watts"_a, "seconds"_a,
           "Ask all sites together for at most `watts`.")
      .def(
          "cut_off", [](ebb::Group& group, std::size_t i) { group.cut_off(checked(group, i)); },
          "i"_a, "From now on this site does not answer, and goes on as usual.")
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
