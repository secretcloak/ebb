# Cooling and power losses

The grid's meter does not only see the machines. It also sees the power that is lost on the way to them, and
what it takes to cool them. In this simulation that adds about 30%.

Losses fall together with the power of the machines, but cooling does not. Every watt turns into heat, water
carries the heat to chillers, and those only notice a change once the water has come around. The water also
stores heat. So a promise that looks kept inside the servers can be broken at the meter for many minutes.

Ebb counts the whole site, and does three things about the delay:

1. **It cuts deeper at first.** The machines make up for the cooling that still runs as before, and get that
   power back as the chillers slow down.
2. **It lets the water get a little warmer.** If the operator allows it, the chillers do less at once and
   the water takes up the heat. Afterwards it is cooled down slowly, and only while the site stays below its
   earlier peak.
3. **It learns the size of the effect.** On a hot day chillers need more power for the same heat. Ebb compares
   the expected power with the measured one all day long, and plans with the result.

## What it changes

1,000 GPUs answer [recorded requests](assumptions.md#traffic) and 512 more train. The grid asks the whole site
for a cut that lasts an hour, at ten different hours of five days. **This is simulated**, and [what is measured
about the building and what is assumed](assumptions.md#power-losses-and-cooling) is listed.

| Cut | Ebb | Ebb, water as cold as always | Without knowing about the delay |
| ---: | ---: | ---: | ---: |
| 10% | **10 of 10** | 10 of 10 | 0 of 10, 1.0% too high |
| 20% | **10 of 10** | 10 of 10 | 0 of 10, 3.0% too high |
| 30% | **10 of 10** | 10 of 10 | 0 of 10, 5.5% too high |
| 40% | **10 of 10** | 6 of 10, 2.3% too high | 0 of 10, 8.8% too high |

*Kept* means that no five minutes were above the limit, from one minute after the start to the end. The last column
is the same controller, but it takes it that losses and cooling always need the same share of the power. The numbers
behind the commas are the worst five minutes.

- Ebb reached the limit within 35 seconds, and urgent requests took at most 1.08 times as long.
- With water as cold as always, the machines have to make up for the chillers alone. In the first ten minutes they
  used 1% to 5% less than at the end of the event. For a cut of 40% that was not always enough.
- After the event the highest minute was at most 1.4% above the highest one before. Without any event it would
  have been 1.1% above, because traffic was rising at that hour.

Repeat it, which takes about an hour on two processor cores, or try a single event:

```sh
python experiments/cooling_events.py data/replays/azure-2024.ebbr build/cooling-events.csv
ebb event --building --training 1 --cut 30%
```

## In a real data center

Tell the gateway about the building in [its settings](../examples/gateway.toml), or in the [Helm
chart](kubernetes.md) under `building`. The one number that it needs is the most that all machines draw.

From then on Ebb estimates losses and cooling with the same model as in the simulation, delay included. It is
better to measure them. The building management system can report every five seconds or so:

```sh
curl -H "Authorization: Bearer $EBB_BUILDING_KEY" -H "Content-Type: application/json" \
  -d '{"cooling_watts": 5200, "losses_watts": 1900}' http://ebb:8080/ebb/building
```

The answer says how much warmer than usual the cooling water may be right now:

```json
{"warmer_kelvin": 3.0}
```

- **Ebb never controls the cooling itself.** It only gives this permission, up to `most_warmer_kelvin`. That is
  0 unless you change it, and then the water stays as cold as always.
- **The building has to be safe without Ebb.** If the gateway does not answer, the cooling should go back to
  its usual temperature by itself, and its own alarms and limits should always come first.
- **If the reports stop** for 30 seconds, Ebb estimates again and takes the permission back.

`GET /ebb/status` shows all of this under `building`, and `/metrics` has `ebb_cooling_watts`,
`ebb_losses_watts` and `ebb_cooling_warmer_kelvin`.

## What has not been tested

No real building has been connected yet. Real chillers often slow down later than they speed up, and stop below
a certain load instead of slowing down further. The weather can change during an event. The measured power corrects
such errors every second, as long as the building reports it.
