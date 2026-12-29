# Ebb

Ebb lets an AI data center promise the power grid a cut, keep that promise without slowing urgent
requests, and prove afterwards that it did.

**[Try it in your browser](https://secretcloak.github.io/ebb/)**: 1,000 simulated GPUs answer real
recorded traffic, and you declare the grid emergency.

[![The demo during a grid emergency: about a quarter of the GPUs are asleep, and power sits just below the target](docs/demo.png)](https://secretcloak.github.io/ebb/)

New data centers wait years for a grid connection, because the grid has to be ready for the few
hours a year when everyone needs power at once. A data center that can reliably step back during
those hours is far easier to connect. The hard part is the word *reliably*: AI traffic is bursty,
some requests can wait and others cannot, and a grid operator needs evidence rather than good
intentions.

Ebb has three parts:

1. **Promise.** Work out how much power can safely be given up, for how long, at a stated confidence.
2. **Deliver.** Hold flexible work, slow the GPUs that can be slowed, pack urgent work together, and
   put the freed GPUs to sleep.
3. **Prove.** Sign every meter reading, so that anyone can check the result without trusting the
   data center.

## Status

Ebb is being built in the open, in six stages. Today the repository can
replay 44 million real AI requests from a 0.9 MB file, serve them with a simulated data center of
1,000 GPUs, 800 times faster than real time, and cut its power when the grid asks.

In simulation, the [first controller](docs/first-controller.md) kept all 20 cuts of 15% and 20%, each
within a minute, and slowed the slowest 1% of urgent requests by 10% at most. At 25% it kept 7 of 10.
In the other three it reported during the event how far it fell short.

The [forecaster](docs/forecasting.md) predicts the next five hours of traffic with an average error of
10% for chat and 14% for coding. It beat gradient-boosted trees, which had only a week to learn from.

The [promise engine](docs/promises.md) turns that into a power level it can stand behind, an hour ahead.
In simulation it kept 275 of 285 promises, and offered 82% to 86% of the cut that perfect foresight
would have. Trusting the forecast alone kept 82% to 90%.

Then came the [test that matters](docs/events.md): 198 simulated grid events, each promised an hour
ahead and carried out by the controller. Ebb kept 191 of them, or 96.5%. The slowest 1% of urgent
requests never took more than 1.2 times as long as usual.

Every event can end in a [receipt](docs/evidence.md) that anyone can check with a separate, 300-line
program. It has to trust one thing: the grid operator's public key. In a test, a
dishonest site tried 7,200 times to change, drop or swap readings and rebuild its records. The program
noticed every time. A data center can also [keep its readings secret](docs/evidence.md#keeping-the-readings-secret):
a zero-knowledge proof of about 1,200 bytes then shows that they kept the promise. All 6,007 attempts to cheat with
that failed as well.

Ebb also [scores each event](docs/settlement.md) the way PJM, the largest US grid, would. In these
simulations PJM's rule was wrong by 21% for the average event. The method that its market monitor
proposes was wrong by 2%.

The controller also runs outside the simulation. A [gateway](docs/gateway.md) puts it in front of live AI
servers, and apps that speak OpenAI's protocol connect by changing one address. It is made for vLLM. So
far it has been tested with stand-ins, in which only the GPU is simulated. In a
[test in real time](docs/gateway.md#a-test-in-real-time) it cut the power of 16 servers by 20% within 9
seconds and held it for half an hour, and urgent requests took no longer than without it.

Grid operators can call an event [over OpenADR 3](docs/openadr.md), the open standard for this, and get a
report when it is over.

In [Kubernetes](docs/kubernetes.md), one Helm chart adds Ebb to the AI servers that are already there. An
agent on every machine reads its energy meters and sets its GPU clocks. Every change to Ebb is tested in
a real cluster, in which a server is killed in the middle of a grid event.

The gateway runs in [several copies](docs/copies.md), and one of them steers. When that one was killed
during a grid event in the test cluster, another took over in 3.3 seconds, power stayed below the limit,
and no request at the other copy failed. The rules for this are also [checked as a model](models) in every
possible order of events, for two copies. That found four rare faults that the tests had missed.

What if something else breaks in the middle of an event? In nine [failure drills](docs/drills.md), from dead
servers to a silent grid operator, Ebb kept its promise every time. One drill first failed, on power meters
that got stuck, and led to a fix.

[Training jobs](docs/training.md) step back first, because nobody waits for them. In simulation, a site that
also trains models kept all 40 cuts of 10% to 40%, and the slowest 1% of urgent requests took 2% longer at
most. Without touching training, it would have kept 16. A real PyTorch job that was paused and then killed
during a live grid event finished with the same weights as an undisturbed one, bit for bit.

The grid also sees [cooling and power losses](docs/cooling.md), and cooling follows the machines minutes later. A
controller that ignores this broke all 40 promises in simulation, by up to 9%. Ebb reckons with the delay and kept
all 40.

A [battery next to the machines](docs/battery.md) covers the seconds until they have slowed down. In simulation cuts
of 20% and 30% were there after two seconds instead of seven, and took less than 2% of what the battery held.

Ebb also [plans the whole event ahead](docs/planning.md), with a solver of its own. It decides when to slow training,
when to use the battery and when to let the cooling water get warmer. In 50 pairs of simulated events it always kept
the same limit and always lost less work than a simple controller: 67% less for a cut of 10%, 25% less for 30%.

A [neural network that taught itself](docs/learning.md) to do the same did not beat the planner, so Ebb does not use
it. But it found a trick that the planner did not know, and with that the planner became better.

When several data centers work together, one of them can [answer requests for another](docs/sharing.md) that has to
use less power. In 100 simulated events with cuts of 10% to 50%, two sites kept every cut and lost 70% to 20% less
work than without each other, while the slowest 1% of urgent requests took 10% longer at most.

They can also make [one promise together](docs/pooling.md). In simulation four sites promised 16% more than
separately, at the same 95% confidence, because their bad hours rarely come at the same time. If the promise leaves
room for it, any one site may fail completely: the others made up for it in 11 of 11 events.

Not every site should give the same share. In a [simulated market](docs/market.md) six sites offer power at a price,
and the cheapest offers win. That cost 19% to 23% less than equal shares, in all 30 events. The market can be run so
that a site earns the most by telling the truth. And it shows what a broken promise has to cost: 20 times the pay, if
promises should hold 95 times out of 100.

**What is all this worth to the grid?** Power lines have to keep room for the moment when another one fails. In a
[test network of Illinois](docs/hosting.md), a data center that can give up a fifth of its power needs less of that
room. At 47 of 111 places it could be at least 10% larger, and 25% at the best. Then every line was made to fail
once: 30,102 failures in simulation, of which 906 left another line overloaded without Ebb, and none with it. The
longest overload lasted 15 seconds. You can [break the lines yourself](https://secretcloak.github.io/ebb/#outside).
The [solver behind this](docs/network.md) agrees with the published solution of the network within 0.02 MW on every
line.

[![The live map: a failed line, an overloaded one next to it, and the data center](docs/grid-map.png)](https://secretcloak.github.io/ebb/#outside)

![Promised and measured power of 73 simulated grid events](docs/promises.svg)

| Stage | What it adds | State |
| --- | --- | --- |
| 1. Show it | Traffic replay, GPU fleet simulator, first controller, browser demo | Done |
| 2. Trust it | Forecasts, calibrated promises, signed evidence, a check against a real GPU | Done, except for the real GPU |
| 3. Run it | A gateway for live AI requests, Kubernetes, failover | Done |
| 4. Deepen it | Training jobs, cooling, batteries, planning and learning controllers | Done |
| 5. Connect it | A power network, several sites, a market | Done |
| 6. Open it | Private proofs, a public benchmark, comparison with other systems | In progress |

**Think you can do better?** [Ebb Bench](docs/benchmark.md) is an open test for controllers like this one: 54
emergencies, the same for everyone, and a protocol of a few lines of JSON that any language can speak.

**How does it compare?** We [rebuilt three published controllers](docs/rivals.md) from their papers, by
Microsoft, by Emerald AI and by the authors of PowerSlider, and ran them through the same 54 emergencies. They
beat Ebb's planner on small cuts, so Ebb learned from them. If users agree to slightly slower answers during an
event, it now scores 78 of 100, and the best of the rivals 56. These are our versions of their ideas and not
their programs, and all of it is simulated.

**Do you want to check all this?** [The paper](docs/paper/ebb.pdf) tells the whole story in a few pages. Every number in it
comes from a file in this repository, and `python experiments/reproduce.py` makes those files again and compares them, to the
last digit. With `--quick` it takes a few minutes.

**How close is the simulation?** Its power model was fitted to one set of published measurements of a
real server with four H100 GPUs, then tested on 57 runs that it had not seen. The average error was
4.6% and the worst was 8.6%. [The details](docs/assumptions.md#speed-and-power-of-a-server) also list
what is still assumed.

No result here comes from a real GPU yet. The gateway, the agents and the cluster are real, and the GPUs behind
them are simulated. Results say so wherever they appear.

## Try it

You need Python 3.10 or later and a C++20 compiler.

```sh
pip install -e '.[dev]'
ebb data list                     # the public data sets, their sizes and licences
ebb data fetch azure-code         # download one and check it
```

Simulate a grid emergency:

```sh
ebb event --cut 25%
```

Put a live gateway in front of eight simulated servers, and send it recorded traffic:

```sh
pip install -e '.[gateway]'
ebb stand-ins &
ebb gateway --stand-ins http://127.0.0.1:9000 &
ebb traffic http://127.0.0.1:8080
```

Make receipts for simulated events, and check one:

```sh
python experiments/receipts.py data/replays/azure-2024.ebbr data/results/grid-events.csv build/receipts
node checker/cli.js build/receipts/1715713200.json \
  --grid-key ed4928c628d1c2c6eae90338905995612959273a5c63f93636c14614ac8737d1
```

Run the tests:

```sh
cmake -S . -B build && cmake --build build && ctest --test-dir build
pytest
(cd checker && npm test)
python experiments/calibrate.py   # compare the simulator with the measurements
```

Build the browser demo with [Emscripten](https://emscripten.org) 4.0.9, test it and open it:

```sh
emcmake cmake -S . -B build-wasm && cmake --build build-wasm
(cd web && npm ci && npx playwright install chromium && npm test)
python -m http.server -d build-wasm/web/site
```

## How it is built

The simulator and the controller are one C++20 library in [`engine`](engine). It is compiled for
Python, where experiments run, and to WebAssembly, so that the browser demo runs the real code and
needs no server. The engine gives the same bits on both, which is why it has its own
[random numbers](engine/src/random.cpp) and [logarithm](engine/src/math.cpp).

## Data

[`data/README.md`](data/README.md) lists where each data set comes from and its licence. Raw files are
never committed. [`docs/assumptions.md`](docs/assumptions.md) separates what is measured from what is
assumed.

## License

[MIT](LICENSE)
