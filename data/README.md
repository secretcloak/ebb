# Data

`ebb data fetch` downloads the raw files into `data/raw`, which git ignores. Each file is checked
against a fixed SHA-256, so results always start from the same bytes. The checksums are in
[`python/ebb/sources.py`](../python/ebb/sources.py).

| Name | What it is | Size | Licence |
| --- | --- | --- | --- |
| `azure-code` | 16.8 million coding requests to Azure's AI service, 10 to 16 May 2024 | 692 MB | CC-BY 4.0 |
| `azure-conversation` | 27.3 million chat requests to Azure's AI service, 12 to 18 May 2024 | 1,135 MB | CC-BY 4.0 |
| `burstgpt-2` | ChatGPT and GPT-4 requests from a university campus, second period | 145 MB | CC-BY 4.0 |
| `burstgpt-3` | The same service, third period, 110 days | 232 MB | CC-BY 4.0 |

None of them contain any text. They hold only the time of each request and its size in tokens.

## Replay files

[`replays/azure-2024.ebbr`](replays/azure-2024.ebbr) is made from the two Azure traces by
`ebb replay build data/replays/azure-2024.ebbr`. The format is described in
[`python/ebb/replay.py`](../python/ebb/replay.py), and how closely it follows the raw traces in
[`docs/assumptions.md`](../docs/assumptions.md#traffic). It is shared under the same CC-BY 4.0 licence as
the traces.

## Power network

[`networks/illinois-200.json`](networks/illinois-200.json) is ACTIVSg200, a synthetic network of central Illinois
with the demand of a year. [`experiments/build_network.py`](../experiments/build_network.py) makes it from the copy
in [MATPOWER](https://matpower.org), and [this page](../docs/network.md) describes it. It is shared under the same
CC-BY 4.0 licence as the original.

## Credit

- Azure traces: J. Stojkovic, C. Zhang, Í. Goiri, J. Torrellas and E. Choukse,
  [DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency](https://arxiv.org/abs/2408.00741),
  HPCA 2025. Published in [AzurePublicDataset](https://github.com/Azure/AzurePublicDataset).
- BurstGPT: Y. Wang and others,
  [BurstGPT: A Real-world Workload Dataset to Optimize LLM Serving Systems](https://arxiv.org/abs/2401.17644).
  Published in [HPMLL/BurstGPT](https://github.com/HPMLL/BurstGPT).
- ACTIVSg200: A. B. Birchfield, T. Xu, K. M. Gegner, K. S. Shetye and T. J. Overbye,
  [Grid Structural Characteristics as Validation Criteria for Synthetic Networks](https://doi.org/10.1109/TPWRS.2016.2616385),
  IEEE Transactions on Power Systems, 2017. Published by
  [Texas A&M University](https://electricgrids.engr.tamu.edu/electric-grid-test-cases/activsg200/).

## Made by Ebb

`twin/deepest-cut.csv` holds the lowest power that the simulated fleet could hold in every five minutes
of the replay. [`experiments/deepest_cut.py`](../experiments/deepest_cut.py) makes it.

`twin/usual-power.csv` holds its power without any event
([`experiments/usual_power.py`](../experiments/usual_power.py)).

`results/grid-events.csv` and `results/grid-events-power.csv` hold the outcome of 198 simulated grid
events ([`experiments/grid_events.py`](../experiments/grid_events.py)). `results/settlement.csv` has the
scores of the longer ones ([`experiments/settlement.py`](../experiments/settlement.py)).

`results/gateway-event-power.csv` holds the power of the live gateway, second by second, through a grid
event in real time ([`experiments/gateway_event.py`](../experiments/gateway_event.py)).

`results/training-events.csv`, `results/cooling-events.csv`, `results/battery-events.csv` and
`results/planning-events.csv` hold simulated grid events for a whole site: with
[training jobs](../docs/training.md), with [cooling](../docs/cooling.md), with a
[battery](../docs/battery.md) and with [plans](../docs/planning.md). `results/learned-events.csv` holds the same
events with a [controller that learned by itself](../docs/learning.md).

`results/sharing-events.csv` holds events for two sites that [share their work](../docs/sharing.md) or do not
([`experiments/sharing_events.py`](../experiments/sharing_events.py)).

`results/hosting-capacity.csv` holds how large a data center may be at every place of the
[power network](../docs/hosting.md) ([`experiments/hosting_capacity.py`](../experiments/hosting_capacity.py)), and
`results/overload-events.csv` what happens there when each line fails
([`experiments/overload_events.py`](../experiments/overload_events.py)).

`results/pool-promises.csv` holds what four sites [promise together](../docs/pooling.md) and separately, and
`results/pool-events.csv` how some of these promises were carried out
([`experiments/pool_events.py`](../experiments/pool_events.py)).

`results/market-offers.csv` holds what six sites [offer](../docs/market.md) for a cut, `results/market-events.csv` how
these cuts were carried out, and `results/market-lies.csv` what sites earn if they ask for more or less
([`experiments/market_events.py`](../experiments/market_events.py)). `results/penalties.csv` holds what a site
promises at different penalties ([`experiments/penalties.py`](../experiments/penalties.py)).
