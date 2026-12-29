# Planning the whole event

An hour-long grid event can be kept in many ways. Training can run slower or stand still. Flexible requests can
wait. The battery can give power now or later. The cooling water can get warmer once. Each of these costs
something else, and what is used now is missing later.

The simple controller looks only at this moment. It goes down a fixed ladder: first training a bit slower, then
flexible requests, then the least important training job, and so on. The battery only covers the first seconds.

The planner looks at the time until the event ends, and finds the way that loses the least work:

![Power of a simulated site during the same event with both controllers](planning.svg)

Both sites have the same limit at the same hour. The planner uses the battery and the warmer water so that a
paused training job can go on earlier.

## What it changes

What an event costs is counted in GPU-hours: how far training is behind afterwards, for all of its GPUs, and how
long the waiting requests would have kept GPUs busy. 1,000 GPUs answer [recorded
requests](assumptions.md#traffic) and 1,024 more train, with [cooling and power losses](cooling.md) and a
[battery](battery.md) of 250 kW for 15 minutes. The grid asks the whole site for a cut that lasts an hour, at
ten different hours of five days. **This is simulated.**

| Cut | The simple controller | Plans ahead | Work saved |
| ---: | ---: | ---: | ---: |
| 10% | 125 GPU-hours postponed | **41** | 67% |
| 20% | 266 | **153** | 43% |
| 30% | 613 | **462** | 25% |
| 40% | 1,017 | **810** | 20% |
| 50% | 1,222 | **1,144** | 6% |

- Both controllers kept all 50 cuts, and the planner lost less work in every single one. [All 100
  events](../data/results/planning-events.csv) are in the repository.
- **Requests are not worse off.** The slowest 1% of urgent requests took at most 1.08 times as long with a plan,
  and 1.20 times with the simple controller. For standard requests it was 1.32 and 1.96 times.
- **The deeper the cut, the less there is to choose.** For half of the power nearly everything has to stop
  anyway.
- After the event the highest minute was at most 2.0% above the highest one before. Without any event it would
  have been 1.7%, because traffic was rising. So the target of no new peak is missed by a little, with both
  controllers.

Repeat it, or try a single event:

```sh
python experiments/planning_events.py data/replays/azure-2024.ebbr build/planning-events.csv
ebb event --building --training 2 --battery 250 --cut 30% --plan
```

## How it works

Every 30 seconds Ebb divides the rest of the event into at most 60 steps. For every step it knows what each
choice saves and costs, how the battery empties and how the water warms up. That is an optimization problem, and
Ebb solves it exactly, with [a solver of its own](../engine/include/ebb/horizon.hpp) made for this shape.

Whole jobs either run or stand still, which such a solver cannot decide. So Ebb solves the problem for each
number of paused jobs, and for each moment at which one could stop or go on again. It skips those that would
cost more than the best so far even if everything else were free, and takes the best. That takes a few
milliseconds to two tenths of a second, in the background.

- **Plans do not steer.** Between two plans, a fast controller still follows the measured power every second,
  and adjusts the speed of the GPUs until the site is exactly below the limit. The plan only says what to use
  for it.
- **What it loses is measured in the same unit.** A slower GPU loses a little time for each watt, a paused job
  loses all of its time, and a waiting request will need its GPU time later. Slowing requests that somebody
  waits for has a price so high that it is the last resort.
- **A few waiting requests save the most.** The first tenth of the flexible requests that waits saves more than a
  third of what is possible. [A learning controller](learning.md) found that, and the planner now uses it.
- **Jobs do not flicker.** Starting a paused job again counts as a minute lost, so a job does not start for one
  minute only because there is room for it.
- **Every event starts afresh.** If a new event replaces one that is still going on, it plans again at once.

### Would a better forecast help?

Hardly. The planner expects as many requests as now. With Ebb's [forecast](forecasting.md) or even perfect
knowledge of the hour ahead, it saved at most 0.1% more on average, in 18 simulated events with an earlier version. Traffic changes
little within an hour, and a new plan comes every 30 seconds.

## If users agree to slower answers

Normally Ebb keeps answers as fast as it can and lets flexible requests wait. If users have agreed that answers may
take somewhat longer during a grid event, there is a much better way: move the requests closer together on fewer
servers, slow the GPUs a little, and switch the other servers off. A server draws much of its power even when it has
little to do, so this saves far more than slower GPUs alone. Ebb learned it from [a rival](rivals.md).

```toml
[agreed_slowdown]   # In the settings of the gateway. 1 is the default and means: not slower than now.
urgent = 1.1
standard = 1.4
flexible = 4
```

Ebb goes only as far towards these limits as the event needs. In [the benchmark](benchmark.md) these three numbers
saved 38% of the work that otherwise had to wait, and the slowest 1% of urgent requests took 1.10 times as long at worst.

## In a real data center

The gateway plans if its [settings](../examples/gateway.toml) name a training job, a building or a battery. With
AI servers alone there is nothing to plan. `plan_ahead = false`, or `gateway.planAhead` in the [Helm
chart](kubernetes.md), goes back to the simple controller.

If another copy of the gateway takes over, it carries on with the same plan.
