# Sharing work between data centers

When the grid asks one data center for less power, another one often has room. Ebb can send it some of the
waiting work for as long as the event lasts:

![What a simulated site uses its power for during the same event, alone and with another site](sharing.svg)

Both pictures show the site that was asked, with the same limit at the same hour. On the right another site
answers part of its requests. Whole servers can sleep, and training gets their power.

## What it changes

Two equal sites each have 1,000 GPUs that answer [recorded requests](assumptions.md#traffic) and 1,024 that
train, with [cooling and power losses](cooling.md) and a [battery](battery.md). The second one is three hours
behind, as California is behind New York. The grid asks only the first one, for an hour, at ten different hours
of five days. Both sites [plan ahead](planning.md) in every case, alone or together. **This is simulated.**

| Cut | Alone | Together | Work saved | Kept alone | Kept together |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 10% | 41 GPU-hours postponed | **12** | 70% | 10 of 10 | 10 of 10 |
| 20% | 153 | **72** | 53% | 10 of 10 | 10 of 10 |
| 30% | 462 | **267** | 42% | 10 of 10 | 10 of 10 |
| 40% | 812 | **581** | 28% | 10 of 10 | 10 of 10 |
| 50% | 1,147 | **916** | 20% | 10 of 10 | 10 of 10 |
| 60% | 1,296 | **1,081** | 17% | 5 of 10 | 6 of 10 |

What is postponed is counted at both sites together, in GPU-hours of training and of waiting requests.

- **The deeper the cut, the smaller the share that sharing saves.** The helper has the same room every time, and
  a deep cut needs more than that. On average 715,000 requests moved in an hour, and the helper drew only 24 kW
  more for them, about 1%.
- **It helps when the other site has room.** At nine of the ten hours it saved work at every cut. At the tenth
  the helper was at the limit of its own connection, and nothing changed.
- **People hardly notice.** For cuts of up to 50%, the slowest 1% of all urgent requests took at most 1.10 times
  as long as without an event, and standard ones 1.29 times. Alone it was 1.08 and 1.20 times. Those who pay for
  the difference are the helper's own users, because its servers are fuller.
- **60% is too deep for this site.** Four of the ten cuts were out of reach, by up to a quarter, with help and
  without. Most of what is left then is training that is paused, cooling and losses, and no request can take
  that away.

[All 120 events](../data/results/sharing-events.csv) are in the repository.

Repeat it, which takes about an hour on four processor cores:

```sh
python experiments/sharing_events.py data/replays/azure-2024.ebbr build/sharing-events.csv
```

## What moves and what does not

- **Urgent requests stay.** Flexible requests go first and standard ones after them. Each share can be limited,
  because some data may not leave its region.
- **Only new requests move.** A request that is being answered is finished where it started.
- **The helper is protected.** It takes no more than its own grid connection allows, and no more than leaves its
  answers at most 1.2 times as slow. In the simulation its connection allows the highest power that it needs on
  average over a few minutes in these five days without any event. Single minutes of its own traffic go up to 3%
  above that, with sharing and without.
- **A site that is asked itself takes nothing**, nor does one that still catches up after an event.

Sending a request to the other site and back takes 0.1 seconds here. That is an assumption, and so is that both
sites run the same models.

Every second each site tells the others how much arrives and how much power it uses. Every five seconds Ebb
decides from that what share of the new requests goes where. The code is in
[`sharing.hpp`](../engine/include/ebb/sharing.hpp).

## Two mistakes on the way

**Sharing first made some events worse.** Ebb compares the speed of its servers with the speed that would be
normal for the traffic. When requests left for the other site, the remaining traffic looked light, so the normal
speed looked higher, and Ebb kept more servers awake to reach it. The site now also counts the requests that it
sent away.

**The planner threw good answers away.** Its solver stops when the remaining error is small enough. For cuts that
are only just possible, the prices in the calculation become huge, and rounding alone was larger than the allowed
error. The planner then fell back on an older plan, and once switched a training job on in the middle of a 50%
cut. The error is now measured against the prices. This also helps a site that is alone.

## What it does not show yet

- Real requests are not all equal: a site can only help with models that it has loaded.
- The gateway does not send requests to other sites yet. This page is about the simulation.
