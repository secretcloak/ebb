# The gateway

The gateway stands between AI apps and the servers that run the model. Apps talk to it as they would to
OpenAI or vLLM: they change one address and nothing else. On a normal day it spreads requests over all
servers. During a grid event it holds the requests that can wait, moves the others onto fewer servers,
slows some GPUs and puts the empty ones to sleep. If [training jobs](training.md) run next door, they step
back first.

The decisions come from the [same C++ controller](first-controller.md) that ran the simulated events.
Once a second it gets what can be measured in a live data center, such as power, requests and finished
answers. It returns how the servers should run.

## Try it without a GPU

```sh
pip install -e '.[gateway]'
export EBB_OPERATOR_KEY=change-me
ebb stand-ins                                   # 8 simulated servers on port 9000
ebb gateway --stand-ins http://127.0.0.1:9000   # in a second terminal, on port 8080
ebb traffic http://127.0.0.1:8080               # in a third: ten minutes of recorded traffic
```

After a minute, ask for a cut of 15% for five minutes and watch it happen:

```sh
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" -H "Content-Type: application/json" \
  -d '{"cut": 0.15, "minutes": 5}' http://127.0.0.1:8080/ebb/event
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" http://127.0.0.1:8080/ebb/status
```

The grid operator can also call an event itself, [over OpenADR 3](openadr.md).

A stand-in answers the same HTTP requests as vLLM. Its speed and power come from Ebb's simulator, and
its text is always the same. Everything in front of it is real: the connections, the queues, the
control loop and the failures.

## With real servers

[`examples/gateway.toml`](../examples/gateway.toml) shows a configuration. Each server is a vLLM with
[sleep mode](https://docs.vllm.ai/en/latest/features/sleep_mode/) switched on. Next to it runs
[an agent](kubernetes.md#the-agent) that reads the power and sets the clocks of the GPUs. Without an
agent the gateway estimates power with the simulator's formulas, and leaves the clocks alone.

vLLM's sleep and wake-up addresses have no password of their own. Only the gateway should be able to
reach the servers.

## How soon is an answer needed?

| Priority | During a grid event | Label in OpenAI's own field, `service_tier` |
| --- | --- | --- |
| Urgent | Slowed by 20% at most, on average | `priority` or `fast` |
| Standard | May take twice as long | `default` |
| Flexible | May wait until the event is over | `flex` |

The header `X-Ebb-Priority: urgent`, `standard` or `flexible` works too, and wins if both are there. A
request without a label gets the priority of its API key, or `default_priority` if there are no keys. A
key's priority is also a limit: a client may say that it can wait longer, but not that it is more urgent
than agreed.

**A held request keeps its connection.** Most clients give up after some minutes of silence. So the
gateway sends a comment every ten seconds to clients that stream, and an empty line to the others.
Clients skip both. The price is that the status code, 200, is sent before the answer exists. If a request
fails after its wait, the error is in the body.

## What it does when things go wrong

[Failure drills](drills.md) measure most of these.

- **A server dies.** Requests that have not sent their first word to the client start again on another
  server, up to three times. The client only notices the delay. A stream that has already begun ends
  with an error, because its text cannot be continued elsewhere.
- **A client hangs up.** Its request leaves the queue, or stops on the server.
- **The whole pool for urgent or standard requests is still waking up.** They go to any server that is
  awake.
- **The target is out of reach.** The gateway cuts as deep as it may and reports the shortfall in
  `/ebb/status` and `/metrics`.
- **The gateway itself dies.** In Kubernetes, [another copy](copies.md) carries on within seconds. A
  single gateway takes everything behind it out of reach until it is back.

## What it offers

| Address | For |
| --- | --- |
| `POST /v1/chat/completions`, `POST /v1/completions`, `GET /v1/models` | AI apps |
| `POST /ebb/event` with `minutes` and either `watts` or `cut` | Starting an event, or replacing one |
| `DELETE /ebb/event` | Ending it early |
| `GET /ebb/status` | Power, target, shortfall, held requests, and the state of every server |
| `POST /ebb/training/{name}` | [Training jobs](training.md), which report here and learn when to pause |
| `POST /ebb/building` | [The building management system](cooling.md), which reports what cooling draws |
| `POST /ebb/battery` | [The battery](battery.md), which reports here and learns when to help |
| `GET /metrics` | Prometheus |
| `GET /openadr/notify`, `POST /openadr/notify` | Messages from the [grid operator's server](openadr.md) |
| `GET /healthz` | Load balancers: 200 if at least one server is awake |

The `/ebb` addresses need the operator key, and are closed if none is configured. Training jobs, the
building management system and the battery have keys of their own.

## A test in real time

Two identical sets of 16 simulated servers got the same recorded traffic at the same moment, 28 requests
a second, each set behind a gateway of its own. One gateway was told to cut power by 20% for half an
hour. The other carried on, which shows what would have happened.

![Power of the servers before, during and after the event, with and without Ebb](gateway-event.svg)

| | With Ebb | Without |
| --- | --- | --- |
| Average power during the event | 27.7 kW, with a limit of 28.2 kW | 35.1 kW |
| Highest five minutes | 27.8 kW | |
| Limit reached after | 9 seconds | |
| Highest minute afterwards | 34.8 kW, below the 35.3 kW from before | |
| Urgent requests: median, slowest 1% | 0.59 s, 14.5 s | 0.59 s, 14.8 s |
| Urgent, first token: median, slowest 1% | 0.17 s, 0.55 s | 0.16 s, 0.54 s |
| Standard requests: median, slowest 1% | 0.78 s, 17.4 s | 0.63 s, 14.9 s |
| Failed requests, of 110,709 | 0 | 0 |

9,632 flexible requests were waiting when the event ended. They were all answered within the next 11
minutes, and 10 minutes later the line was empty.

This is the second run. In the first one the power was the same, but 254 requests with Ebb failed after the
event. Thousands of held answers had ended and left idle connections behind. The gateway closed those after
5 seconds, and a request that was sent on one at that very moment got no answer. The gateway now keeps idle
connections for 75 seconds, longer than clients do, and a test covers it.

The servers here are simulated, so this tests the gateway and not the GPU. To repeat it, which takes a
little over an hour:

```sh
python experiments/gateway_event.py data/replays/azure-2024.ebbr build/gateway-event
```
