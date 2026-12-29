# What was built, and what came out

Ebb was built in the open, one tested step at a time. This is the whole story in the order in which it happened, with a
link to every experiment. No result comes from a real GPU yet: the gateway, the agents and the cluster are real, and the
GPUs behind them are simulated. [The assumptions](assumptions.md) say what is measured and what is not.

The start was a replay of 44 million real AI requests from a file of 0.9 MB, and a simulated data center of 1,000 GPUs that
serves them 800 times faster than real time and cuts its power when the grid asks.

## Promise a cut and keep it

In simulation, the [first controller](first-controller.md) kept all 20 cuts of 15% and 20%, each
within a minute, and slowed the slowest 1% of urgent requests by 10% at most. At 25% it kept 7 of 10.
In the other three it reported during the event how far it fell short.

The [forecaster](forecasting.md) predicts the next five hours of traffic with an average error of
10% for chat and 14% for coding. It beat gradient-boosted trees, which had only a week to learn from.

The [promise engine](promises.md) turns that into a power level it can stand behind, an hour ahead.
In simulation it kept 275 of 285 promises, and offered 82% to 86% of the cut that perfect foresight
would have. Trusting the forecast alone kept 82% to 90%.

Then came the [test that matters](events.md): 198 simulated grid events, each promised an hour
ahead and carried out by the controller. Ebb kept 191 of them, or 96.5%. The slowest 1% of urgent
requests never took more than 1.2 times as long as usual.

## Prove it

Every event can end in a [receipt](evidence.md) that anyone can check with a separate, 300-line
program. It has to trust one thing: the grid operator's public key. In a test, a
dishonest site tried 7,200 times to change, drop or swap readings and rebuild its records. The program
noticed every time. A data center can also [keep its readings secret](evidence.md#keeping-the-readings-secret):
a zero-knowledge proof of about 1,200 bytes then shows that they kept the promise. All 6,007 attempts to cheat with
that failed as well.

Ebb also [scores each event](settlement.md) the way PJM, the largest US grid, would. In these
simulations PJM's rule was wrong by 21% for the average event. The method that its market monitor
proposes was wrong by 2%.

## Run it for real

The controller also runs outside the simulation. A [gateway](gateway.md) puts it in front of live AI
servers, and apps that speak OpenAI's protocol connect by changing one address. It is made for vLLM. So
far it has been tested with stand-ins, in which only the GPU is simulated. In a
[test in real time](gateway.md#a-test-in-real-time) it cut the power of 16 servers by 20% within 9
seconds and held it for half an hour, and urgent requests took no longer than without it.

Grid operators can call an event [over OpenADR 3](openadr.md), the open standard for this, and get a
report when it is over.

In [Kubernetes](kubernetes.md), one Helm chart adds Ebb to the AI servers that are already there. An
agent on every machine reads its energy meters and sets its GPU clocks. Every change to Ebb is tested in
a real cluster, in which a server is killed in the middle of a grid event.

The gateway runs in [several copies](copies.md), and one of them steers. When that one was killed
during a grid event in the test cluster, another took over in 3.3 seconds, power stayed below the limit,
and no request at the other copy failed. The rules for this are also [checked as a model](../models) in every
possible order of events, for two copies. That found four rare faults that the tests had missed.

What if something else breaks in the middle of an event? In nine [failure drills](drills.md), from dead
servers to a silent grid operator, Ebb kept its promise every time. One drill first failed, on power meters
that got stuck, and led to a fix.

## Training, cooling, batteries and planning

[Training jobs](training.md) step back first, because nobody waits for them. In simulation, a site that
also trains models kept all 40 cuts of 10% to 40%, and the slowest 1% of urgent requests took 2% longer at
most. Without touching training, it would have kept 16. A real PyTorch job that was paused and then killed
during a live grid event finished with the same weights as an undisturbed one, bit for bit.

The grid also sees [cooling and power losses](cooling.md), and cooling follows the machines minutes later. A
controller that ignores this broke all 40 promises in simulation, by up to 9%. Ebb reckons with the delay and kept
all 40.

A [battery next to the machines](battery.md) covers the seconds until they have slowed down. In simulation cuts
of 20% and 30% were there after two seconds instead of seven, and took less than 2% of what the battery held.

Ebb also [plans the whole event ahead](planning.md), with a solver of its own. It decides when to slow training,
when to use the battery and when to let the cooling water get warmer. In 50 pairs of simulated events it always kept
the same limit and always lost less work than a simple controller: 67% less for a cut of 10%, 25% less for 30%.

A [neural network that taught itself](learning.md) to do the same did not beat the planner, so Ebb does not use
it. But it found a trick that the planner did not know, and with that the planner became better.

## More than one data center

When several data centers work together, one of them can [answer requests for another](sharing.md) that has to
use less power. In 100 simulated events with cuts of 10% to 50%, two sites kept every cut and lost 70% to 20% less
work than without each other, while the slowest 1% of urgent requests took 10% longer at most.

They can also make [one promise together](pooling.md). In simulation four sites promised 16% more than
separately, at the same 95% confidence, because their bad hours rarely come at the same time. If the promise leaves
room for it, any one site may fail completely: the others made up for it in 11 of 11 events.

Not every site should give the same share. In a [simulated market](market.md) six sites offer power at a price,
and the cheapest offers win. That cost 19% to 23% less than equal shares, in all 30 events. The market can be run so
that a site earns the most by telling the truth. And it shows what a broken promise has to cost: 20 times the pay, if
promises should hold 95 times out of 100.

## What it is worth to the grid

Power lines have to keep room for the moment when another one fails. In a
[test network of Illinois](hosting.md), a data center that can give up a fifth of its power needs less of that
room. At 47 of 111 places it could be at least 10% larger, and 25% at the best. Then every line was made to fail
once: 30,102 failures in simulation, of which 906 left another line overloaded without Ebb, and none with it. The
longest overload lasted 15 seconds. You can [break the lines yourself](https://secretcloak.github.io/ebb/#outside).
The [solver behind this](network.md) agrees with the published solution of the network within 0.02 MW on every
line.

[![The live map: a failed line, an overloaded one next to it, and the data center](grid-map.png)](https://secretcloak.github.io/ebb/#outside)

## Against other controllers

[Ebb Bench](benchmark.md) is an open test: 54 emergencies, the same for everyone, and a protocol of a few lines of JSON
that any language can speak. We [rebuilt three published controllers](rivals.md) from their papers, by Microsoft, by
Emerald AI and by the authors of PowerSlider. They beat Ebb's planner on small cuts, so Ebb learned from them. If users
agree to slightly slower answers during an event, it now scores 78 of 100, and the best of the rivals 56.
