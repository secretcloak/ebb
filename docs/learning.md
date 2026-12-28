# A controller that learned by itself

Ebb's [planner](planning.md) follows a model that people wrote. Could a neural network find something better by
trying? This page tells what happened. In short: **the learned controller does not beat the planner, so Ebb does
not use it. But it found a mistake in the planner, and correcting that made the planner better.**

## The rule

The plan for Ebb fixed it in advance: a learned controller stays only if it beats the planner, and it may never
break a promise.

## How it learned

It started with no knowledge and lived through more than 800,000 grid events in
[a fast, simplified copy](../experiments/learning/world.py) of the data center, thousands at once. Every minute it
chose how many training jobs stand still, how much the battery gives, how warm the cooling water may get and how
many flexible requests wait. Whatever kept GPUs from useful work counted against it. The method is
[proximal policy optimization](https://arxiv.org/abs/1707.06347), and the network has two layers of 128. The hours
of the test were kept out of the training, with two more hours on each side.

## Safety does not depend on it

A learned controller cannot explain itself, so nothing relies on it. It may only **propose**. Before Ebb follows a
proposal, the planner checks: if the site did this for a minute, could it still keep the limit until the end? If
not, the proposal is refused and the planner's own course continues. The fast controller, which compares the
measured power with the limit every second, works underneath in any case.

Two careless controllers put that to the test. One proposes anything at random. The other one always asks for the
impossible: nothing waits, and the battery gives all it has. In 18 simulated events with cuts of 20%, 35% and 50%
**the limit was kept every time**. At 20% Ebb followed every random proposal, because all of them were safe. At 50%
it refused almost nine out of ten of them, and every impossible one. [Try
it](../experiments/learning/careless.py).

## What it found

In its first test it held deep cuts with far fewer waiting requests than the planner. The reason:

![Power saved by the share of flexible requests that wait](waiting.svg)

If one in ten of the flexible requests waits, that saves more than a third of what is possible, because the others
then fit on fewer servers. The planner had taken a straight line for this. So it let all of them wait near the end
of an event, or none, where a few all the time would have been cheaper.

The planner now knows this curve. With it and what follows, it postpones 3% less work than before in the same 50
events, and 9% less for a cut of 20%.

Following the curve showed small errors that had not mattered before. The planner took the water for warmer than it
was while the chillers were still catching up, it counted on slightly warmer water than allowed, and it kept nothing
of the battery's power for sudden changes. It also started a paused job for a single minute now and then, which
loses more than it gains. All are corrected.

The learner found a hole in the check as well. In two deep cuts it emptied the battery 50 seconds too early, and
requests could not take over at once. A proposal must now leave enough energy for one more minute.

## The comparison

Both ran through the same 50 simulated events: cuts of 10% to 50% for an hour, at ten different hours that the
learner had never seen. The second learner, which knew the curve from the start as well, is the one in this table.

| Cut | Planner, work postponed | Learned | Difference |
| ---: | ---: | ---: | ---: |
| 10% | **41 GPU-hours** | 45 | +9% |
| 20% | **153** | 173 | +13% |
| 30% | **462** | 561 | +22% |
| 40% | **810** | 865 | +7% |
| 50% | **1,144** | 1,156 | +1% |

- Both kept all 50 cuts. Between 53% and 98% of the learner's proposals passed the check, depending on the cut. In
  the other minutes the planner's course continued.
- The planner was better in 46 events. The learned one was better in four cuts of 50%, by about 2%. So the plans for
  the deepest cuts are not perfect yet.
- **By the rule, Ebb ships the planner.** The learner stays in the repository as an experiment, and the door through
  which it proposed stays open: anything may propose, and nothing it proposes can break a promise.

[All events of the learner](../data/results/learned-events.csv) are in the repository. To repeat everything, with
PyTorch installed:

```sh
python experiments/learning/learn.py data/replays/azure-2024.ebbr build/learned.pt --rounds 400
python experiments/learning/compare.py data/replays/azure-2024.ebbr build/learned.pt build/learned-events.csv
python experiments/learning/careless.py data/replays/azure-2024.ebbr
```
