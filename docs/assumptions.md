# What is measured and what is assumed

Ebb's results are only as good as what goes into them. This page separates the two.

## Traffic

**Recorded.** Arrival times and request sizes come from Azure's public traces of its AI service in
May 2024. `data/replays/azure-2024.ebbr` holds 44 million of those requests in 0.9 MB, by keeping the
request count of every ten-second bin and 512 real request sizes for every hour. Over the five days
that both services cover, playing it back at recorded volume gives:

| | Code, recorded | Code, replayed | Chat, recorded | Chat, replayed |
| --- | ---: | ---: | ---: | ---: |
| Requests | 13,343,770 | 13,343,770 | 20,723,362 | 20,723,362 |
| 99th percentile prompt, tokens | 7,685 | 7,685 | 6,657 | 6,706 |
| 99th percentile answer, tokens | 269 | 271 | 697 | 694 |
| Largest error in one hour's prompt tokens | | 1.3% | | 0.8% |
| Largest error in one hour's answer tokens | | 6.7% | | 1.1% |
| Requests in the busiest 10 s | 1,100 | 1,100 | 921 | 921 |
| Requests in the busiest 1 s | 146 | 135 | 176 | 116 |

The last row is the price of the small file: bursts shorter than ten seconds are smoothed. Rerun
the check with `python experiments/replay_fidelity.py data/replays/azure-2024.ebbr`.

**Assumed: volume.** The recorded volume is too small for a large fleet, so playback multiplies it.
Every recorded rise and fall keeps its relative size. Real traffic from more users would be
smoother, so this makes Ebb's job harder, not easier.

**Assumed: priority labels.** No public trace says which requests could have waited. Ebb labels
requests at random, in these shares:

| Service | Urgent | Standard | Flexible |
| --- | ---: | ---: | ---: |
| Code | 60% | 25% | 15% |
| Chat | 45% | 25% | 30% |

*Urgent* means someone is waiting. *Standard* may run slower during a grid event. *Flexible* may
wait until the event is over, like summaries, evaluations and other batch work. The size of a power
cut depends directly on these shares, so any result that uses them has to be read together with
them.

## Speed and power of a server

The simulated unit is one server with four NVIDIA H100 SXM GPUs that share one copy of a
70-billion-parameter model. All its numbers are in
[`hardware.hpp`](../engine/include/ebb/hardware.hpp).

**Measured.** [Vercellino and others](https://arxiv.org/abs/2604.07345) (2026, CC BY 4.0) measured such
a server running Llama 3 70B. The points in [`data/measurements`](../data/measurements) were read
from that paper's vector figures 9, 11 and 12, so they are exact to about the width of a line.
Speed was fitted to these runs. Power was fitted only to the *offline* runs, where all prompts are
sent at once. The *online* runs, where prompts arrive over time, then test the power model on
something it has not seen:

| Simulated against measured | Settings | Average error | Worst error |
| --- | ---: | ---: | ---: |
| Power, offline (fitted) | 40 | 0.8% | 2.5% |
| **Power, online (not fitted)** | 57 | **4.6%** | **8.6%** |
| Throughput, online (partly fitted) | 114 | 6.0% | 14.1% |
| Average response time, online (partly fitted) | 114 | 10.0% | 22.8% |

A second check uses different software from a different source: the throughput that NVIDIA
[published](https://github.com/NVIDIA/TensorRT-LLM/blob/v0.20.0/docs/source/performance/perf-overview.md)
for TensorRT-LLM on four H100 GPUs. Only the time to read a prompt token (50 millionths of a second)
was taken from it, from the rows with 2,048 and 5,000 prompt tokens.

| Prompt, answer tokens | Measured, tokens/s | Simulated | Error |
| --- | ---: | ---: | ---: |
| 128, 2,048 | 11,465 | 13,008 | 13.5% |
| 500, 2,000 | 9,904 | 10,884 | 9.9% |
| 1,000, 1,000 | 7,436 | 8,069 | 8.5% |
| 2,048, 128 | 1,213 | 1,132 | -6.7% |
| 5,000, 500 | 1,553 | 1,615 | 4.0% |
| 20,000, 2,000 | 904 | 1,211 | 34.0% |

The last row shows a limit of the model: very long prompts slow a real server more than they slow
the simulated one. No request in the traffic is longer than 8,000 tokens.

`python experiments/calibrate.py` reproduces both tables, and a test fails if the online power error
ever passes 10%.

**From other measurements.**

- *An idle server draws 640 W with the model loaded and 420 W without.* The second number is from
  Vercellino and others. The first adds the 52 W per GPU that
  [Vadari](https://arxiv.org/abs/2605.23918) measured for a loaded server with four H100s. That
  paper also shows that the running process causes the extra power, not the model's memory. So a
  server saves it only if the process ends, and starting it again takes time.
- *Slowing the GPU clock.* [PowerSlider](https://arxiv.org/abs/2608.21719) measured Llama 70B on four
  A100 GPUs: writing answers slows down only below 57% of full clock speed when few requests run,
  and that threshold rises to full speed at about 128 running requests. About 40% of power does not
  depend on the clock.

**Assumed, until stage 2 measures them on a rented H100.**

- The clock figures above carry over from the A100 to the H100. With them, a lightly loaded GPU
  falls to about 330 W at 57% clock. That agrees with
  [Splitwise](https://arxiv.org/abs/2311.18677), which found almost no slowdown in writing answers on
  an H100 capped at 350 W.
- The part of the power that depends on the clock is half proportional to it and half to its cube.
- Restarting a stopped server takes 90 seconds.

**Known disagreement.** Published measurements of the same chip differ. Figures based on the
[ML.ENERGY benchmark](https://arxiv.org/abs/2505.06371) suggest roughly 300 W per GPU for a similar
model under heavy load, about half of what is used here. The simulator follows the source that gives
power, speed and load together. The rented GPU in stage 2 will show which is closer.

## Training jobs

The simulated unit is one machine with eight H100 GPUs. A job runs on many of them in step. The numbers are
in [`training.hpp`](../engine/include/ebb/training.hpp).

**From published measurements.**

- *A machine draws 7,920 W while it trains.* That is the middle value of
  [Latif and others](https://arxiv.org/abs/2412.08602) for Llama 2 13B. Idle it drew 1,860 W.
- *A machine whose job waits draws 2,276 W*: the idle machine and the 52 W per GPU
  [of a loaded model](https://arxiv.org/abs/2605.23918).
- *Speed under a power limit.* An H100 that trains Llama 3 8B does 97% of its work at 600 W, 92% at 500 W,
  82% at 400 W, 59% at 300 W and 32% at 200 W, according to [Table 4 of this
  study](https://arxiv.org/abs/2603.16164). Ebb therefore pauses a job rather than go below 400 W.
- *Checkpoints.* A [training run on 504 GPUs](https://arxiv.org/abs/2605.09370) saved every 2.2 hours, which
  took 18 seconds, and needed 33 minutes to start again after a failure. A pause avoids that restart,
  because the model stays loaded.

**Assumed.**

- A GPU that trains draws exactly its limit, and the rest of the machine draws the same as before.
- A step takes 5 seconds, and all GPUs wait while a checkpoint is saved. Ebb can only pause a job between
  two steps, so longer steps delay the cut.

## Power losses and cooling

The numbers are in [`building.hpp`](../engine/include/ebb/building.hpp), and
[this page](cooling.md) explains what they do. With them, the site draws about 1.3 times the power of its
machines.

**From published measurements and models.**

- *The delay.* At the Summit supercomputer, cooling started to follow a change in power [after about a
  minute](https://www.osti.gov/biblio/1833956). In [field tests with grid
  events](https://eta-publications.lbl.gov/sites/default/files/LBNL-5763E.pdf) at an older data center,
  cooling needed 15 minutes to an hour.
- *Why it matters.* A model of a real system in which cooling always took the same share of the power was
  wrong by 96 kW on average. With water that stores heat it was [wrong by 24
  kW](https://arxiv.org/abs/2607.28962).
- *A chiller moves 5.5 W of heat with 1 W*, as in [this model of a data
  center](https://arxiv.org/abs/2610.33148).
- *Losses.* Power conversion at the Frontier supercomputer [lost 6.7% on
  average](https://arxiv.org/abs/2410.05133). Here it is 2% of rated power at all times and 4% of what the
  machines draw.
- *The total.* Summit drew 1.11 times the power of its machines over a year, 1.22 times in summer, and
  about 1.3 times when only chillers cooled it.

**Assumed.**

- The water stores as much heat as 20 kg for each kilowatt of rated power, and is 5 degrees warmer at full
  load than at none.
- Chillers go from full to no power in two minutes. Pumps and fans always draw 3% of rated power.
- During an event the water may get 4 degrees warmer than usual. The operator of a real site has to allow
  that.
- Cooling follows less power as fast as more. At Summit it was slower to go down.
- The weather stays the same.

## Battery

The numbers are in [`battery.hpp`](../engine/include/ebb/battery.hpp).

**From published measurements.** A lithium-ion battery of a power company in the state of Washington gave
back [88% to 91% of what it was charged with](https://pnnldoc.pnnl.gov/main/publications/external/technical_reports/PNNL-27237.pdf)
at half its power or more, without what its own cooling and controls used. Here it is 91%. Those took
15 to 24 kW on average while it was charging, about 1% of its power. Here it is 2% at all times.

**Assumed.**

- It follows the meter of the whole site within a second. The report above only says that it answered in less
  than ten seconds, because nobody wrote down more often than that.
- It is used between 10% and 90% of its capacity and charged at half its power at most, so that it lasts
  longer.
- It is full when an event begins.

## Several sites

The numbers are in [`sharing.hpp`](../engine/include/ebb/sharing.hpp), and [this page](sharing.md) explains what
they do.

**Assumed.**

- Sending a request to another site and its answer back takes 0.1 seconds in total.
- Every site has every model loaded, and any flexible or standard request may be answered anywhere. Urgent ones
  never leave.
- The sites hear from each other every second and never lose touch.
- Several sites answer the same recorded traffic, each by its own clock. So their busy hours are as far apart as
  their time zones, and real ones may be less alike or more.

## A market

[This page](market.md) explains how sites bid.

**Assumed.**

- An hour of a GPU is worth $2.50 to $6 to a site, depending on what it does. For comparison, an H100 cost $3.29 an
  hour in December 2026 if the owner may take it back, and
  [$5.77 on demand](https://www.spheron.network/gpu-price-index/monthly/2026-12/).
- Lost GPU time is the only cost of a cut. Work that is done later costs as much as if it were never done, which
  makes a cut look more expensive than it is.
- A kilowatt-hour that no site offers for less costs the grid $10.

## Lines that fail

[This page](hosting.md) explains the rules that a data center has to fit into, and where they come from.

**Assumed.**

- A line may carry a quarter more than its limit for the minute until the cut is there. The test network has only
  one limit for each line.
- A failure takes one line, transformer or cable at a time, and the power plants do not move afterwards.
- The grid operator calls 10 seconds after a line has failed.
- A data center of hundreds of megawatts behaves like many copies of the simulated site of about 2 MW.
- The data center takes 0.2 megavars of reactive power for each megawatt, and its own equipment can give or take up
  to 100 more to hold the voltage.
