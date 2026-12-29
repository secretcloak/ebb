# Run it on your computer

Nothing here needs a GPU, an account or a download of data. The recorded traffic is in the repository, and the
simulator gives the same numbers on every machine.

**You need** Linux or macOS, Git, Python 3.10 or newer, and a C++ compiler. On Ubuntu that is `sudo apt install git
python3-venv g++`, and on a Mac `xcode-select --install`. On Windows, use the Ubuntu of WSL.

```sh
git clone https://github.com/secretcloak/ebb && cd ebb
python3 -m venv .venv && . .venv/bin/activate
pip install -e '.[experiments,network,gateway]'
```

The last command compiles the simulator, which takes about a minute.

## A first power cut

```sh
ebb event --cut 20%
```

This replays an hour of real requests to 1,000 simulated GPUs, asks them for a fifth less power, and says what happened to
the power and to the people who were waiting. At a busy hour less is possible: `--cut 40% --hour 38.5` fails, and Ebb
says during the event how much is missing. See `ebb event --help` for training jobs, a battery and other hours.

## Check the results

```sh
python experiments/reproduce.py --quick
```

This makes several of the published results again and compares every file with the one in the repository, to the last digit:

```text
 1/8 calibration                  the same     0.0 min
 2/8 forecasts                    the same     0.1 min
 3/8 promises                     the same     0.0 min
 4/8 settlement                   the same     0.0 min
 5/8 penalties                    the same     0.0 min
 6/8 benchmark-promises-ebb       the same     0.1 min
 7/8 benchmark-promises-forecast  the same     0.1 min
 8/8 benchmark-promises-yesterday the same     0.0 min
8 of 8 gave the published results.
```

Without `--quick` it makes all of them, for the whole documentation and [the paper](paper/ebb.pdf). That takes about four and a half hours on four cores.
`--list` shows what there is, and a name runs only that one:

```sh
python experiments/reproduce.py --list
python experiments/reproduce.py overload
```

You do not even need a computer of your own for this: fork the repository, and start the workflow
[Reproduce](https://github.com/secretcloak/ebb/actions/workflows/reproduce.yml) in your copy. It runs every experiment on
GitHub's machines.

Three things cannot be the same to the last digit. The [failure drills](drills.md) and the [test of the
gateway](gateway.md#a-test-in-real-time) run in real time, and the [neural network](learning.md) learns with a library that is not
ours. Their pages say how to repeat them.

## Run it in front of AI servers

This starts eight simulated servers that speak like vLLM, puts the gateway in front of them and sends ten minutes of
recorded traffic:

```sh
export EBB_OPERATOR_KEY=change-me
ebb stand-ins &
ebb gateway --stand-ins http://127.0.0.1:9000 &
ebb traffic http://127.0.0.1:8080 &
```

After a minute, ask for a sixth less power for five minutes, and look at the power now and then:

```sh
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" -H "Content-Type: application/json" \
  -d '{"cut": 0.15, "minutes": 5}' http://127.0.0.1:8080/ebb/event
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" http://127.0.0.1:8080/ebb/status
```

`kill %1 %2` ends it. [The next steps](gateway.md) are to use your own servers, and to run it [in Kubernetes](kubernetes.md).

## Beat it

[The benchmark](benchmark.md) starts any program that reads and writes lines of JSON. A complete controller in 50 lines
is in [`first.js`](../benchmark/examples/first.js):

```sh
ebb bench cuts --quick -- node benchmark/examples/first.js
```

## If something does not work

Please [open an issue](https://github.com/secretcloak/ebb/issues) with what you typed and what it answered. If a number
differs from the published one, that is a bug, and we want to know about it.
