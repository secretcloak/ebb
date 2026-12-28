# 198 grid events

This is the test that matters most for a promise: make it, get called, and see. For 198 windows of
real traffic, Ebb promised a power level an hour ahead. Then the [controller](first-controller.md) ran
the event, starting when the window started and aiming for the promised level. **All of this is
simulated.**

![Promised and measured power of the 30-minute events](promises.svg)

| Window | Events | Kept | Slowest to respond | Average cut | Share of perfect | Urgent slowdown, worst | Peak afterwards, worst |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 30 min | 73 | 69 (94.5%) | 145 s | 170 kW (29%) | 86% | 1.20x | +0.0% |
| 60 min | 73 | 71 (97.3%) | 69 s | 158 kW (27%) | 83% | 1.17x | -0.9% |
| 120 min | 35 | 34 (97.1%) | 15 s | 149 kW (25%) | 82% | 1.13x | -1.1% |
| 240 min | 17 | 17 (100.0%) | 15 s | 128 kW (21%) | 79% | 1.08x | -1.1% |
| All | 198 | 191 (96.5%) | 145 s | 158 kW (27%) | 83% | 1.20x | +0.0% |

- **Kept**: at or below the promised level within 60 seconds, and in every five minutes after that.
- **Share of perfect**: the promised cut, as a share of the largest cut that hindsight shows was
  possible.
- **Urgent slowdown**: the slowest 1% of urgent requests, against a twin of the data center that
  served the same requests without the event.
- **Peak afterwards**: the highest minute in the half hour after the event, against the higher of the
  peak before it and the twin's peak. Work that was held back has to run some time, and must not
  cause a new peak.

## Against the targets

They were set before any of this was built.

| Target | Result |
| --- | --- |
| At least 95% of promises kept | **96.5%**, but 94.5% for half-hour events |
| At least 80% of the perfect cut offered | **83%**, but 79% for four-hour events |
| Power down within 60 seconds | **195 of 198**. The other three took 69, 81 and 145 seconds |
| Slowest 1% of urgent requests at most 1.3 times slower | **1.20 times** at worst |
| No new peak afterwards | **None**. The closest came within 0.01% of the earlier peak |

## The seven that failed

Five of them began at 18:00 on Tuesday or 16:00 on Wednesday, when more work arrived than the days
before had suggested. On Wednesday, coding requests grew by 6% in an hour and a half in which they
had fallen by 8% on Monday and 18% on Tuesday. The worst event was 17 kW over a promise of 507 kW. In all seven the controller noticed
during the event and reported that it was falling short, so the grid would have known.

## Size against safety

A bolder promise is worth more and fails more often. This is the choice, over the same 147 windows of
30 and 60 minutes. Here "kept" means that the fleet could have held the level:

| Asked for | Kept | Average cut | Share of perfect |
| ---: | ---: | ---: | ---: |
| 50% | 43% | 199 kW | 103% |
| 60% | 52% | 194 kW | 100% |
| 70% | 63% | 189 kW | 97% |
| 80% | 76% | 184 kW | 95% |
| 90% | 86% | 177 kW | 91% |
| 95% | 97% | 163 kW | 84% |

Ebb asks for 95%.

## If more or less of the work is urgent

No public recording says which requests could have waited, so the shares are
[assumed](assumptions.md). These are the 30-minute events again with other shares:

| Urgent / standard / flexible, coding | The same for chat | Kept | Average cut | Urgent slowdown, worst |
| --- | --- | ---: | ---: | ---: |
| 75 / 20 / 5 | 60 / 25 / 15 | 68 of 73 (93.2%) | 116 kW (20%) | 1.20x |
| **60 / 25 / 15** | **45 / 25 / 30** | 69 of 73 (94.5%) | 170 kW (29%) | 1.20x |
| 40 / 30 / 30 | 30 / 25 / 45 | 69 of 73 (94.5%) | 236 kW (40%) | 1.20x |

The cut on offer doubles from the first row to the last. How often it is kept, and what it costs
urgent requests, hardly change, because the promise is worked out from the mix.

## What to be careful about

- **The events overlap.** Neighbouring windows share their traffic and three days hold them all, so
  198 events are far fewer than 198 independent tests. The true share kept could be some points lower.
- **It is one week of one company's traffic.** The simulated fleet, its power model and the traffic
  forecast all rest on it.
- **Requests that are held do not give up.** Real users of the flexible work might.

```sh
python experiments/grid_events.py run data/replays/azure-2024.ebbr data/twin/deepest-cut.csv data/results
python experiments/grid_events.py report data/results
python experiments/promise_chart.py data/twin/usual-power.csv data/results docs/promises.svg
```

The first takes about half an hour on four cores. For other shares of urgent work, make a copy of the
replay with `ebb replay mix`, and run `experiments/deepest_cut.py` on it first.
