# A market for power cuts

When the grid needs a cut, not every data center should give the same share of its power. For one it means that a
training job runs a little slower. For another it means that people wait. So Ebb lets them bid:

1. Each site offers what it wants to be paid for each level of power. Ebb works that out from
   [its plan](planning.md): how many hours of GPU time it would lose, times what an hour is worth there.
2. The cheapest offers win, until the cut is large enough.
3. Everybody who gives power is paid, and pays a penalty for what is missing.

**All results here are simulated**, and what a GPU hour is worth to each site is assumed.

## Does it cost less?

Six simulated sites of 1,000 GPUs or more need to give up power for an hour. They answer requests, train, or do both,
and an hour of a GPU is worth $2.50 to $6 to them. The cut is 10%, 20% or 30% of what they all use, at ten
different hours of five days. Each event was simulated twice, second by second: once with the same share for every
site, and once with the market.

| Cut | Cost with equal shares | Cost with the market | Saved | Cost of a megawatt-hour |
| ---: | ---: | ---: | ---: | ---: |
| 10% | $795 | $615 | 23% | $570 |
| 20% | $3,787 | $3,068 | 19% | $1,423 |
| 30% | $10,352 | $7,982 | 23% | $2,468 |

- **The market was cheaper in all 30 events.** Cost is the GPU time that was lost, and not what the grid pays.
- **It also kept more promises:** 180 of 180, against 175 of 180 with equal shares. A site that cannot give 30% does
  not offer it.
- For a cut of 30%, the site that trains a lot at the lowest value gives up half of its power. The one that only
  answers requests gives 12%.
- The slowest 1% of urgent requests took 8% longer at most.

**Is that worth it?** From the middle of 2028, PJM pays a customer who is ready to help
[$325 per megawatt and day](https://www.utilitydive.com/news/pjm-capacity-prices-hit-price-cap-reserve-shortfall/825282/),
or about $118,600 a year. That would pay for 83 hours of the 20% cut each year, or 48 hours of the 30% cut. This
counts lost GPU time only. A real site has other costs too, and PJM has its own rules on how much of a promise it
counts.

## Does lying pay?

There are two common ways to pay the winners:

- **One price for all:** everybody gets the price of the most expensive watt that was needed. Most power markets work
  like this.
- **Pay for the harm:** a site gets what the cut would have cost the grid more without it. This is the rule of
  Vickrey, Clarke and Groves.

Each site tried eleven strategies in the same 30 events, from asking for a quarter of its real cost up to five times
as much. The table shows the best one for each site and cut, against asking for the real cost:

| Who | One price | Paid for the harm |
| --- | ---: | ---: |
| Any of the other five sites | earns up to 30% more | **gains nothing** |
| The site with the most to offer | up to 46% more | **gains nothing** |
| Two sites that agree on it | up to 118% more | up to 60% more |

If a site is paid for the harm, the best it can do is to say what the cut really costs it. That is what the theory
says, and here no lie gained even 0.1%. But it has a price: the grid pays 20% to 29% more than with one price, if
all are honest. And it does not help against two sites that agree with each other.

## What should a broken promise cost?

A site gets money for every kilowatt that it promises, and pays a penalty for every one that is missing in the end.
What does it promise if it only wants to earn the most? Every hour a site of 1,000 GPUs looks at how good
[its forecasts](promises.md) were so far, and picks the promise that would have earned the most:

![Share of promises that are kept, for different penalties](penalties.svg)

| Penalty for each missing kilowatt | It promises | Is there, on average | Promises kept |
| ---: | ---: | ---: | ---: |
| up to 1 times the pay | 246 kW | 77% | 3% |
| 2 times | 195 kW | 96% | 43% |
| 5 times | 181 kW | 99% | 74% |
| 10 times | 175 kW | almost 100% | 91% |
| 20 times | 166 kW | almost 100% | 99% |

- **If a missing kilowatt costs no more than a promised one brings, the best thing is to promise everything** that a
  test has ever shown, and to miss it nearly every time.
- **For promises that are kept 95 times out of 100, the penalty has to be 20 times the pay.** In general it is one
  divided by the probability of missing that is allowed. That is the old problem of the newsvendor, who orders
  papers in the morning without knowing how many people will come.

This is not only theory. PJM runs the largest power market in the US, and pays customers who promise to use less in
an emergency. In tests they delivered 103% of what they had promised. In the real events of summer 2025 it was
[67%](https://www.pjm.com/pjmfiles/directory/etariff/FercOrders/8851/20260626-er26-2319-000.pdf). Many of these
events did not cost them any penalty. New rules start in 2028. By the figures of PJM's [market
monitor](https://www.pjm.com/-/media/DotCom/committees-groups/committees/mrc/2026/20260422/20260422-item-01b---imm-dr-penalty---presentation.pdf),
someone who delivers nothing at all in such an event will then lose 12% of their pay. Other things matter too, such
as how the promise is measured. But in the table above that is far up in the first row.

## Repeat it

```sh
python experiments/market_events.py data/replays/azure-2024.ebbr build/market-offers.csv \
    build/market-events.csv build/market-lies.csv
python experiments/penalties.py data/replays/azure-2024.ebbr data/twin/deepest-cut.csv build/penalties.csv
```

The market is in [`market.hpp`](../engine/include/ebb/market.hpp), and what a site does there in
[`market.py`](../python/ebb/market.py).

## What it leaves out

- **Six sites are few.** With more of them, none matters much, and asking for too much pays less.
- **One hour at a time.** A real market also pays for being ready all year. Then a site does not know how often it
  will be asked.
- **Where a site is.** Only a cut behind the full [power line](network.md) helps it.
- **The forecast of the cost.** Sites offered 16% to 61% more than the hour cost them in the end, because a plan has to
  leave room for surprises.
