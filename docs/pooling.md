# One promise for several data centers

A data center that promises a cut leaves a margin for its own bad hours. Four of them leave four margins, although
their bad hours rarely come together. So Ebb can also make one promise for all of them:

![The cut that four sites promise together and separately, for different probabilities that a site fails](pooling.svg)

## What it changes

Four sites with 1,000 GPUs each answer the same [recorded week](assumptions.md#traffic) by the clocks of New York,
California, London and Mumbai. Every hour they promise a cut for the hour after the next one, with 95%
confidence. **This is simulated.**

| A site does not answer in | Together | Separately | The whole cut was there, together | Separately |
| ---: | ---: | ---: | ---: | ---: |
| 0% of all events | **758 kW** | 655 kW | 95.1% | 100.0% |
| 1% | **660 kW** | 644 kW | 96.5% | 96.8% |
| 2% | 599 kW | **632 kW** | 96.2% | 94.3% |
| 3% | 575 kW | **592 kW** | 95.5% | 94.2% |
| 5% | **553 kW** | 192 kW | 95.6% | 100.0% |

- **Together they promise 16% more**, which is 94% of what perfect foresight would allow, against 81%. At every one
  of the 41 hours it was at least 11% more. The four separate promises kept more than anybody asked for.
- **A site that may fail changes this.** If one of four separate promises fails, three quarters of the cut are still
  there. One promise is either kept or broken, so it has to leave out more. That is why it is *smaller* between
  about 2% and 4%. Which one is better then depends on what the grid pays for.
- **At 5% separate promises are worth almost nothing**, because a site that fails that often cannot promise anything
  with 95% confidence alone. Together it can.

## One weak site

Power networks are run so that any one line may fail. Ebb can make promises by the same rule: whatever single site
is missing, the others can make up for it. Such a promise is 510 kW, and no probability has to be guessed for it.

Then 22 of these promises were carried out in the simulator, second by second, for an hour each:

| | Kept | Slowest 1% of urgent requests, at the worst site |
| --- | ---: | ---: |
| All sites answer | 11 of 11 | 1.20 times as long |
| One site does not hear of the event and goes on as usual | 11 of 11 | 1.20 times |

The promised cuts were 17% to 36% of the power of all sites. Standard requests, which may take longer, took up to
twice as long. [All promises](../data/results/pool-promises.csv) and [all
events](../data/results/pool-events.csv) are in the repository.

Repeat it, which takes about ten minutes:

```sh
python experiments/pool_events.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv \
    build/pool-promises.csv build/pool-events.csv
```

## How it works

**The promise** is made like that of [one site](promises.md), but with the forecasts and the past of all of them
added up. Failures are too rare to learn from a week, so their probability has to be given. Every past hour then
counts several times: with all sites, and without each one or two of them, each with the weight that this has.

**The limit is divided by price.** Every five minutes each site says what it would lose at twelve levels of power, in
seconds of GPU time. The site that loses the least for the next watt gives it up first. In the end the next watt
costs the same everywhere, so no other way to divide the limit would lose less. If a site uses more than its part,
or does not answer at all, the others get less, within ten seconds. The code is in
[`bids.hpp`](../engine/include/ebb/bids.hpp).

## A mistake on the way

At first the sites only counted the training that they would lose, and forgot about waiting requests. So a site
without training offered all of its power for nothing. The promises were still kept, but the work was not divided
well. A test now checks that no site offers its power for free.

## What to be careful about

- **The sites are alike.** All of them answer the same week of traffic, shifted by the hours between them. Real ones
  would differ more, which helps, but could also share a cause of trouble that this does not show.
- **41 promises are not many**, and neighbouring hours are alike. The share kept could well be a few points lower.
- **They have to count for the same grid.** Sites on four continents show the effect most clearly, but a real grid
  operator can only use those that are behind the same power lines. The method does not depend on the distance.
