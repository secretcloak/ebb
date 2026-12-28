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

## Credit

- Azure traces: J. Stojkovic, C. Zhang, Í. Goiri, J. Torrellas and E. Choukse,
  [DynamoLLM: Designing LLM Inference Clusters for Performance and Energy Efficiency](https://arxiv.org/abs/2408.00741),
  HPCA 2025. Published in [AzurePublicDataset](https://github.com/Azure/AzurePublicDataset).
- BurstGPT: Y. Wang and others,
  [BurstGPT: A Real-world Workload Dataset to Optimize LLM Serving Systems](https://arxiv.org/abs/2401.17644).
  Published in [HPMLL/BurstGPT](https://github.com/HPMLL/BurstGPT).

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
[battery](../docs/battery.md) and with [plans](../docs/planning.md).
