# Training jobs

A data center that trains models has a large load that nobody waits for. During a grid event Ebb slows
training down or pauses it, so that people who wait for an answer notice less of the cut. A paused job
goes on afterwards from where it stopped, and no finished step is lost.

## In a simulated data center

1,000 GPUs answer [recorded requests](assumptions.md#traffic), and 512 more run two training jobs. The
grid asks the whole site for a cut that lasts an hour, at ten different hours of five days. **All of this is
simulated**, and [the numbers behind the training jobs](assumptions.md#training-jobs) come from published
measurements.

| Cut | Kept | Kept if training goes on untouched | Slowest 1% of urgent requests | Job furthest behind, after an hour |
| ---: | ---: | ---: | ---: | ---: |
| 10% | **10 of 10** | 10 of 10 | 1.00x | 0 to 2 min |
| 20% | **10 of 10** | 6 of 10 | 1.02x | 5 to 39 min |
| 30% | **10 of 10** | 0 of 10 | 1.02x | 60 min |
| 40% | **10 of 10** | 0 of 10 | 1.02x | 60 min |
| 50% | **6 of 10** | 0 of 10 | 1.22x | 60 min |

The cut was always reached within 13 seconds, no training step had to be done twice, and there was no new
peak afterwards. In the four events of 50% that failed, Ebb reported during the event that it was falling
short.

From a cut of 30% on, at least one job stood still for the whole hour. That is more than the grid
asked for in some cases, because this controller only knows a few levels: it cannot pause a job for
twenty minutes and then the other one. A controller that plans ahead can, and is the next step.

Repeat it, which takes about ten minutes on four processor cores, or try a single event:

```sh
python experiments/training_events.py data/replays/azure-2024.ebbr build/training-events.csv
ebb event --training 2 --cut 40%
```

## How Ebb decides

All GPUs of a training job work in step, so slowing or stopping one of them stops them all. Ebb treats a
job as one piece, and goes through these levels until the rest of the cut costs flexible requests a wait
and nothing more:

1. Limit the power of all training GPUs to 600, 500 and then 400 W. At 400 W a job still runs at 82% of
   its speed.
2. Pause the jobs, the least important one first.

Only when all jobs are paused are standard and then urgent requests slowed, as [the first
controller](first-controller.md) does it. When there is power to spare for five minutes, the last level is
taken back.

## Make a PyTorch job take part

```python
from ebb.training import GridFriendly

grid = GridFriendly("my-model", save, url="http://ebb:8080", key=os.environ["EBB_TRAINING_KEY"])
for batch in batches:
    train(batch)
    grid.after_step()
```

`save` is the function with which the script writes its checkpoint. On a normal day `after_step` returns at
once. When the grid needs the power, it calls `save`, waits with the model still in the GPUs' memory, and
returns when the event is over.

- **With several processes**, call it in each of them. They agree on the step after which they stop.
- **If the gateway falls silent**, training goes on. A job that is paused then waits until a minute after
  the event should have ended.
- **If the job crashes while it waits**, nothing is lost, because it saved first. When it starts again, it
  goes on from that checkpoint, and pauses again if the event is still on.

[`examples/train.py`](../examples/train.py) is a complete script. It saves everything that the next step
depends on, including the random numbers. [A test](../tests/test_train_example.py) trains its small language
model twice through a real gateway: once undisturbed, and once with a grid event in the middle, during
which the process is also killed. **The weights at the end are the same, bit for bit.** That test runs on a
processor. Many GPU operations are not repeatable to the last bit, with or without Ebb.

Try it with [four simulated servers](../examples/training.toml) and [PyTorch](https://pytorch.org):

```sh
pip install -e '.[gateway]' torch
export EBB_OPERATOR_KEY=change-me
ebb stand-ins --servers 4 &
ebb gateway --config examples/training.toml &
python examples/train.py --ebb http://127.0.0.1:8080 --checkpoint build/writer.pt --steps 3000 &
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" -H "Content-Type: application/json" \
  -d '{"watts": 7000, "minutes": 1}' http://127.0.0.1:8080/ebb/event
curl -H "Authorization: Bearer $EBB_OPERATOR_KEY" http://127.0.0.1:8080/ebb/status
```

## In a real data center

[`examples/gateway.toml`](../examples/gateway.toml) shows the settings of a job, and the
[Helm chart](kubernetes.md) has them under `training`. A job needs machines of its own: Ebb cannot yet
handle a machine that trains and answers requests at the same time.

[The agent](kubernetes.md#the-agent) on each machine measures its power and limits what its GPUs may draw.
Without agents Ebb estimates the power from what the job says, and can pause it but not slow it.

`GET /ebb/status` lists every job with its state, power, limit and steps. `/metrics` has
`ebb_training_watts`, `ebb_training_paused` and `ebb_training_steps`.

## What has not been tested

Ebb has not paused a job on real GPUs yet. Two things could differ there: how long a large job takes to
save its checkpoint, which delays the cut by as much, and how much a loaded machine draws while it waits.
The second one is a setting, and Ebb corrects itself by the measured power.
