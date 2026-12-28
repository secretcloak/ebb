# Evidence that a promise was kept

After an event, Ebb hands out a **receipt**: a file that lets anyone check whether the promised power
cut happened, without trusting the data center. [`checker`](../checker) reads it. The checker is a
separate program of about 300 lines. It is written in a different language from the code that makes
receipts, shares nothing with it, and needs only one thing that you must already trust: the grid
operator's public key.

```sh
node checker/cli.js receipt.json --grid-key ed4928c6...
```

```text
Genuine: every signature, reading and ledger entry adds up.
Meter:    8139770ea87d175f56a35466c34c7ecccb8d8a91b4ee37a25df60f5b8fc9b394
Promised: at most 536.7 kW for 30 minutes from 2024-05-14T19:00:00.000Z
Measured: 534.6 kW in the highest five minutes, 529.2 kW on average, from 180 readings
Reached:  within 20 seconds
KEPT
```

It needs Node 20 or later and no other packages. The [demo](https://secretcloak.github.io/ebb/) runs the
same file in the browser, and lets you try to forge a receipt.

## Who signs what

| Party | Signs | Statement |
| --- | --- | --- |
| Data center | Its promise, an hour ahead | Level, start, length, and the keys of the site and its meter |
| Grid operator | Its call on that promise | A hash of the promise, and the root of the ledger that it saw |
| Meter | Every ten seconds of energy | A number that goes up by one, the start, and the joules |

Statements are short lines of text, and the signature covers exactly those characters:

```text
ebb reading 1
number 41
start 1715599610
seconds 10
joules 3904113
```

They go into a ledger that can only grow. It is a Merkle tree as in
[RFC 6962](https://www.rfc-editor.org/rfc/rfc6962#section-2.1), the design behind the public logs of
web certificates. One hash, the root, stands for every statement so far and for their order.

## Why it holds

Each link is checked with something from the one before:

1. The operator's key checks the call.
2. The call names the promise by its hash. The site cannot swap in an easier promise afterwards.
3. The promise names the meter's key. The site cannot sign readings itself or bring another meter.
4. The readings are numbered and follow each other without gaps. None can be left out or repeated.
5. The call names the ledger's root at that moment. Nothing before it can be rewritten.

A receipt holds *every* entry from the promise to the end of the event, not a selection. If the site
made a second promise in between, the receipt shows it.

The verdict uses the rule from the [events](events.md): at or below the promised level
within 60 seconds, and in every five minutes after that. It works from ten-second readings, so it can
say "reached" a little later than the simulator, which looks at every second.

## Trying to cheat

[`experiments/tamper.js`](../experiments/tamper.js) plays a dishonest site that has its own key. After
each change it rebuilds the ledger and signs it again. It tries five cheats with every reading of
eight simulated events.

| Cheat, tried with every reading | Tried | Noticed |
| --- | ---: | ---: |
| Lower a reading by 1 joule | 1440 | 1440 |
| Lower it by 10% and sign it as the site | 1440 | 1440 |
| Leave it out | 1440 | 1440 |
| Put the reading before it in its place | 1440 | 1440 |
| Swap it with the next one | 1440 | 1440 |

The [checker's tests](../checker/tests/check.test.js) go further. They change every line and signature
of a receipt, forge the promise, replace the meter, cut the event short and feed in nonsense.

```sh
python experiments/receipts.py data/replays/azure-2024.ebbr data/results/grid-events.csv build/receipts
node experiments/tamper.js build/receipts/*.json
```

## What it cannot show

- **That the meter is honest.** A signature proves which meter spoke, not that it measured well. A
  real installation needs a certified meter that makes its own key and never gives it out. Here the
  meter is part of the simulation and uses a test key.
- **That the meter sees everything.** Load moved to another building, or a generator behind the meter,
  looks like a cut. The operator has to know what is behind the key it accepts.
- **What would have happened without the call.** The receipt proves the level that was reached, not how
  much power was given up. That needs a baseline, and baselines are estimates.
- **That anyone uses this today.** No grid operator signs its calls this way yet.
