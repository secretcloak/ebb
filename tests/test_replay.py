import random
from dataclasses import replace
from pathlib import Path

import numpy as np
import pytest
from ebb._engine import Playback, Replay
from ebb.replay import BIN_SECONDS, PriorityMix, Traffic, encode, with_mix

START = 1_715_472_000  # A whole hour.


def traffic(name: str = "code", hours: int = 3, per_hour: int = 5000, offset: int = 0) -> Traffic:
    rng = np.random.default_rng(1)
    n = hours * per_hour
    seconds = np.sort(rng.uniform(0, hours * 3600, n))
    return Traffic(
        name=name,
        mix=PriorityMix(0.5, 0.2, 0.3),
        arrival_us=((START + offset + seconds) * 1e6).astype(np.int64),
        context_tokens=np.minimum(rng.lognormal(7, 1, n).astype(np.int64) + 1, 8000),
        generated_tokens=np.minimum(rng.lognormal(4, 1, n).astype(np.int64) + 1, 4000),
    )


def test_counts_survive_exactly() -> None:
    source = traffic()
    replay = Replay.parse(encode([source]))
    service = replay.services[0]
    assert (service.name, service.start) == ("code", START)
    assert service.mix == [0.5, 0.2, 0.3]
    bins = (source.arrival_us // 1_000_000 - START) // BIN_SECONDS
    assert np.array_equal(service.counts, np.bincount(bins))


def test_sizes_keep_the_totals_of_the_recording() -> None:
    source = traffic()
    replay = Replay.parse(encode([source]))
    played = Playback(replay, START, scale=20, seed=3).take_until(3 * 3600)
    for ours, theirs in (
        (played["context_tokens"], source.context_tokens),
        (played["generated_tokens"], source.generated_tokens),
    ):
        assert ours.mean() == pytest.approx(theirs.mean(), rel=0.03)
        assert np.percentile(ours, 95) == pytest.approx(np.percentile(theirs, 95), rel=0.06)


def test_encoding_is_repeatable() -> None:
    assert encode([traffic()]) == encode([traffic()])


def test_two_services_share_a_common_period() -> None:
    late = traffic("conversation", offset=3600)
    replay = Replay.parse(encode([traffic(), late]))
    assert replay.common_start == START + 3600
    assert START + 3 * 3600 - BIN_SECONDS <= replay.common_end <= START + 3 * 3600
    played = Playback(replay, replay.common_start).take_until(600)
    assert set(played["service"]) == {0, 1}


def test_damaged_files_are_refused_and_never_crash() -> None:
    good = encode([traffic(hours=1, per_hour=300)])
    rng = random.Random(2)
    for _ in range(3000):
        data = bytearray(good)
        for _ in range(rng.randint(1, 4)):
            data[rng.randrange(len(data))] = rng.randrange(256)
        try:
            Replay.parse(bytes(data[: rng.randint(1, len(data))]))
        except RuntimeError as error:
            assert str(error).startswith("replay:")


def test_impossible_inputs_are_explained() -> None:
    with pytest.raises(ValueError, match="add up to 1"):
        PriorityMix(0.5, 0.5, 0.5)
    source = traffic(hours=1, per_hour=10)
    source.context_tokens[0] = 70_000
    with pytest.raises(ValueError, match="70000 tokens"):
        encode([source])


def test_the_committed_replay_loads_and_covers_five_days() -> None:
    path = Path(__file__).parent.parent / "data/replays/azure-2024.ebbr"
    replay = Replay.parse(path.read_bytes())
    assert [service.name for service in replay.services] == ["code", "conversation"]
    assert replay.common_end - replay.common_start == 5 * 86400
    assert sum(int(service.counts.sum()) for service in replay.services) == 16_803_695 + 27_303_999


def test_priorities_can_be_changed_without_the_raw_traces() -> None:
    first, second = traffic(), traffic("conversation")
    other = PriorityMix(0.1, 0.2, 0.7)
    changed = with_mix(encode([first, second]), {"conversation": other})
    assert changed == encode([first, replace(second, mix=other)])
    with pytest.raises(ValueError, match="no service named chat"):
        with_mix(changed, {"chat": other})
