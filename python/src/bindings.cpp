#include <nanobind/nanobind.h>

#include "ebb/random.hpp"

namespace nb = nanobind;
using namespace nb::literals;

NB_MODULE(_engine, m) {
  m.doc() = "The Ebb engine: the same C++ code that runs in the browser demo.";
  m.attr("__version__") = EBB_VERSION;
  m.def("mix64", &ebb::mix64, "value"_a, "Mix a value into a well-spread 64-bit hash.");
}
