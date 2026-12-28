# How Ebb decides what to promise

A promise says: *if you ask in this window, power will be at or below this level.* If it is too bold,
the grid is let down. If it is too timid, it is worth little. **All results here are simulated.**

## The method

One hour before a window starts, Ebb

1. [forecasts](forecasting.md) the traffic of the window,
2. works out the lowest power at which the fleet could still serve it, without slowing urgent answers
   by more than 20% on average,
3. raises that level by a margin learned from its own past.

The margin comes from every earlier window: what level was forecast then, and what could the fleet
really hold? Ebb takes the margin that would have covered 95% of them. This is called split conformal
prediction. It assumes nothing about the shape of the errors. Before 19 windows have passed, 95%
cannot be claimed, so Ebb promises nothing.

"What the fleet could really hold" comes from a digital twin: the simulator replays the traffic that
has just passed and holds the deepest cut that is allowed.

## Results

Promises made at every full hour of five days of real traffic, each seeing only the past:

| Window | Promises | Kept | Kept without the margin | Average cut | Share of perfect |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 30 min | 74 | 72 (97.3%) | 89% | 169 kW (29%) | 86% |
| 60 min | 73 | 71 (97.3%) | 90% | 157 kW (27%) | 83% |
| 120 min | 71 | 67 (94.4%) | 90% | 151 kW (26%) | 84% |
| 240 min | 67 | 65 (97.0%) | 82% | 134 kW (23%) | 82% |

- **Kept**: the twin could hold the promised level in every five minutes of the window.
- **Kept without the margin**: the same, if Ebb had trusted its forecast alone.
- **Share of perfect**: the promised cut, as a share of the largest cut that hindsight shows was
  possible.

The targets set before the start were 95% kept and 80% of perfect.

## What to be careful about

- **The windows overlap.** Neighbouring promises share most of their traffic, so 74 promises are far
  fewer than 74 independent tests. The true share kept could well be a few points lower or higher.
- **Two hours fell just short**, with 94.4%. That is within chance for so few windows, but it is not
  95%.
- **The method assumes that tomorrow's errors are like yesterday's.** A holiday or an outage can break
  that. A promise made on such a day may fail more often than 5% of the time.
- **This checks the level, not the event.** Here the twin holds its deepest cut all the time. Step 9
  runs the events themselves, with the controller aiming for the promised level.
- **Cuts shorter than about 15 minutes are not covered.** Servers do not go to sleep for so short a
  time, so they cannot save as much.

Reproduce it:

```sh
python experiments/deepest_cut.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv  # minutes
python experiments/promises.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv     # seconds
```
