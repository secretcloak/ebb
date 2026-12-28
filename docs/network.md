# A power network to test on

Until here Ebb looked at one data center. But the reason for a power cut is usually outside of it: a line fails,
and the ones that are left have to carry its power. To show what a promise is worth there, Ebb has a model of a
whole region with its power plants, lines and substations.

## The region

[ACTIVSg200](https://electricgrids.engr.tamu.edu/electric-grid-test-cases/activsg200/) is a test network from
researchers at Texas A&M and Illinois. It covers central Illinois with 200 buses in 111 substations, 245 lines and
transformers, and 49 generators. It is **synthetic**: it behaves like a real network, but no line in it exists,
because the real ones are not public. The data comes with the demand in every hour of a year, up to 2.2 GW.

The original has the name of a town for every substation, but no positions. Ebb places them where those towns are.
[`data/networks/illinois-200.json`](../data/networks/illinois-200.json) has everything in one file, made by
[`build_network.py`](../experiments/build_network.py).

## The solver

`ebb.network` finds out how the power flows: the voltage at every bus and the load of every line, with the
complete equations for alternating current. It is part of the C++ engine and needs no library, so it can run in
the browser as well.

- It follows how generators work: they hold their voltage until they reach their reactive limits.
- All plants share the losses and any difference, as they do in reality, instead of a single one that does.
- The large matrices stay the same while only the demand changes, so they are taken apart once. One solution takes
  about half a millisecond, so every single failure in this network can be checked in about a tenth of a second.

**Check:** the authors publish their own solution, made with the commercial tool PowerWorld. Ebb's agrees within
0.02 MW on every line, and within 0.00005 of the usual voltage at every bus. This is
[a test](../tests/test_network.py) that runs with every change.

```python
from pathlib import Path

from ebb.network import read

region = read(Path("data/networks/illinois-200.json"))
flow = region.network().flow([plant.usual for plant in region.plants])
print(flow.losses, max(flow.mva))
```

## What it leaves out

It finds the steady state after a change, not the first seconds with their swings. All three phases carry the same.
Transformers keep their ratio, and switched capacitors stay as they are in the data.

## Credit

A. B. Birchfield, T. Xu, K. M. Gegner, K. S. Shetye and T. J. Overbye, "Grid Structural Characteristics as
Validation Criteria for Synthetic Networks", *IEEE Transactions on Power Systems*, 2017,
[doi:10.1109/TPWRS.2016.2616385](https://doi.org/10.1109/TPWRS.2016.2616385). The network is shared under
[CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
