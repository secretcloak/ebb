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
