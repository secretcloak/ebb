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

HOSTILE

## What it found

In its first test it held deep cuts with far fewer waiting requests than the planner. The reason:

![Power saved by the share of flexible requests that wait](waiting.svg)

If one in ten of the flexible requests waits, that saves more than a third of what is possible, because the others
then fit on fewer servers. The planner had taken a straight line for this. So it let all of them wait near the end
of an event, or none, where a few all the time would have been cheaper.

The planner now knows this curve. That also showed three small errors that had not mattered before: it took the
water for warmer than it was while the chillers were still catching up, it counted on slightly warmer water than
allowed, and it kept nothing of the battery's power for sudden changes. All are corrected.

It found a hole in the check as well. In two deep cuts it emptied the battery 50 seconds too early, and requests
could not take over at once. A proposal must now leave enough energy for one more minute.

## The comparison

RESULT
