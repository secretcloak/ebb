# Failure drills

Things break, and they will also break during a grid event. So each of these drills starts an event,
breaks one thing two minutes into it, and measures what happens to the promise and to the requests.

Every drill has a small site of its own: 16 simulated servers, each with an agent, two copies of the
gateway in separate processes, a stand-in for Kubernetes, and a practice grid operator. Recorded traffic
arrives at 28 requests a second. The grid operator asks for 20% less power for six minutes. Power is
read from the simulated GPUs themselves, not from what Ebb believes.

![Power in all nine drills](drills.svg)

The promise was kept in all of them: from one minute into the event to its end, average power was at or
below the limit.

| What breaks | Average, of the limit | Highest half minute after it broke | Failed requests |
| --- | ---: | ---: | ---: |
| Nothing | 98.2% | 99.8% | 0 of 16,766 |
| 4 of 16 servers die | 95.9% | 96.6% | 13 of 16,766 |
| All power meters fall silent | 98.5% | 99.7% | 0 of 16,766 |
| 4 of 16 meters are stuck, and show no use | 99.6% | 101.2% | 0 of 16,766 |
| Twice as many requests arrive | 96.4% | 100.3% | 0 of 25,765 |
| The gateway that steers is killed | 98.1% | 99.4% | 406 of 16,766 |
| All gateways are killed | 99.3% | 113.5% | 977 of 16,766 |
| Kubernetes does not answer any more | 98.1% | 99.8% | 0 of 16,766 |
| The grid operator cannot be reached | 98.1% | 100.4% | 0 of 16,766 |

## What this shows

- **Dead servers.** Their requests started again on others. Only 13 failed, whose answers had already
  begun: a text cannot be continued on another server.
- **A dead gateway.** The other copy steered on, and power did not notice. The requests that went through
  the dead one were lost, most of all the flexible ones that it was holding back. Clients have to send them
  again. OpenAI's library does so by itself if no part of the answer has arrived.
- **All gateways dead.** This is the worst case. They were started again after five seconds, learned about
  the event from the grid operator, and brought power back below the limit about 40 seconds after the
  failure. In between, most of the cut was gone: the highest half minute was at 91% of a normal day,
  instead of 80%.
- **Kubernetes or the grid operator gone.** Nothing changes until they are back. A copy that steers keeps
  steering, and the event that it knows of ends on time. The report for the grid operator waits.

## What the drills found

A stuck meter is worse than a dead one. In the first run of that drill, four energy counters stopped
counting, and Ebb took them at their word: it saw a deep cut that was not there, and gave the other
servers more power. The site drew 10% more than the limit for the rest of the event.

Even an idle machine uses energy, so a counter that stands still is broken. The agent now says so after
three seconds, and the gateway estimates the power of such a machine instead, as it does when a meter is
silent. In the second run, shown above, the promise was kept.

## Run them

All nine take about half an hour, three at a time:

```sh
python experiments/drills.py data/replays/azure-2024.ebbr build/drills
python experiments/drills_chart.py build/drills build/drills.svg
```

A tenth drill, which kills the steering gateway in a real cluster, runs in the
[Kubernetes test](copies.md) of every change.
