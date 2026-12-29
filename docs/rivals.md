# Ebb against published rivals

Others work on the same problem, and some of their ideas are better than what Ebb did at first. This page rebuilds
three published controllers and one simple rule, and runs them through [the same benchmark](benchmark.md) as Ebb: the
same sites, requests, emergencies and rules.

**These are not their programs.** We found no published code for any of the three, so each controller here was
written from a paper. Where it does badly, the reason can be our version, or a site that it was never meant for. If you wrote
one of them and see a mistake, please [open an issue](https://github.com/secretcloak/ebb/issues). Everything is
simulated.

## Results

![Score of five controllers for three sites and three sizes of cuts](rivals.svg)

The average score for each kind of event. 100 would be a cut that costs nothing, and a broken limit counts as 0. The
best score in each column is bold.

<!-- sites -->
| | answers<br>5% | answers<br>10% | answers<br>15% | trains<br>15% | trains<br>30% | trains<br>45% | battery<br>15% | battery<br>30% | battery<br>45% | surprises |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Ebb, planner with agreed slowdowns | 99 | 99 | 99 | **98** | **77** | **21** | **99** | **85** | **39** | **71** |
| Ebb, planner | 95 | 85 | 56 | 91 | 49 | 2 | 92 | 62 | 15 | 52 |
| PowerSlider style | 100 | 100 | 100 | 85 | 35 | 11 | 85 | 35 | 11 | 22 |
| Ebb, simple controller | 94 | 81 | 51 | 92 | 42 | 1 | 91 | 42 | 1 | 36 |
| Emerald AI style | 83 | 61 | 39 | 88 | 52 | 5 | 87 | 52 | 5 | 30 |
| Same cap for everyone | **100** | **100** | **100** | 92 | 13 | 0 | 92 | 13 | 0 | 0 |
| POLCA style | **100** | 0 | 0 | 79 | 0 | 0 | 79 | 0 | 0 | 0 |
| Stop everything that can wait | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
| Do nothing | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 | 0 |
<!-- end of sites -->

The whole table, with how many limits were kept, is on [the page of the benchmark](benchmark.md#results).

## What we learned

**On a site that only answers requests, PowerSlider beats Ebb's planner, and so does the simplest rule of all.** The
same cap for every GPU keeps cuts of 5% to 15% there without making anybody wait. PowerSlider does the same. Ebb's
planner lets flexible requests wait, because it protects the speed of answers at any price. It scores 95 for a cut of
5% and 56 for one of 15%.

**The price is paid by the people who wait for answers.** With the same cap for everyone, the slowest 1% of urgent
requests took up to 17% longer in those events. With PowerSlider it was 8%, and with Ebb's planner nothing. The
benchmark allows 30%, and its score does not see what happens below that. So the planner is not simply worse here. It answers
another question: what if nobody has agreed to slower answers?

**So Ebb learned from PowerSlider.** An operator can now tell it [how much slower answers may
become](planning.md#if-users-agree-to-slower-answers). With 1.1 times for urgent requests, 1.4 for standard ones and
4 for flexible ones, Ebb postpones 38% less work over the whole benchmark and comes within one point of the best for
small cuts.

**With training and deeper cuts, planning ahead wins.** For a cut of 30% on a site that trains, Ebb scores 77 and the
best rival 52. The rivals decide for the moment. Ebb decides for the whole hour: it pauses a job for some of the
time instead of all of it, and lets the cooling water get a little warmer.

**When something breaks, it helps to know the whole site.** In three events one training job ignores its orders, and
only Ebb keeps the limit in all of them. Its battery carries the first half minute, until enough servers are empty.
PowerSlider needs about a minute and a half for that. A battery is something its authors never had, so this is a
difference between the sites, and not between the ideas.

## The rivals

### PowerSlider

[Li and others](https://arxiv.org/abs/2608.21719), 2026. It knows how much each group of GPUs suffers when it runs
slower, and always takes the next watt from where it hurts least. Users agree in advance how much slower their
answers may become. If slower GPUs are not enough, it empties servers and switches them off.

| | |
| --- | --- |
| **Kept** | Three classes of requests with their agreed limits. Steps chosen by the harm for each watt. A new solution when the limit changes, new clocks every 10 seconds, and new groups of servers every 5 minutes. Emptying servers when the slowest clock is reached. A cap on every GPU as the last safety net. |
| **Adapted** | The agreed limits: 1.1 times for urgent requests, 1.4 for standard ones and 20 for flexible ones. The steps are found one after the other instead of from the equations in the paper. Training counts as best effort, which the paper does not cover. |
| **Missing** | Its best idea, which is to split reading, thinking and answering onto separate GPUs. Servers in this simulation do all of it, so this controller cannot show its full strength here. |

### Emerald AI

[Colangelo and others](https://arxiv.org/abs/2507.00909), 2025. It was tested on 256 real GPUs in Phoenix, where it cut
power by 25% for three hours. Every job belongs to a class that says how much of its speed it may lose. We rebuilt the
version that its authors found to be the best compromise: slower GPUs and pauses, with the loss shared fairly.

| | |
| --- | --- |
| **Kept** | Classes that may lose 0%, 10%, 25% or 50% of their work over three hours. Each job gives up the same share of what its class allows. A job that would have to be slower than its GPUs can go is paused. |
| **Adapted** | Urgent requests are in the class that loses nothing, and standard requests in the 10% class. One training job is in the 25% class. The other one, and flexible requests, are in the 50% class. An event here lasts one hour, so the whole loss of three hours may fall into it. |
| **Missing** | Its simulator, which predicts how each job will react. The controller here follows the meter instead. |

### POLCA

[Patel and others](https://arxiv.org/abs/2308.12908), 2024, at Microsoft. It was made for another problem: to put more
servers behind the same power line, where the limit is rarely reached. Clocks go down in steps when power passes 80%
and 89% of the limit, first for work with low priority.

| | |
| --- | --- |
| **Kept** | Both thresholds, all clock speeds, the margin before clocks go up again, and the brake that slows everything when the limit is passed. |
| **Adapted** | The clocks as shares of the fastest one, because it was measured on an older GPU. The brake waits for 20 seconds, so that the slower clocks can act first, and then holds for 40 seconds. |
| **Missing** | Nothing that we know of. But a grid event asks for a cut from the power that is used now, and POLCA expects a limit that is far above it. So it scores well for the smallest cuts here, and nothing for deeper ones. |

### The same cap for everyone

The obvious thing to do: every GPU loses the same share of its speed until the limit is kept.

### What all of them got from us

- **They see the meter of the whole site**, with its cooling. The papers steer by the power of the servers, and would
  miss the limits here because of the building.
- **They stay below the earlier peak after the event**, until nothing is held back any more. Emerald AI promises
  that too. We found nothing about it in the other two papers, and without it most of them would break the rule about
  rebound.
- **None of them uses the battery**, because none of the papers describes one. On the site `battery` they can still keep the
  limit without it.

## Repeat it

```sh
ebb bench cuts ebb:agreed        # Ebb, with agreed slowdowns
ebb bench cuts ebb:powerslider   # or ebb:tiers, ebb:polca, ebb:uniform
```

The rebuilt controllers are in [`rivals.py`](../python/ebb/bench/rivals.py), and all 54 results of each are in
[`benchmark/results`](../benchmark/results/cuts).
