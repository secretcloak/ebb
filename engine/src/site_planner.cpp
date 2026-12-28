#include "ebb/site_planner.hpp"

#include <algorithm>
#include <cmath>
#include <limits>
#include <utility>

namespace ebb {
namespace {

using horizon::Row;
using horizon::Step;

constexpr double kStepSeconds = 60;
constexpr std::size_t kMostSteps = 60;
constexpr std::size_t kMoments = 12;  // At which the number of paused jobs may change.

// The inputs of a step. Those of power are shares of the target.
enum : int {
  kCap = 0,       // Training gives this up between two limits of its GPUs: three inputs.
  kFirst = 3,     // The first tenth of the flexible requests gives this up.
  kFlexible = 4,  // The others do.
  kStandard = 5,
  kUrgent = 6,
  kBattery = 7,  // The battery gives this.
  kHeat = 8,     // The chillers take this much heat out of the water.
  kMissing = 9,  // The target is missed by this.
};

// The states: energy in the battery, in watts of the target times one step, and kelvin of water.
enum : int { kStored = 0, kWater = 1 };

constexpr std::array<double, 4> kCaps = {700, 600, 500, 400};

// Giving up power costs GPU time that would have done something useful, in tenths of a GPU for
// every 100 watts. Slowing training costs 0.3 to 0.9 of these, pausing it 1.4, and holding back
// flexible requests about 1.5 to 3, but only 0.5 to 1 for the first tenth of them. People who wait
// cost far more than any of this.
constexpr double kPerSpeed = 10;
constexpr double kStandardPrice = 10;
constexpr double kUrgentPrice = 30;
constexpr double kMissingPrice = 300;

// Among answers that cost the same, a steady one is better.
constexpr double kCurvature = 0.01;

// The battery also has to follow the power from second to second, so a plan leaves it this share
// of the target, but never more than half of what it can give.
constexpr double kSwing = 0.015;

// The first estimate of the temperature may be a little off.
constexpr double kKelvinTolerance = 0.5;

// Starting a job again costs this much of its time. Without that, jobs would start and stop with
// every small change of the traffic.
constexpr double kStartSeconds = 60;

// How long it takes until fewer requests mean less power.
constexpr double kTakeOverSeconds = 60;

// Chillers can take out a little more heat than the machines make at full load.
constexpr double kReserve = 1.1;

// The share of flexible requests that wait first, and what that saves. It is not less than for the
// others, so the cheaper ones always come first.
constexpr double kFirstShare = 0.1;

double first_saves(const ServingAhead& serving) {
  const double all = serving.watts[0] - serving.watts[1];
  return std::clamp(serving.first_tenth_saves, kFirstShare * all, all);
}

int gpus(const TrainingJobConfig& job) { return job.servers * job.hardware.gpus; }

}  // namespace

SitePlanner::SitePlanner(const SiteConfig& site) : site_(site) {
  if (site_.building) site_.building = building_of(site);
}

double SitePlanner::steady_battery(double target) const {
  if (!site_.battery) return 0;
  return std::max(site_.battery->most_watts / 2, site_.battery->most_watts - kSwing * target);
}

Steps::Steps(double ahead)
    : count(std::clamp<std::size_t>(static_cast<std::size_t>(std::ceil(ahead / kStepSeconds)), 1,
                                    kMostSteps)),
      seconds(std::max(kStepSeconds, ahead / static_cast<double>(kMostSteps))) {}

// Seconds of a GPU that the jobs lose because they stand still.
double SitePlanner::pause_cost(const Outlook& outlook, const Pauses& pauses) const {
  const std::size_t jobs = site_.training.size();
  const Steps steps(outlook.seconds);
  double lost = 0;
  for (std::size_t j = 0; j < jobs; ++j) {
    if (!outlook.training[j].listens) continue;
    const TrainingJobConfig& job = site_.training[j];
    const auto stands = [&](std::size_t paused) { return j + paused >= jobs; };
    bool before = stands(outlook.paused);
    double seconds = 0;
    for (std::size_t k = 0; k < steps.count; ++k) {
      const bool now = stands(pauses.at(k));
      if (now) seconds += steps.seconds;
      if (now && !before) seconds += job.save_seconds;
      if (!now && before) seconds += kStartSeconds;
      before = now;
    }
    lost += gpus(job) * seconds;
  }
  return lost;
}

SitePlanner::Problem SitePlanner::describe(const Outlook& outlook, const Pauses& pauses) const {
  const double unit = outlook.target;
  const Steps steps(outlook.seconds);
  const double dt = steps.seconds;
  const std::size_t jobs = site_.training.size();

  // The building in the units of the solver, or one that takes nothing.
  double each = 0;   // Watts lost for each watt of the machines.
  double fixed = 0;  // Watts that it takes whatever happens.
  double per_heat = 0;
  double full = 0;  // The heat at full load.
  double coolest = 0;
  if (site_.building) {
    const BuildingConfig& building = *site_.building;
    each = building.loss_share;
    const double losses = building.fixed_loss * building.rated_watts;
    full = building.rated_watts * (1 + each) + losses;
    fixed = outlook.building_scale * (losses + building.pump_share * building.rated_watts);
    per_heat = outlook.building_scale / building.heat_per_watt;
    coolest = std::max(0.0, outlook.cooling - outlook.building_scale * building.pump_share *
                                                  building.rated_watts) /
              per_heat;
  }
  const double lost_each = outlook.building_scale * each;
  const double own = site_.battery ? site_.battery->own_share * site_.battery->most_watts : 0;

  Problem problem;
  problem.start[kStored] = outlook.battery_joules / (unit * dt);
  problem.start[kWater] = outlook.water_kelvin;
  for (std::size_t k = 0; k < steps.count; ++k) {
    Step step;
    step.curvature.fill(kCurvature);
    step.a[kStored][kStored] = 1;
    step.a[kWater][kWater] = 1;
    const auto between = [&](int input, double highest) {
      Row low;
      low.input[input] = -1;
      step.add(low);
      Row high;
      high.input[input] = 1;
      high.limit = highest;
      step.add(high);
    };

    // What everything would draw that does not give up anything, and what it may give up.
    Row power;
    const std::array<double, 4>& serving = outlook.serving.at(k).watts;
    double machines = serving[0];
    const auto give_up = [&](int input, double watts, double price) {
      if (watts <= 1e-4 * unit) return;
      between(input, watts / unit);
      step.price[input] = price;
      power.input[input] = -(1 + lost_each);
      step.b[kWater][input] = -(1 + each);
    };
    const double first = first_saves(outlook.serving[k]);
    const double others = serving[0] - serving[1] - first;
    const double busy = kPerSpeed * 100 * outlook.serving[k].flexible_gpus;
    give_up(kFirst, first, kFirstShare * busy / first);
    give_up(kFlexible, others, (1 - kFirstShare) * busy / others);
    give_up(kStandard, serving[1] - serving[2], kStandardPrice);
    give_up(kUrgent, serving[2] - serving[3], kUrgentPrice);
    std::array<double, 3> watts{};
    std::array<double, 3> speed{};
    for (std::size_t j = 0; j < jobs; ++j) {
      const TrainingJobConfig& job = site_.training[j];
      const TrainingHardware& hardware = job.hardware;
      if (!outlook.training[j].listens) {
        machines += outlook.training[j].watts;
        continue;
      }
      if (j + pauses.at(k) >= jobs) {
        machines += job.servers * hardware.holding_watts;
        continue;
      }
      machines += job.servers * hardware.watts(hardware.full_cap);
      if (!job.can_slow) continue;
      for (std::size_t c = 0; c < watts.size(); ++c) {
        const double high = std::min(kCaps[c], hardware.full_cap);
        const double low = std::min(kCaps[c + 1], hardware.full_cap);
        watts[c] += job.servers * (hardware.watts(high) - hardware.watts(low));
        speed[c] += gpus(job) * (hardware.speed(high) - hardware.speed(low));
      }
    }
    for (std::size_t c = 0; c < watts.size(); ++c) {
      if (watts[c] <= 0) continue;
      give_up(kCap + static_cast<int>(c), watts[c], kPerSpeed * 100 * speed[c] / watts[c]);
    }

    if (k == 0) problem.machines = machines;

    if (site_.battery) {
      between(kBattery, steady_battery(unit) / unit);
      power.input[kBattery] = -1;
      step.b[kStored][kBattery] = -1;
      Row enough;
      enough.state[kStored] = -1;
      enough.input[kBattery] = 1;
      step.add(enough);
    }
    if (site_.building) {
      const BuildingConfig& building = *site_.building;
      const double stored = building.water_joules_per_kelvin * building.rated_watts;
      const double losses = building.fixed_loss * building.rated_watts;
      const double kelvin = unit * dt / stored;  // That one unit of heat does in one step.
      for (int i = 0; i < horizon::kInputs; ++i) step.b[kWater][i] *= kelvin;
      step.b[kWater][kHeat] = -kelvin;
      step.drift[kWater] = kelvin * (machines * (1 + each) + losses) / unit;
      power.input[kHeat] = per_heat;
      // Chillers need a moment to do less.
      const double after = (static_cast<double>(k) + 0.5) * dt;
      Row late;
      late.input[kHeat] = -1;
      late.limit = -std::max(0.0, coolest - full * after / building.unload_seconds) / unit;
      step.add(late);
      Row most;
      most.input[kHeat] = 1;
      most.limit = kReserve * full / unit;
      step.add(most);
      // The colder the water, the less they do. During the event it may get warmer than usual.
      const double band = building.band_kelvin * unit / full;
      Row warmest;
      warmest.state[kWater] = 1;
      warmest.input[kHeat] = -band;
      warmest.limit = building.most_warmer_kelvin;
      step.add(warmest);
      Row coldest;
      coldest.state[kWater] = -1;
      coldest.input[kHeat] = band;
      coldest.limit = kKelvinTolerance;
      step.add(coldest);
    } else {
      for (int i = 0; i < horizon::kInputs; ++i) step.b[kWater][i] = 0;
    }

    step.price[kMissing] = kMissingPrice;
    power.input[kMissing] = -1;
    Row nothing;
    nothing.input[kMissing] = -1;
    step.add(nothing);
    power.limit = (outlook.target - own - fixed - machines * (1 + lost_each)) / unit;
    step.add(power);
    problem.steps.push_back(std::move(step));
  }
  return problem;
}

double SitePlanner::least_machines(const Outlook& outlook, std::size_t paused) const {
  double watts = outlook.serving.front().watts[1];
  for (std::size_t j = 0; j < site_.training.size(); ++j) {
    const TrainingJobConfig& job = site_.training[j];
    if (!outlook.training[j].listens) {
      watts += outlook.training[j].watts;
    } else if (j + paused >= site_.training.size()) {
      watts += job.servers * job.hardware.holding_watts;
    } else {
      watts +=
          job.servers * job.hardware.watts(job.can_slow ? kCaps.back() : job.hardware.full_cap);
    }
  }
  return watts;
}

double SitePlanner::shortfall_after(const Outlook& outlook, const Course& course) const {
  const Steps steps(outlook.seconds);
  const double least = least_machines(outlook, course.paused);
  double drawn = least - course.battery_watts;
  if (site_.battery) drawn += site_.battery->own_share * site_.battery->most_watts;
  Outlook next = outlook;
  next.seconds -= steps.seconds;
  if (steps.count > 1) next.serving.erase(next.serving.begin());
  next.paused = course.paused;
  next.battery_joules =
      std::max(0.0, outlook.battery_joules - course.battery_watts * steps.seconds);
  if (site_.building) {
    const BuildingConfig& building = *site_.building;
    const double losses = building.fixed_loss * building.rated_watts;
    const double full = building.rated_watts * (1 + building.loss_share) + losses;
    const double pumps = outlook.building_scale * building.pump_share * building.rated_watts;
    const double per_heat = outlook.building_scale / building.heat_per_watt;
    const double before = std::max(0.0, outlook.cooling - pumps) / per_heat;
    const double wanted =
        std::max(0.0, full * (outlook.water_kelvin - course.warmer_kelvin) / building.band_kelvin);
    const double most = full * steps.seconds / building.unload_seconds;
    const double removed = before + std::clamp(wanted - before, -most, most);
    next.cooling = pumps + removed * per_heat;
    drawn += next.cooling + outlook.building_scale * (building.loss_share * least + losses);
    // The limit does not let the machines draw more than this, whatever the course says.
    const double allowed =
        least + (outlook.target - drawn) / (1 + outlook.building_scale * building.loss_share);
    const double machines = std::max(least, std::min(course.machines, allowed));
    const double heat = machines * (1 + building.loss_share) + losses;
    next.water_kelvin += (heat - removed) * steps.seconds /
                         (building.water_joules_per_kelvin * building.rated_watts);
  }
  // If the battery gives out, answers that are being written keep their servers busy for a while,
  // so requests cannot take over at once. It has to last until they could, or until the end.
  const double needed =
      course.battery_watts * std::min(steps.seconds + kTakeOverSeconds, outlook.seconds);
  if (outlook.battery_joules < needed) {
    drawn = std::max(drawn, outlook.target) + (needed - outlook.battery_joules) / kTakeOverSeconds;
  }
  const double now = std::max(0.0, drawn - outlook.target);
  return steps.count < 2 ? now : std::max(now, plan(next).shortfall);
}

Course SitePlanner::plan(const Outlook& outlook) const {
  const std::size_t jobs = site_.training.size();
  const std::size_t steps = Steps(outlook.seconds).count;
  const double dt = Steps(outlook.seconds).seconds;
  // One unit of cost is this much time of a GPU.
  const double worth = outlook.target * dt / (100 * kPerSpeed);

  Course best;
  double lowest = std::numeric_limits<double>::infinity();
  const auto consider = [&](const Pauses& pauses) {
    const double before = pause_cost(outlook, pauses) / worth;
    if (before >= lowest) return;  // Even without anything else it would cost more.
    ++best.tried;
    const Problem problem = describe(outlook, pauses);
    const horizon::Solution found = horizon::solve(problem.start, problem.steps);
    if (!found.solved || before + found.cost >= lowest) return;
    lowest = before + found.cost;
    const horizon::Input& now = found.inputs[0];
    const Step& step = problem.steps[0];
    const auto share = [&](int input, double watts) {
      return step.price[input] > 0 ? std::clamp(now[input] * outlook.target / watts, 0.0, 1.0)
                                   : 0.0;
    };
    const std::array<double, 4>& serving = outlook.serving[0].watts;
    const double first = first_saves(outlook.serving[0]);
    best.found = true;
    best.paused = pauses.at(0);
    best.serving_effort = kFirstShare * share(kFirst, first) +
                          (1 - kFirstShare) * share(kFlexible, serving[0] - serving[1] - first) +
                          share(kStandard, serving[1] - serving[2]) +
                          share(kUrgent, serving[2] - serving[3]);
    best.battery_watts = site_.battery ? std::max(0.0, now[kBattery]) * outlook.target : 0;
    best.machines = problem.machines;
    for (int i = kCap; i <= kUrgent; ++i) best.machines -= std::max(0.0, now[i]) * outlook.target;
    best.warmer_kelvin = 0;
    if (site_.building) {
      const BuildingConfig& building = *site_.building;
      const double full = building.rated_watts * (1 + building.loss_share + building.fixed_loss);
      best.warmer_kelvin = std::clamp(
          outlook.water_kelvin - building.band_kelvin * now[kHeat] * outlook.target / full, 0.0,
          building.most_warmer_kelvin);
    }
    best.shortfall = 0;
    double slowed = 0;
    double waiting = 0;
    for (std::size_t k = 0; k < steps; ++k) {
      best.shortfall = std::max(best.shortfall, found.inputs[k][kMissing] * outlook.target);
      for (int c = kCap; c < kFirst; ++c) {
        slowed += problem.steps[k].price[c] * found.inputs[k][c];
      }
      for (int i = kFirst; i <= kUrgent; ++i) {
        waiting += problem.steps[k].price[i] * found.inputs[k][i];
      }
    }
    best.lost = (before + slowed) * worth;
    best.postponed = best.lost + waiting * worth;
  };

  // First the same number all the time, and then a change around the best of those.
  std::size_t around = outlook.paused;
  consider({around, around, steps});
  for (std::size_t paused = 0; paused <= jobs; ++paused) {
    const double before = lowest;
    if (paused != outlook.paused) consider({paused, paused, steps});
    if (lowest < before) around = paused;
  }
  const std::size_t fewest = around == 0 ? 0 : around - 1;
  const std::size_t most = std::min(jobs, around + 1);
  for (std::size_t i = 1; i < kMoments; ++i) {
    const std::size_t change = i * steps / kMoments;
    if (change == 0 || change == (i - 1) * steps / kMoments) continue;
    for (std::size_t first = fewest; first <= most; ++first) {
      for (std::size_t then = fewest; then <= most; ++then) {
        if (first != then) consider({first, then, change});
      }
    }
  }
  return best;
}

}  // namespace ebb
