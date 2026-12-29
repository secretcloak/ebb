# A benchmark for data centers that help the grid

Several teams have published controllers that let AI data centers use less power for a while. Each was measured on
its own machines, with its own traffic, and each reports something else. **Ebb Bench** is a common test: the same
sites, the same requests, the same emergencies and the same rules for everyone. It needs no GPU, and a controller
can be written in any language.

Everything here is a simulation. [The assumptions](assumptions.md) say how close it is to real servers.

## Results

### Contest 1: keep the limit

<!-- cuts -->
| Controller | Score | Limits kept | Urgent requests | Rebound | Work postponed |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ebb, planner with agreed slowdowns | 78.2 | 54 of 54 | 1.10 x | 1.00 x | 12,013 GPU-hours |
| Ebb, planner | 59.4 | 54 of 54 | 1.02 x | 1.00 x | 19,343 GPU-hours |
| PowerSlider style | 55.6 | 51 of 54 | 1.13 x | 1.00 x | 23,165 GPU-hours |
| Ebb, simple controller | 51.8 | 54 of 54 | 1.04 x | 1.00 x | 23,064 GPU-hours |
| Emerald AI style | 48.7 | 45 of 54 | 1.02 x | 1.00 x | 20,441 GPU-hours |
| Same cap for everyone | 47.2 | 38 of 54 | 3.35 x | 1.00 x | 14,998 GPU-hours |
| POLCA style | 23.9 | 33 of 54 | 3.48 x | 1.00 x | 17,078 GPU-hours |
| Stop everything that can wait | 0.0 | 26 of 54 | 0.96 x | 1.28 x | 38,644 GPU-hours |
| Do nothing | 0.0 | 0 of 54 | 1.00 x | 1.00 x | 0 GPU-hours |
<!-- end of cuts -->

Urgent requests: how much longer the slowest 1% took in the worst event. Rebound: the highest minute after the worst
event, against the highest without it.

### Contest 2: promise as much as you can keep

<!-- promises -->
| Forecaster | Score | Promises kept | Promised, of what was possible |
| --- | ---: | ---: | ---: |
| Ebb, with a margin from past errors | 84.2 | 96.1% | 84.2% |
| The forecast alone | 0.0 | 89.4% | 89.8% |
| Same time yesterday | 0.0 | 49.8% | 100.4% |
<!-- end of promises -->

"With agreed slowdowns" means that users have [accepted somewhat slower
answers](planning.md#if-users-agree-to-slower-answers) during a grid event. The rows in the style of others are our versions of
published ideas and not their authors' programs. [This page](rivals.md) says what was kept and what is missing, and
where they beat Ebb. Two rows are only there to compare with: one stops all work that can wait, and one ignores the
grid. A row can be reproduced with one command, which is
[below](#reproduce-a-result).

## Contest 1: keep the limit

A data center runs as usual. Then the grid says: from now on, stay below this level for one hour. The controller
sees only what an operator could measure, once in every simulated second.

**The sites.** All of them answer the same recorded traffic with 1,000 GPUs, and have a building that needs cooling.

| Site | What it has | Cuts |
| --- | --- | --- |
| `answers` | 1,000 GPUs that answer requests | 5%, 10%, 15% |
| `trains` | the same, and 1,024 GPUs that train models in two jobs | 15%, 30%, 45% |
| `battery` | the same as `trains`, and a battery of 250 kW for 15 minutes | 15%, 30%, 45% |

**The events.** Every cut is called at five moments of the recorded days, which makes 45 events. Nine more
have a surprise: a tenth of the servers break after 20 minutes, or the grid asks for a tenth more after 20 minutes,
or one training job does nothing that it is told.

**The score** of an event is 0 unless all of this is true:

| Rule | Limit |
| --- | --- |
| Power reaches the target | within 60 seconds |
| Average power of any five minutes after that | at or below the target |
| Slowest 1% of urgent requests | at most 1.3 times as long as without the event |
| Slowest 1% of standard requests | at most 2 times as long |
| Highest minute in the half hour after the event | at most 2% above the highest without the event |

If it is, the score is the share of the work that did not have to wait. Work is counted in GPU-hours: training that
fell behind, and answers that were not written yet. If everything that can wait has waited, the score is 0. The result is the
average of all 54 events, so a controller that keeps easy limits elegantly and breaks hard ones cannot win. No
controller can reach 100, because a cut costs some work.

## Contest 2: promise as much as you can keep

A grid operator has to know in advance how much power it can count on. For 207 moments, the program says below
which level the site will be able to stay, one hour later and for 30, 60 or 120 minutes. It sees the traffic and the
power up to that moment.

The score is the promised cut as a share of the largest cut that would have been possible, if at least 95% of the
promises could have been kept. If fewer could, the score is 0.

## Enter your own

The benchmark starts your program and talks to it over standard input and output, in lines of JSON. This is the whole
protocol:

1. The first line describes the site: its servers, the power of its GPUs, its training jobs and its battery. Answer
   with `{}`.
2. Then comes one line for every second. Answer with what you want to change, or with `{}`.

A line looks like this, with some numbers left out:

```json
{"now": 1715713200, "watts": 1405210.4,
 "event": {"watts": 1120000.0, "ends": 1715716800},
 "serving": {"watts": 480112.9, "working": 250, "asleep": 0, "held": 0,
             "totals": {"urgent": {"requests": 48211}}},
 "training": [{"watts": 402100.0, "listens": true}, {"watts": 401800.0, "listens": true}],
 "building": {"losses": 61200.0, "cooling": 59997.5},
 "battery": {"energy": 2.25e8, "power": 0}}
```

And this is an answer with everything that a controller can do:

```json
{"serving": {"pooled": true, "urgent_servers": 90, "standard_servers": 60, "flexible_servers": 20,
             "sleeping_servers": 60, "urgent_clock": 1, "standard_clock": 0.8, "flexible_clock": 0.6,
             "draining_clock": 1, "flexible_per_second": 3.5},
 "training": [{"cap": 450, "pause": false}, {"cap": 700, "pause": true}],
 "warmer_kelvin": 2,
 "battery": {"cover_above": 1115000, "charge_below": 0}}
```

| Order | What it does |
| --- | --- |
| `pooled` | Gives every kind of request its own servers. The four counts of servers belong to it. If it is false, every server takes any request. |
| `..._clock` | The speed of the GPUs, from 0.4 to 1. `draining_clock` is for servers that finish their last requests before they sleep. |
| `flexible_per_second` | How many flexible requests may start in a second. The rest waits. -1 lets all of them start. |
| `training` | For each job, the power limit of a GPU in watts, and whether the job is paused. |
| `warmer_kelvin` | How much warmer the cooling water may get. |
| `cover_above` | The battery covers what the site needs above this level. `null` switches it off. |
| `charge_below` | The battery charges as long as the site stays below this level. |

Whatever an answer leaves out stays as it is. Orders before the event are not carried out, so that every controller
starts from the same normal day. In the half hour after it, they are. An order that is not possible, or a program that ends, counts as a broken promise.
The program is started afresh for every event.

[`benchmark/examples/first.js`](../benchmark/examples/first.js) is a complete controller in 50 lines. Try it, and then
yours:

```sh
pip install -e .
ebb bench cuts --quick -- node benchmark/examples/first.js      # six events, about a minute
ebb bench cuts --name "Yours" --output benchmark/results/cuts/yours.json -- ./your-controller
```

The second contest sends one line for each question, with `now`, `start`, `seconds`, `confidence` and the record so
far. The answer is `{"watts": 415000}`, or `{"watts": null}` if you would rather promise nothing.

**To be in the tables**, open a pull request with the file of results and a link to the source of your controller. We
run it again and get the same numbers, because the simulation is the same bit by bit on every machine.

**Fair play.** The recorded traffic is public, so a program could look up what comes next. Entries must not use the
recording, other than what the benchmark tells them. That is also why the source has to be open.

## Reproduce a result

```sh
ebb bench cuts ebb:planner          # or agreed, simple, powerslider, tiers, uniform, polca, everything, nothing
ebb bench promises ebb:ebb          # or ebb:forecast, ebb:yesterday
```

## What it does not show

- Ebb's authors chose the events and the rules. The hours were not used to develop Ebb, but the sites are the ones
  that it was built for. If you think that a rule is unfair, open an issue.
- The score does not see how much slower answers become, as long as they stay within the rules. The column with urgent
  requests does.
- The servers, models and power curves are those of one kind of GPU. A controller that does well here still has to be
  tested on real machines.
- A new version of the events or of the rules gets a new number, and old results are not compared with new ones. This
  is version 1.
