# The first controller

This page explains the simple controller of stage 1 and measures it. **Everything here is simulated**:
1,000 GPUs, Azure's recorded traffic, and [assumed priority labels](assumptions.md#traffic).

## Where the power goes

A server with four H100 GPUs draws 640 W when idle with a model loaded, and jumps to about 2,000 W as
soon as it answers a single request. Answering a hundred more adds only about 500 W. So the best way
to save power is not to slow every server a little. It is to serve the same requests with fewer
servers and leave the rest idle or asleep.

Traffic on a normal day is spread evenly, because that gives the fastest answers. During an event the
controller gives some of that speed away, starting with the requests that mind least.

## How it decides

Once a second, the controller averages recent arrivals and answer lengths. From these it predicts
what each way of running the fleet would draw, and picks the gentlest one that fits the target. It
sees only what an operator could measure, never the future.

It has one dial, *effort*:

| Effort | What happens |
| --- | --- |
| 0 to 1 | Flexible requests wait in a line. |
| 0.5 to 2 | Standard requests are packed onto fewer servers, whose GPUs slow down where that saves power. They may take twice as long. |
| 1 to 3 | Urgent requests are packed too, but only until their answers are written 20% slower on average. |

Servers that are no longer needed finish their work and then sleep. A few stay awake for a sudden
rise in traffic. The controller compares its prediction with measured power and corrects the
difference slowly.

At full effort it stops. If the target is still out of reach, it says by how much instead of slowing
urgent requests further.

After the event, the waiting requests are caught up on their own tightly packed servers, only as fast
as fits below the earlier peak.

## Results

A cut counts as **kept** if power falls to the target within 60 seconds, and stays at or below it in
every five minutes from then on. The ten events per row start at different hours of five days and last
30 minutes. The slowdowns compare the slowest 1% of requests with an exact twin of the data center
that has no event. Each figure is the worst of the ten.

| Cut | Kept | Slowest to respond, if kept | Urgent slowdown | Standard slowdown | Peak afterwards, against the twin |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 15% | 10 of 10 | 29 s | 1.02x | 1.37x | +0.0% |
| 20% | 10 of 10 | 20 s | 1.10x | 1.78x | +0.0% |
| 25% | 7 of 10 | 17 s | 1.20x | 2.00x | +0.0% |
| 30% | 6 of 10 | 15 s | 1.22x | 2.00x | +0.0% |

The events that were not kept are the busy hours, when there is little idle capacity to give up. The
25% cuts show it:

| Hour | Before | Target | Highest 5 min | Reported out of reach | Urgent | Standard | Caught up after | Kept |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- |
| 4 | 527 kW | 395 kW | 390 kW | 0 kW | 1.00x | 1.22x | 6 min | yes |
| 14.5 | 542 kW | 406 kW | 401 kW | 0 kW | 1.00x | 1.22x | 12 min | yes |
| 26 | 575 kW | 431 kW | 425 kW | 0 kW | 1.00x | 1.32x | 27 min | yes |
| 38.5 | 632 kW | 474 kW | 495 kW | 9 kW | 1.20x | 1.92x | over 60 min | no |
| 53 | 560 kW | 420 kW | 414 kW | 0 kW | 1.00x | 1.24x | 20 min | yes |
| 62.5 | 648 kW | 486 kW | 499 kW | 7 kW | 1.20x | 1.96x | over 60 min | no |
| 79 | 571 kW | 428 kW | 422 kW | 0 kW | 1.00x | 1.27x | 20 min | yes |
| 88 | 646 kW | 485 kW | 482 kW | 1 kW | 1.15x | 1.96x | over 60 min | yes |
| 99.5 | 567 kW | 426 kW | 419 kW | 0 kW | 1.00x | 1.27x | 16 min | yes |
| 110 | 614 kW | 460 kW | 485 kW | 5 kW | 1.17x | 2.00x | over 60 min | no |

What this shows:

- How much can be promised depends on the hour. A fixed promise is either too timid at night or broken
  at the peak. Stage 2 forecasts it.
- The controller protects urgent requests even when that breaks the promise. Knowing beforehand which
  promises are safe is stage 2's job too.
- After a busy event the waiting work takes more than an hour to catch up.

Ten events per cut are too few to state a reliability. Stage 2 runs hundreds, on traffic that the
system has not seen.

Reproduce the tables with `python experiments/first_controller.py data/replays/azure-2024.ebbr`, or run
one event with `ebb event --cut 25% --hour 14.5`.
