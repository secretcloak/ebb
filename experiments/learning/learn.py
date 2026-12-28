"""Trains the learning controller with PPO.

    python experiments/learning/learn.py data/replays/azure-2024.ebbr build/learned.pt

Thousands of simulated events run side by side. The policy sees what an operator sees, and the
traffic forecast. Every minute it chooses how many training jobs stand still, how much the battery
gives, how warm the water may get and how many flexible requests wait. It is rewarded for GPU time
that is not lost. Hours near those of the final comparison are never used.
"""

from __future__ import annotations

import argparse
import time
from pathlib import Path

import torch
from torch import nn
from world import JOBS, MINUTES, World, learning_minutes, read_traffic

SCALE = 40.0  # Costs are divided by this, so that the numbers are around one.


def layers(inputs: int, outputs: int, last: float) -> nn.Sequential:
    net = nn.Sequential(
        nn.Linear(inputs, 128), nn.Tanh(), nn.Linear(128, 128), nn.Tanh(), nn.Linear(128, outputs)
    )
    for layer in net:
        if isinstance(layer, nn.Linear):
            nn.init.orthogonal_(layer.weight, 2**0.5)
            nn.init.zeros_(layer.bias)
    with torch.no_grad():
        net[-1].weight *= last
    return net


def shares(raw: torch.Tensor) -> torch.Tensor:
    """From 0 to 1, and both ends can be reached."""
    return torch.clamp(1.1 * torch.sigmoid(raw) - 0.05, 0, 1)


class Policy(nn.Module):
    """Chooses the number of paused jobs, and three settings between 0 and 1."""

    def __init__(self) -> None:
        super().__init__()
        self.act = layers(World.observations, JOBS + 1 + World.settings, 0.01)
        self.value = layers(World.observations, 1, 1.0)
        self.spread = nn.Parameter(torch.full((World.settings,), -0.7))
        with torch.no_grad():  # At first: pause nothing, use the stores, hold nothing back.
            self.act[-1].bias[:] = torch.tensor([1.0, 0.0, -1.0, -1.0, 1.0, -2.0])

    def parts(
        self, seen: torch.Tensor
    ) -> tuple[torch.distributions.Categorical, torch.distributions.Normal]:
        out = self.act(seen)
        pauses = torch.distributions.Categorical(logits=out[:, : JOBS + 1])
        return pauses, torch.distributions.Normal(out[:, JOBS + 1 :], self.spread.exp())

    def best(self, seen: torch.Tensor) -> tuple[torch.Tensor, torch.Tensor]:
        """Without any chance."""
        out = self.act(seen)
        return out[:, : JOBS + 1].argmax(dim=1), shares(out[:, JOBS + 1 :])


def draw(starts: torch.Tensor, count: int) -> tuple[torch.Tensor, torch.Tensor]:
    return starts[torch.randint(len(starts), (count,))], 0.05 + 0.5 * torch.rand(count)


@torch.no_grad()
def examine(policy: Policy, world: World, starts: torch.Tensor, cut: float) -> float:
    """The average cost of an event in GPU-hours, without any chance in the choices."""
    seen = world.reset(starts, torch.full((world.count,), cut))
    total = torch.zeros(world.count)
    for minute in range(MINUTES):
        total += world.step(*policy.best(seen))
        if minute + 1 < MINUTES:
            seen = world.observe()
    return float(total.mean())


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("replay", type=Path)
    parser.add_argument("output", type=Path)
    parser.add_argument("--rounds", type=int, default=600)
    parser.add_argument("--worlds", type=int, default=2048)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()
    torch.manual_seed(args.seed)
    traffic = read_traffic(args.replay)
    starts = learning_minutes(len(traffic.work))
    held_out = starts[torch.randperm(len(starts))[:512]]
    world, exam = World(traffic, args.worlds), World(traffic, len(held_out))
    policy = Policy()
    optimizer = torch.optim.Adam(policy.parameters(), lr=3e-4, eps=1e-5)
    began = time.time()
    for turn in range(args.rounds):
        share = 1 - turn / args.rounds
        optimizer.param_groups[0]["lr"] = 3e-4 * share + 2e-5
        seen = world.reset(*draw(starts, args.worlds))
        memory = []
        with torch.no_grad():
            for minute in range(MINUTES):
                pauses, settings = policy.parts(seen)
                paused, raw = pauses.sample(), settings.sample()
                chance = pauses.log_prob(paused) + settings.log_prob(raw).sum(dim=1)
                reward = -world.step(paused, shares(raw)) / SCALE
                memory.append((seen, paused, raw, chance, reward, policy.value(seen)[:, 0]))
                if minute + 1 < MINUTES:
                    seen = world.observe()
        rewards = torch.stack([m[4] for m in memory])
        values = torch.stack([m[5] for m in memory] + [torch.zeros(args.worlds)])
        gains = torch.zeros_like(rewards)
        ahead = torch.zeros(args.worlds)
        for minute in reversed(range(MINUTES)):
            surprise = rewards[minute] + values[minute + 1] - values[minute]
            ahead = surprise + 0.97 * ahead
            gains[minute] = ahead
        returns = (gains + values[:-1]).flatten()
        gains = gains.flatten()
        gains = (gains - gains.mean()) / (gains.std() + 1e-6)
        seen_all, paused_all, raw_all, chance_all = (
            torch.cat([m[i] for m in memory]) for i in range(4)
        )
        for _ in range(4):
            for batch in torch.randperm(len(gains)).split(8192):
                pauses, settings = policy.parts(seen_all[batch])
                chance = pauses.log_prob(paused_all[batch])
                chance = chance + settings.log_prob(raw_all[batch]).sum(dim=1)
                ratio = (chance - chance_all[batch]).exp()
                gain = gains[batch]
                better = torch.minimum(ratio * gain, ratio.clamp(0.8, 1.2) * gain).mean()
                wrong = nn.functional.smooth_l1_loss(
                    policy.value(seen_all[batch])[:, 0], returns[batch]
                )
                variety = pauses.entropy().mean() + settings.entropy().sum(dim=1).mean()
                loss = 0.5 * wrong - better - 0.003 * share * variety
                optimizer.zero_grad()
                loss.backward()
                nn.utils.clip_grad_norm_(policy.parameters(), 0.5)
                optimizer.step()
        if turn % 25 == 24 or turn == args.rounds - 1:
            costs = [examine(policy, exam, held_out, cut) for cut in (0.1, 0.2, 0.3, 0.4, 0.5)]
            shown = " ".join(f"{cost:6.0f}" for cost in costs)
            print(f"{turn + 1:5} {time.time() - began:6.0f} s  {shown}  GPU-hours", flush=True)
            torch.save(policy.state_dict(), args.output)


if __name__ == "__main__":
    main()
