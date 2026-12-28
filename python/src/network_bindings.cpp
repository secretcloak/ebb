// The power network, for Python.
#include <nanobind/nanobind.h>
#include <nanobind/stl/vector.h>

#include <cstddef>

#include "ebb/network.hpp"

namespace nb = nanobind;
using namespace nb::literals;

void bind_network(nb::module_& m) {
  nb::class_<ebb::Bus>(m, "Bus")
      .def(
          "__init__",
          [](ebb::Bus* self, double megawatts, double megavars, double shunt_megawatts,
             double shunt_megavars) {
            new (self) ebb::Bus{megawatts, megavars, shunt_megawatts, shunt_megavars};
          },
          "megawatts"_a = 0.0, "megavars"_a = 0.0, "shunt_megawatts"_a = 0.0,
          "shunt_megavars"_a = 0.0)
      .def_ro("megawatts", &ebb::Bus::megawatts)
      .def_ro("megavars", &ebb::Bus::megavars);

  nb::class_<ebb::Branch>(m, "Branch", "A line or a transformer.")
      .def(
          "__init__",
          [](ebb::Branch* self, std::size_t from, std::size_t to, double r, double x, double b,
             double ratio,
             double limit) { new (self) ebb::Branch{from, to, r, x, b, ratio, limit}; },
          "start"_a, "end"_a, "r"_a, "x"_a, "b"_a = 0.0, "ratio"_a = 1.0, "limit"_a = 0.0)
      .def_ro("start", &ebb::Branch::from)
      .def_ro("end", &ebb::Branch::to)
      .def_ro("limit", &ebb::Branch::limit);

  nb::class_<ebb::Generator>(m, "Generator")
      .def(
          "__init__",
          [](ebb::Generator* self, std::size_t bus, double voltage, double most,
             double most_megavars, double least_megavars) {
            new (self) ebb::Generator{bus, voltage, most_megavars, least_megavars, most};
          },
          "bus"_a, "voltage"_a, "most"_a, "most_megavars"_a = 1e9, "least_megavars"_a = -1e9)
      .def_ro("bus", &ebb::Generator::bus)
      .def_ro("most", &ebb::Generator::most);

  nb::class_<ebb::NetworkConfig>(m, "NetworkConfig")
      .def(nb::init<>())
      .def_rw("base_mva", &ebb::NetworkConfig::base_mva)
      .def_rw("reference", &ebb::NetworkConfig::reference)
      .def_rw("buses", &ebb::NetworkConfig::buses)
      .def_rw("branches", &ebb::NetworkConfig::branches)
      .def_rw("generators", &ebb::NetworkConfig::generators);

  nb::class_<ebb::PowerFlow>(m, "PowerFlow")
      .def_ro("solved", &ebb::PowerFlow::solved)
      .def_ro("rounds", &ebb::PowerFlow::rounds)
      .def_ro("voltage", &ebb::PowerFlow::voltage)
      .def_ro("angle", &ebb::PowerFlow::angle)
      .def_ro("megawatts", &ebb::PowerFlow::megawatts)
      .def_ro("mva", &ebb::PowerFlow::mva)
      .def_ro("generation", &ebb::PowerFlow::generation)
      .def_ro("losses", &ebb::PowerFlow::losses);

  nb::class_<ebb::Network>(m, "Network", "Where power flows between substations.")
      .def(nb::init<ebb::NetworkConfig>(), "config"_a)
      .def("set_in_service", &ebb::Network::set_in_service, "branch"_a, "in_service"_a)
      .def("in_service", &ebb::Network::in_service, "branch"_a)
      .def("set_demand", &ebb::Network::set_demand, "bus"_a, "megawatts"_a, "megavars"_a)
      .def("flow", &ebb::Network::flow, "generation"_a, nb::call_guard<nb::gil_scoped_release>())
      .def("sensitivity", &ebb::Network::sensitivity, "bus"_a, "shares"_a,
           "What one more megawatt at a bus adds to every branch.")
      .def("outage_shares", &ebb::Network::outage_shares, "out"_a,
           "The share of its power that every other branch gets if this one fails.");
}
