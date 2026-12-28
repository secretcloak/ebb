# A battery for the first seconds

Slowing GPUs, putting servers to sleep and pausing training takes a few seconds. A battery needs
less than one. So Ebb uses a battery next to the machines as a bridge: it covers whatever the site still draws
above the limit, and gets back to nothing as the machines go down.

The machines still go all the way. A battery that carried the whole cut would be empty after minutes, and the
site would jump back up in the middle of the event.

- **It also catches what comes later**, such as a sudden burst of requests.
- **It helps with cooling**, which [follows the machines minutes later](cooling.md). With a battery the
  machines need not make up for that.
- **It is charged again after the event**, at half its power at most, and only while the site stays below its
  earlier peak.

## What it changes

1,000 GPUs answer [recorded requests](assumptions.md#traffic) and 512 more train, with cooling and power losses.
The grid asks the whole site for a cut that lasts an hour, at ten different hours of five days. The battery can
give all of its power for 15 minutes. **This is simulated**, and [what is measured about the battery and what is
assumed](assumptions.md#battery) is listed.

TABLE

Repeat it, or try a single event:

```sh
python experiments/battery_events.py data/replays/azure-2024.ebbr build/battery-events.csv
ebb event --building --training 1 --battery 250 --cut 30%
```

## In a real data center

A battery has controls of its own, which already know how to keep the power at a meter below a level. Ebb only
tells them the level. Describe the battery in [the settings](../examples/gateway.toml) or in the [Helm
chart](kubernetes.md) under `battery`. Then its controls report about once a second:

```sh
curl -H "Authorization: Bearer $EBB_BATTERY_KEY" -H "Content-Type: application/json" \
  -d '{"watts": 40, "left_watt_hours": 1900, "full": true}' http://ebb:8080/ebb/battery
```

`watts` is what the battery adds to the power of the site, so it is less than zero while it helps. The answer
has two levels for the power at the meter of the site:

```json
{"cover_above_watts": 28140.0, "charge_below_watts": 0.0}
```

- **`cover_above_watts`**: give what the site draws above this. `null` means that no help is needed.
- **`charge_below_watts`**: charge with what is free below this.

The levels hardly change between the beginning and the end of an event, so the controls can follow the meter by themselves, much
faster than messages could go back and forth.

- **If the gateway does not answer**, the controls should do nothing after 30 seconds: neither give nor charge.
- **If the reports stop** for 30 seconds, Ebb plans without the battery.
- **Keep what an emergency needs.** If this battery also protects the machines from a power failure, report only
  the energy above that reserve as `left_watt_hours`.

`GET /ebb/status` shows all of this under `battery`, and `/metrics` has `ebb_battery_watts` and
`ebb_battery_left_watt_hours`.

## What has not been tested

No real battery has been connected yet. The message about an event reaches the controls with their next report, so
if they report every second, their help can come up to two seconds after the event begins.
