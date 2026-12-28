// The functions with which the browser demo shows the power network around a data center.
#include <emscripten/emscripten.h>

#include <cstddef>
#include <optional>
#include <utility>
#include <vector>

#include "ebb/network.hpp"

namespace {

std::optional<ebb::Network> network;
std::vector<double> given;  // Megawatts that the generators are told to give.

}  // namespace

extern "C" {

// Reads four numbers for each bus, seven for each branch and six for each generator, in the order
// of web/data/grid.json.
EMSCRIPTEN_KEEPALIVE void ebb_grid_load(const double* in, int buses, int branches, int generators,
                                        double base_mva, int reference) {
  ebb::NetworkConfig config;
  config.base_mva = base_mva;
  config.reference = static_cast<std::size_t>(reference);
  for (int i = 0; i < buses; ++i, in += 4) config.buses.push_back({in[0], in[1], in[2], in[3]});
  for (int i = 0; i < branches; ++i, in += 7) {
    config.branches.push_back({static_cast<std::size_t>(in[0]), static_cast<std::size_t>(in[1]),
                               in[2], in[3], in[4], in[5], in[6]});
  }
  given.clear();
  for (int i = 0; i < generators; ++i, in += 6) {
    config.generators.push_back({static_cast<std::size_t>(in[0]), in[1], in[4], in[5], in[3]});
    given.push_back(in[2]);
  }
  network.emplace(std::move(config));
}

EMSCRIPTEN_KEEPALIVE void ebb_grid_demand(int bus, double megawatts, double megavars) {
  network->set_demand(static_cast<std::size_t>(bus), megawatts, megavars);
}

EMSCRIPTEN_KEEPALIVE void ebb_grid_set_in_service(int branch, bool in_service) {
  network->set_in_service(static_cast<std::size_t>(branch), in_service);
}

// Writes two numbers for each branch: the share of its limit that it carries, and the megawatts
// that flow into its first end. False if there is no solution.
EMSCRIPTEN_KEEPALIVE bool ebb_grid_flow(double* out) {
  const ebb::PowerFlow flow = network->flow(given);
  const std::vector<ebb::Branch>& branches = network->config().branches;
  for (std::size_t i = 0; i < branches.size(); ++i) {
    *out++ = flow.mva[i] / branches[i].limit;
    *out++ = flow.megawatts[i];
  }
  return flow.solved;
}

}  // extern "C"
