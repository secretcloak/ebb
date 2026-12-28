# The link to the grid operator

[OpenADR](https://www.openadr.org) is the open standard that grid operators and utilities use to ask
their customers for less power. The gateway speaks version 3.1. It fetches events from the grid
operator's server, follows them and reports what the site did.

## Try it

This adds a practice grid operator to the [gateway without a GPU](gateway.md#try-it-without-a-gpu).
Both secrets can be any text.

```sh
export EBB_GRID_STAFF_SECRET=... EBB_GRID_SITE_SECRET=...
ebb stand-ins &
ebb grid serve &
ebb gateway --stand-ins http://127.0.0.1:9000 --grid http://127.0.0.1:8090 &
ebb traffic http://127.0.0.1:8080 &
```

After a minute, ask the site to stay below 15 kW for five minutes. It hears about it within ten
seconds. When the time is over, read its report:

```sh
ebb grid call 15 --minutes 5
ebb grid reports
```

`ebb grid call 15 12 --minutes 30` asks for two half hours with different limits, `--notice 60` gives an
hour's warning, and `ebb grid cancel` ends an event.

## With a real grid operator

Add an `[openadr]` table to the configuration, as in
[`examples/gateway.toml`](../examples/gateway.toml). The grid operator gives you the address, the client
id and the secret. The gateway refuses to send the secret over a connection that is not encrypted,
unless it stays on the same machine.

The gateway asks for news every ten seconds, so no port has to be open to the outside. If the gateway
has a public address, set `callback_url` and the server can tell it about an event at once. Such a
message only makes the gateway ask sooner. Nobody can start an event by faking one.

## What the gateway understands

| In the event | What it means here |
| --- | --- |
| `IMPORT_CAPACITY_LIMIT` | The most power that the site may draw |
| `DISPATCH_SETPOINT` | The same. Ebb does not raise its power to reach a set point |
| `DISPATCH_SETPOINT_RELATIVE` | A change from the site's usual power, in kW or percent |
| Several intervals, or several values in one | Each limit applies in its turn |
| `randomizeStart` | The site starts at a random moment in that range |
| `priority` | The most important event wins. Among equals, the lowest limit wins |
| An event is changed or deleted | The site follows within one poll |

An event may ask for a report with the average or peak power (`DEMAND` or `READING`), the energy used
(`USAGE`) and `OPERATING_STATE`. Each interval also says whether all of its readings came from meters.
Price signals and other kinds of events are ignored.

## What it does when things go wrong

- **The connection is lost during an event.** The event goes on as last heard. The gateway keeps trying.
- **An event makes no sense**, for example a negative limit or intervals that overlap. The gateway
  refuses it, says so in its log and follows the others. It never guesses.
- **The limit is above what the site draws anyway.** Nothing changes, unless power comes close to it.
- **The grid operator's server withdraws the access token.** The gateway gets a new one.
- **The report cannot be delivered.** The gateway tries again until the server takes it or refuses it.

## How it was tested

The tests run the gateway against the practice server over HTTP. They compare every message, in both
directions, with the [official description](../tests/data/README.md) of OpenADR 3.1.0. That shows that
both sides follow the standard's format. It is not a certification by the OpenADR Alliance, and the
gateway has not yet met another company's server.

The official description contradicts itself in one place: it demands two different names for the type
of a stored site. The [test](../tests/openadr_schema.py) explains how it deals with that.
