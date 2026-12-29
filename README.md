# Ebb

Ebb lets an AI data center promise the power grid a cut, keep that promise without slowing urgent
requests, and prove afterwards that it did.

[![Film: a grid emergency in 90 seconds](docs/film/poster.png)](https://secretcloak.github.io/ebb/docs/#film)

**[Watch the film](https://secretcloak.github.io/ebb/docs/#film)** ·
**[Break the grid yourself](https://secretcloak.github.io/ebb/)** ·
**[Read the documentation](https://secretcloak.github.io/ebb/docs/)** ·
**[Read the paper](docs/paper/ebb.pdf)**

New data centers wait years for a grid connection, because the grid has to be ready for the few
hours a year when everyone needs power at once. A data center that can reliably step back during
those hours is far easier to connect. The hard part is the word *reliably*: AI traffic is bursty,
some requests can wait and others cannot, and a grid operator needs evidence rather than good
intentions.

1. **Promise.** Ebb works out how much power can safely be given up, for how long, at a stated
   confidence, an hour ahead.
2. **Keep.** It plans the whole event. Flexible work waits, training steps back, urgent work is packed
   together, and the freed GPUs sleep.
3. **Prove.** Every meter reading is signed. Anyone can check the receipt without trusting the data
   center, and the readings can stay secret.

## Does it work?

The targets were set before anything was built, and the misses are published too. **All of this is
simulated**, with recorded traffic from Azure.

| Target | Result |
| --- | --- |
| 95% of promises kept | [96.5%](docs/events.md), 191 of 198 grid events. For half-hour events 94.5% |
| Offer 80% of what perfect foresight would | [83%](docs/events.md). For four-hour events 79% |
| Power down within 60 seconds | [195 of 198](docs/events.md). The other three took up to 145 |
| Slowest 1% of urgent requests at most 1.3 times slower | [1.2 times](docs/events.md) at worst |
| No new peak when the work is caught up | [None](docs/events.md) |
| No line of the grid left overloaded | [None in 30,102 failures](docs/hosting.md), and 906 without Ebb |
| Another copy takes over within 5 seconds | [3.3 seconds](docs/copies.md), in a real cluster |
| Every forged reading noticed | [7,200 of 7,200](docs/evidence.md) |
| Simulated power within 10% of a rented GPU | Not measured yet. Against [published measurements](docs/assumptions.md#speed-and-power-of-a-server) 4.6% on average, 8.6% at worst |

**How does it compare?** In [an open benchmark](docs/benchmark.md) of 54 emergencies Ebb scores 78 of 100. The best of
[three published controllers](docs/rivals.md) that we rebuilt from their papers scores 56. They beat Ebb's first planner
on small cuts, so Ebb learned from them. These are our versions of their ideas and not their programs.

[The whole story](docs/results.md) has every experiment, also those that failed.

[![The live map: a failed line, an overloaded one next to it, and the data center](docs/grid-map.png)](https://secretcloak.github.io/ebb/#outside)

## Try it

You need Linux or macOS, Python 3.10 or later and a C++20 compiler, and no GPU.

```sh
git clone https://github.com/secretcloak/ebb && cd ebb
pip install -e '.[experiments,network,gateway]'
ebb event --cut 25%                          # a grid emergency
python experiments/reproduce.py --quick      # make 8 of the 30 results again, to the last digit
```

Put a live gateway in front of eight simulated servers, and send it recorded traffic:

```sh
export EBB_OPERATOR_KEY=change-me
ebb stand-ins &
ebb gateway --stand-ins http://127.0.0.1:9000 &
ebb traffic http://127.0.0.1:8080
```

[Run it on your computer](docs/start.md) explains each step. **Think you can do better?** A controller for
[the benchmark](docs/benchmark.md) can be 50 lines in any language.

## What is inside

| | |
| --- | --- |
| [`engine`](engine) | The simulator, the forecaster, the solver and the controllers: one C++20 library without dependencies, compiled for Python and for the browser. It gives the same bits on both |
| [`python`](python) | The package `ebb-grid`: the [gateway](docs/gateway.md) for servers that speak OpenAI's protocol, the [link to the grid operator](docs/openadr.md) over OpenADR 3, and the benchmark |
| [`agent`](agent), [`deploy`](deploy) | An agent in Go for every GPU machine, and a [Helm chart](docs/kubernetes.md) |
| [`checker`](checker), [`seal`](seal) | A separate program of 300 lines that [checks receipts](docs/evidence.md), and the zero-knowledge proofs in Rust that keep readings secret |
| [`models`](models) | The rules for [several copies](docs/copies.md) in TLA+, checked in every possible order of events |
| [`web`](web) | The demo, the documentation and the film |
| [`experiments`](experiments), [`benchmark`](benchmark), [`data`](data) | Everything that made the numbers above, and [where the recordings come from](data/README.md) |

Run the tests:

```sh
pip install -e '.[dev]' && pytest
cmake -S . -B build && cmake --build build && ctest --test-dir build
(cd checker && npm test)
```

Build the browser demo with [Emscripten](https://emscripten.org) 4.0.9, and open it:

```sh
emcmake cmake -S . -B build-wasm && cmake --build build-wasm
pip install -r web/docs/requirements.txt && python web/docs/build.py build-wasm/web/site
python -m http.server -d build-wasm/web/site
```

## License

[MIT](LICENSE). The [recorded traffic](data/README.md) has its own licences.
