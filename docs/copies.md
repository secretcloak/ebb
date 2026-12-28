# Several copies of the gateway

A gateway that fails takes every AI request down with it, and during a grid event it takes the promise
to the grid down too. So Ebb runs two copies, or more. All of them answer requests. One of them
steers: it decides which servers sleep and how fast the GPUs run, and it talks to the grid operator.

```
 apps ──► copy A (steers) ──► AI servers, agents, grid operator
   │          │   ▲
   │   orders │   │ what I am doing, and a promise to keep still
   │          ▼   │
   └────► copy B ──────────► AI servers
```

If the copy that steers fails, another one takes over within a few seconds. In the meantime the
servers simply stay as they are, so power stays low.

## Who steers

Two gateways that steer at once would undo each other's work, or put a server to sleep that the other
is using. The right to steer comes from either of two places:

- **A record in Kubernetes**, a [Lease](https://kubernetes.io/docs/concepts/architecture/leases/),
  names the copy. The copy renews it twice a second. Once it has not changed for three seconds,
  another copy may put its own name there. Kubernetes lets only one of them succeed.
- **The other copies.** With every order they receive, they promise not to take over for three seconds.
  If all of them have promised, the copy goes on steering, even when Kubernetes itself is down.

The copy that steers gives up after 80% of the time that the others wait. It counts from when it asked,
they count from when they heard. Nobody compares clocks with anybody else, so wrong clocks do no harm.

Before a copy takes over, it also asks all others whether they know of one that steers. A copy that does
not answer may be frozen, and could wake up and go on. So it has to be silent for three seconds in a row
first, and a copy that wakes up after a longer sleep gives up by itself.

Each takeover has a higher number. The copies and the agents refuse orders with a lower number than they
have seen, and a copy that is refused stops steering.

## What the others know

About once a second, and at once when something changes, the copy that steers sends the others:

- what each server is for, which decides where urgent and patient requests go
- how many held requests each copy may let go
- its whole memory: the promise, the power so far, the controller's state and the grid operator's events

They answer with what they are doing. A server is put to sleep only when every copy has confirmed that
it sends no more work there and has none left on it.

A new copy takes no requests before it has received its first orders, because it could not know which
servers to leave alone.

So the copy that takes over does not start from nothing. It goes on with the same event, the same limit
and the same end, and later it sends the grid operator one report about the whole event.

## What is lost

- **Answers that the dead copy was passing on.** The app sees a broken connection and has to ask again.
  Requests at the other copies notice nothing. The dead copy's held requests are lost too.
- **A report can arrive twice**, if a copy fails between sending it and telling the others.
- **If all copies fail at once**, a grid event that came over OpenADR is found again. One that was
  started by hand with `/ebb/event` is forgotten.

A copy that is told to stop, for example during an upgrade, hands over first and finishes its answers.

## Settings

```yaml
gateway:
  copies: 2
  leaseSeconds: 3
```

A shorter time means a faster takeover, but a busy machine that pauses a copy for longer than that
causes one that nobody needed. Two metrics tell what happens: `ebb_leading` is 1 at the copy that steers,
and `ebb_takeovers` counts. The alert `EbbNobodySteers` fires if no copy has steered for 30 seconds.

## How it is tested

**In a real cluster.** On every change, [a test](../deploy/test/test_in_kubernetes.py) kills the program of
the copy that steers with `kill -9`, 80 seconds into a grid event. In one such run another copy steered
after 3.3 seconds. The limit was 7.5 kW, and the average over the rest of the event was 7.0 kW. All 2,122
requests went through the other copy, and none failed. The servers and their GPUs are simulated there. The
gateway, the agents and Kubernetes are real.

**With real processes.** [These tests](../tests/test_copies.py) start three copies. They kill the one that
steers, freeze it and wake it up again, stop it politely, and take Kubernetes away.

**In every possible order.** Tests try a few orders of events. Two small [models](../models) in TLA+, the
language that Amazon uses to check its cloud services, describe the rules above, and a program goes through
all orders: messages that are late or lost, copies that freeze, crash and start again, and a Kubernetes that
does not answer. They ask two questions. Do two copies ever steer at once? Is a server ever put to sleep
while another copy uses it?

The tests had passed for the first version of these rules. The models found four faults in it:

| What had to happen | What went wrong | The rule now |
| --- | --- | --- |
| Kubernetes confirmed a takeover, but the answer arrived seconds late | The copy began to steer, although another one had taken over since | A late answer does not count |
| A copy without others froze while Kubernetes was away, and a new copy started | Both steered when the first one woke up | A copy that slept too long gives up |
| A copy asked a frozen one whether it steers, and took the silence for a no | The same | Only three seconds of silence are a no |
| A new copy started while a server was about to be put to sleep | It sent that server a request | A new copy waits for its first orders |

`python models/check.py tla2tools.jar` repeats the check, on every change too. It also leaves out each
rule in turn and shows what breaks without it, so none of them is there for nothing.

Bigger cases take too long for every change, so they were checked once, with `--more`: four takeovers in a row
(5.1 million states), finer steps of time (14.9 million) and three copies that may put a server to sleep (3.5
million). All of them hold.

**What the models do not show.** For the question who steers they cover two copies and up to four takeovers. They assume that copies
that work can reach each other. If the network splits so that one copy reaches Kubernetes and the other
does not, and they cannot reach each other either, both may steer for a moment. The agents then refuse the
older one, and that makes it stop. And they are models: that the code does the same is up to the tests.
