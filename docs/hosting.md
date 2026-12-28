# Why a promise is worth something to the grid

New data centers wait years for a connection because the power lines around them are full. Mostly they are not
full with power, but with room: grid operators run every line so that **any other one may fail at any moment**
without overloading it. That room is needed for a few hours in a year, if at all.

A data center that gives up power when a line fails needs less of it. This page measures how much less, on a [test
network of central Illinois](network.md), and then lets every line fail to see if it works. **All of this is
simulated**, and the network is synthetic.

[![The live map: a failed line, an overloaded one next to it, and the data center](grid-map.png)](https://secretcloak.github.io/ebb/#outside)

You can [break the lines yourself](https://secretcloak.github.io/ebb/#outside).

## How large may a data center be?

For each of the 111 substations, Ebb looks for the largest data center that can be connected there. It may choose
what every power plant gives, as grid operators do. Then any single line, transformer or cable may fail, and no
other one may carry more than its limit. That is done for the hour of the year with the highest demand and for an
ordinary one, and the smaller size counts.

| Can cut its power by | Typical size | All places added up | Places with 10% more or better |
| ---: | ---: | ---: | ---: |
| nothing | 153 MW | 20,700 MW | |
| 10% | 161 MW | 22,000 MW | 31 of 111 |
| 20% | 168 MW | 22,900 MW | 47 of 111 |
| 30% | **170 MW** | 23,600 MW | 47 of 111 |

The typical size is the one in the middle of all places.

- **It depends on the place.** With a cut of up to 30%, 39 of the 111 places can take a data center that is at least
  20% larger, and 18 at least 30%. The best is Tremont, with 166 MW instead of 116 MW.
- **That is the most there can be.** If the grid could carry a certain power after a failure, a data center that
  gives up 30% can be 1 / 0.7 times as large, or 43% larger. Tremont gets all of it.
- **At 17 places it hardly helps**, less than 2%. There the voltage is the limit, and not a line. It falls in the
  same moment in which the line fails, and a cut that comes seconds later is too late for that.
- **These sizes are a lower bound.** The plan is made for the lines, and the voltage is only checked afterwards. At
  two of the 111 places the result for a small cut shows that a little more would have been possible without any.

## The rules

They follow [PJM's manual](https://www.pjm.com/-/media/DotCom/documents/manuals/m03.ashx) for running the largest
power network in the US.

- **Nothing has failed:** every line is within its limit, and every voltage above 92% of the usual one.
- **A line has failed, and the cut is not there yet:** another line may carry up to 125% of its limit for that
  minute, and the voltage may fall to 90%. PJM gives its operators 15 minutes to correct an overload, and 5 above
  the highest limit, "load dump", at which a line should still last a quarter of an hour. The test network has only
  one limit for each line, so the 125% are Ebb's assumption. Some failures already pull the voltage below 90%
  without any data center. Then it may make that at most 2% worse.
- **The cut is there:** every line is within its limit again, with nothing but the cut. No power plant has to move.

Whatever the plan is, the complete equations for alternating current have the last word. A simpler model finds the
plan, and then every failure is checked with [the solver](network.md), and corrected until all of them fit.

## Every line fails once

A plan is not a proof. So this takes the hour with the highest demand, and every place where a cut of 30% makes the
data center at least a tenth larger at that hour. It gets that size, and then each line fails once. The grid operator calls 10 seconds
later. From then on the power of the data center is the one of [Ebb's simulated site](planning.md), second by
second, at three different hours of the recorded traffic.

| | Without Ebb | With Ebb |
| --- | ---: | ---: |
| Failures at 58 places | 30,102 | 30,102 |
| Another line is above its limit, and stays there | **906** | **0** |
| The highest load of a line | 125% of its limit | 125% for a moment, then below 100% |
| The longest time above a limit | until power plants have moved | **15 seconds**, 10 of them until the call |

![Load of the line from Peoria 3 to Peoria Heights after another line has failed](overload.svg)

This is the worst case at one of these places. The line from Dunlap to Bartonville fails, and the one from Peoria 3
to Peoria Heights jumps from 62% to 125% of its limit. Without Ebb it stays there until operators have found and
started other power plants.

## Repeat it

```sh
pip install -e '.[network]'
python experiments/hosting_capacity.py data/networks/illinois-200.json build/hosting-capacity.csv
python experiments/overload_events.py data/networks/illinois-200.json data/replays/azure-2024.ebbr \
    build/hosting-capacity.csv build/overload-events.csv
```

The results are in [`hosting-capacity.csv`](../data/results/hosting-capacity.csv) and
[`overload-events.csv`](../data/results/overload-events.csv).

## What it leaves out

- **One data center at a time.** Two of them share the same lines, so their sizes do not add up.
- **A site of this size is many halls.** Ebb's simulated site draws about 2 MW. A data center of 200 MW is counted
  as many identical ones that act at the same moment.
- **The steady state after a failure**, not the first seconds with their swings.
- **One failure at a time.** Real rules also look at some pairs, and at failures inside a substation.
- **A real connection needs more**, such as a study of short circuits and a contract that names the penalty for a
  broken promise.
