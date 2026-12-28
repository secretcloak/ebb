"""Trains a small language model that steps back when the power grid needs it.

    python examples/train.py --ebb http://127.0.0.1:8080 --checkpoint build/model.pt

It learns to write like the documentation of this repository. Stop it at any moment and start it
again with the same command: it goes on from its last checkpoint. The weights that come out are the
same, bit for bit, whether it was interrupted or not. The lines marked with # Ebb are all that a
training script needs.
"""

from __future__ import annotations

import argparse
import hashlib
import os
from pathlib import Path

import torch
from ebb.training import GridFriendly, write_safely  # Ebb
from torch import nn

ROOT = Path(__file__).parents[1]
CONTEXT, WIDTH, HEADS, LAYERS, BATCH = 64, 96, 4, 3, 16


class Writer(nn.Module):
    """A transformer that predicts the next character."""

    def __init__(self) -> None:
        super().__init__()
        self.characters = nn.Embedding(256, WIDTH)
        self.places = nn.Embedding(CONTEXT, WIDTH)
        layer = nn.TransformerEncoderLayer(WIDTH, HEADS, 4 * WIDTH, 0.1, batch_first=True)
        self.layers = nn.TransformerEncoder(layer, LAYERS, enable_nested_tensor=False)
        self.head = nn.Linear(WIDTH, 256)

    def forward(self, text: torch.Tensor) -> torch.Tensor:
        length = text.shape[1]
        mask = nn.Transformer.generate_square_subsequent_mask(length)
        seen = self.characters(text) + self.places(torch.arange(length))
        return self.head(self.layers(seen, mask=mask, is_causal=True))


def fingerprint(model: nn.Module) -> str:
    """The same for two models only if every bit of their weights is the same."""
    digest = hashlib.sha256()
    for name, weights in model.state_dict().items():
        digest.update(name.encode())
        digest.update(weights.numpy().tobytes())
    return digest.hexdigest()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ebb", required=True, help="address of the gateway")
    parser.add_argument("--name", default="writer", help="the name of the job in Ebb's settings")
    parser.add_argument("--checkpoint", type=Path, required=True)
    parser.add_argument("--steps", type=int, default=600)
    parser.add_argument("--save-every", type=int, default=200)
    args = parser.parse_args()

    torch.manual_seed(1)
    torch.use_deterministic_algorithms(True)
    torch.set_num_threads(1)
    pages = [ROOT / "README.md", *sorted((ROOT / "docs").glob("*.md"))]
    text = torch.tensor(list(b"\n".join(page.read_bytes() for page in pages)))
    model = Writer()
    optimizer = torch.optim.AdamW(model.parameters(), lr=1e-3)
    schedule = torch.optim.lr_scheduler.CosineAnnealingLR(optimizer, args.steps)
    step = 0

    # Everything that the next step depends on, so also the random numbers: they pick the batches.
    if args.checkpoint.exists():
        found = torch.load(args.checkpoint, weights_only=True)
        model.load_state_dict(found["model"])
        optimizer.load_state_dict(found["optimizer"])
        schedule.load_state_dict(found["schedule"])
        torch.set_rng_state(found["random"])
        step = found["step"]
        print(f"going on after step {step}", flush=True)

    def save() -> None:
        state = {
            "model": model.state_dict(),
            "optimizer": optimizer.state_dict(),
            "schedule": schedule.state_dict(),
            "random": torch.get_rng_state(),
            "step": step,
        }
        write_safely(args.checkpoint, lambda file: torch.save(state, file))

    key = os.environ.get("EBB_TRAINING_KEY")
    grid = GridFriendly(args.name, save, url=args.ebb, key=key, steps=step)  # Ebb
    while step < args.steps:
        at = torch.randint(len(text) - CONTEXT - 1, (BATCH, 1)) + torch.arange(CONTEXT + 1)
        batch = text[at]
        guess = model(batch[:, :-1])
        loss = nn.functional.cross_entropy(guess.flatten(0, 1), batch[:, 1:].flatten())
        optimizer.zero_grad()
        loss.backward()
        optimizer.step()
        schedule.step()
        step += 1
        if step % 50 == 0:
            print(f"step {step}, loss {loss.item():.3f}", flush=True)
        grid.after_step()  # Ebb
        if step % args.save_every == 0:
            save()
            grid.saved()  # Ebb
    save()
    grid.close()
    print(f"weights {fingerprint(model)}", flush=True)


if __name__ == "__main__":
    main()
