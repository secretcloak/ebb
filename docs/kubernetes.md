# Ebb in Kubernetes

One Helm chart installs two things: the [gateway](gateway.md), in [two copies](copies.md), and a small
agent on every machine with GPUs. Your AI servers stay as they are. The gateway finds their pods by label, and notices within a
second when one starts, stops or fails.

```
 apps ──► gateway ──► vLLM pods          power, clocks
              │                               │
              └──────────► agent on each machine ──► GPUs and processors
              │
              └──────────► the grid operator's OpenADR 3 server
```

## Try it without a GPU

You need Docker, [kind](https://kind.sigs.k8s.io), [Helm](https://helm.sh) and kubectl. This makes a
cluster of four machines, each with a simulated AI server and four simulated GPUs. The gateway, the
agents and Kubernetes are real.

```sh
docker build -t ebb:test -f deploy/gateway.Dockerfile .
docker build -t ebb-agent:test -f deploy/agent.Dockerfile .
kind create cluster --name ebb --config deploy/test/kind.yaml
kind load docker-image --name ebb ebb:test ebb-agent:test
helm install ebb deploy/chart -n ebb --create-namespace -f deploy/test/values.yaml --wait
```

Send it recorded traffic, and after a minute ask it to stay below 7.5 kW for five minutes:

```sh
kubectl -n ebb port-forward svc/ebb 8080:80 &
ebb traffic http://127.0.0.1:8080 --scale 0.16 &
kubectl -n ebb exec deploy/ebb-practice-grid -- ebb grid call 7.5 --minutes 5
```

![The dashboard during a grid event](dashboard.png)

The dashboard comes with the chart. To see it in the practice cluster:

```sh
kubectl -n ebb create configmap ebb-dashboard --from-file deploy/chart/files/dashboard.json
kubectl apply -f deploy/test/monitoring.yaml
kubectl -n ebb port-forward deploy/monitoring 3000    # then open http://127.0.0.1:3000
```

[The same cluster is tested](../deploy/test/test_in_kubernetes.py) on every change: the grid operator
calls an event, and halfway through a server is killed. Power has to stay below the limit, Kubernetes
has to replace the server, and only answers that the dead server had begun may be lost.

## With your own servers

There are no published images yet, so build both and push them to your registry. Then say which pods
run vLLM:

```yaml
# values.yaml
servers: { labels: app=vllm, namespace: ai, protect: true }
gateway: { image: { repository: registry.example.com/ebb } }
agent: { image: { repository: registry.example.com/ebb-agent } }
```

[`values.yaml`](../deploy/chart/values.yaml) explains every setting. Three of them matter most:

- **Start vLLM so that it can sleep**, with `--enable-sleep-mode` and `VLLM_SERVER_DEV_MODE=1`. Without
  that, Ebb can only slow its GPUs down.
- **`servers.protect`** lets nobody but the gateway reach the servers. vLLM's sleep and wake-up
  addresses have no password, so they need this or something like it. Your network plugin has to support
  NetworkPolicy.
- **`agent.runtimeClassName`** is `nvidia`, as the NVIDIA GPU Operator sets it up.

If the cluster also trains models, list the jobs under `training`, and Ebb can [slow or pause
them](training.md) before any request has to wait. If the limit of the grid counts for cooling and power
losses too, fill in [`building`](cooling.md#in-a-real-data-center). [`battery`](battery.md#in-a-real-data-center)
is for a battery next to the machines.

Run one AI server on each machine if you can. If two share a machine, the agent cannot slow or measure
one without the other, so the machine is only as slow as the more urgent of the two allows.

## The agent

The agent is a small Go program. It adds up the energy counters of all NVIDIA GPUs and of the
processors. When the gateway asks, it limits the clocks of GPUs that answer requests, and the power of
GPUs that train.

- **It never reports half a machine.** If one counter fails, it gives no reading at all, because a sum
  with a part missing looks just like a cut in power. The gateway then estimates, and the report to the
  grid operator says so.
- **It never leaves GPUs slow.** If the gateway falls silent for a minute, if the agent stops, or if it
  starts after a crash, the GPUs go back to full speed.
- **It needs root and `SYS_ADMIN`**, because NVIDIA's driver lets nobody else slow a GPU. The gateway
  has neither. It may list pods and change one record, the one that says which copy steers.
- **It cannot see everything.** Fans, network cards and power supplies have no counter. Compare it with
  the machine's own power meter once, and put the difference in `agent.otherWatts`.

It has been tested against a [stand-in](../agent/fake-nvml/nvml.c) for NVIDIA's library, not yet
against a real GPU.

## Watching it

`monitoring.podMonitor`, `monitoring.alerts` and `monitoring.dashboard` connect Ebb to the Prometheus
Operator and Grafana. There are seven [alerts](../deploy/chart/files/alerts.yaml):

| Alert | Means |
| --- | --- |
| `EbbPromiseAtRisk` | Power is above the limit that the grid asked for |
| `EbbTargetOutOfReach` | Even the deepest allowed cut would not be enough |
| `EbbNoServers` | No AI server can take requests |
| `EbbServerBroken` | A server has not answered for five minutes |
| `EbbPowerIsEstimated` | A machine is not measured |
| `EbbGridOperatorSilent` | A new grid event would go unnoticed |
| `EbbNobodySteers` | Requests are answered, but a grid event would not be followed |
