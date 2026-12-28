"""Who steers: rules that hold whatever fails."""

import random

import pytest
from ebb.gateway.claim import Claim


def test_a_silent_leader_is_replaced_after_it_has_stopped() -> None:
    first, second = Claim(3), Claim(3)
    first.win(1, asked=100, now=100)
    second.see("a", 0)  # Its clock shows something else.
    assert first.may_steer(102.3, ["second"])
    assert not second.may_take(2.9, [])
    assert not first.may_steer(102.5, ["second"])
    assert second.may_take(3, [])


def test_a_new_copy_waits_until_it_knows_better() -> None:
    claim = Claim(3)
    assert not claim.may_take(1e9, [])
    claim.see("a", 10)
    claim.see("b", 12)
    assert not claim.may_take(14, [])
    assert claim.may_take(15, [])


def test_promises_replace_the_record() -> None:
    first, second, third = Claim(3), Claim(3), Claim(3)
    first.win(4, asked=0, now=0)
    second.see("a", 0)
    third.see("a", 0)
    for other, name in ((second, "second"), (third, "third")):
        assert other.promise(4, 2)
        first.trust(name, 2)
    first.still_leads(2)
    assert first.may_steer(4, ["second", "third"])
    assert not second.may_take(4, [])
    # A copy that has not promised could be steering.
    assert not first.may_steer(4, ["second", "third", "fourth"])


def test_a_replaced_leader_is_refused() -> None:
    old, new, third = Claim(3), Claim(3), Claim(3)
    old.win(1, asked=0, now=0)
    new.win(2, asked=10, now=10)
    assert third.promise(2, 10)
    assert not third.promise(1, 11)
    assert not new.promise(1, 11)
    assert old.promise(2, 11)
    assert not old.leading


# The next three stories were found by the model checker, see models/Steering.tla.


def test_an_answer_that_comes_too_late_does_not_count() -> None:
    claim = Claim(3)
    assert not claim.win(1, asked=0, now=2.5)  # Somebody else may have taken over by now.
    assert not claim.leading
    assert claim.win(1, asked=0, now=2.3)


def test_a_copy_without_others_does_not_go_on_after_it_was_frozen() -> None:
    claim = Claim(3)
    claim.win(1, asked=0, now=0)
    for tenth in range(100):
        assert claim.still_leads(tenth / 10)  # Kubernetes does not answer, but it runs.
    assert claim.may_steer(12, [])
    # A new copy has asked it whether it steers, and got no answer for so long.
    assert not claim.may_steer(12.5, [])
    assert not claim.still_leads(12.5)
    assert not claim.leading


def test_a_copy_that_does_not_answer_may_still_steer() -> None:
    claim = Claim(3)
    claim.see("a", 0)
    claim.unanswered("other", asked=2.0, now=2.5)
    assert not claim.may_take(4, ["other"])
    claim.unanswered("other", asked=2.5, now=3.0)
    claim.answered("other")
    claim.unanswered("other", asked=3.1, now=4.5)
    claim.unanswered("other", asked=4.5, now=6.0)
    assert not claim.may_take(6.0, ["other"])
    claim.unanswered("other", asked=6.0, now=6.2)
    assert claim.may_take(6.2, ["other"])
    assert not claim.may_take(6.2, ["other", "another"])
    # It did not ask between 6 and 12, perhaps because it was frozen itself.
    claim.unanswered("other", asked=12, now=12.5)
    assert not claim.may_take(12.5, ["other"])
    claim.unanswered("other", asked=12.5, now=20)
    assert not claim.may_take(20, ["other"])


@pytest.mark.parametrize("seed", range(20))
def test_two_copies_never_steer_at_once(seed: int) -> None:
    """Copies die, start again, freeze, and lose messages, at random."""
    chance = random.Random(seed)
    names = ["a", "b", "c"]
    drift = {name: chance.uniform(-1e6, 1e6) for name in names}
    claims = {name: Claim(3) for name in names}
    frozen = dict.fromkeys(names, 0.0)
    holder, term, version = "", 0, 0
    steered = 0
    for step in range(20_000):
        now = step * 0.05

        def awake(name: str, now: float = now) -> bool:
            return now >= frozen[name]

        kubernetes = (step // 2000) % 3 != 2  # Out of order a third of the time.
        for name in names:
            claim, clock = claims[name], now + drift[name]
            if now < frozen[name]:
                continue
            if chance.random() < 0.0005:
                claims[name] = Claim(3)  # Started again, with nothing in mind.
                continue
            if chance.random() < 0.0005:
                frozen[name] = now + chance.uniform(0, 8)
                continue
            if chance.random() > 0.3:
                continue
            if claim.leading and not claim.still_leads(clock):
                continue
            asked = clock - chance.uniform(0, 1)  # The answer took this long.
            if kubernetes and chance.random() < 0.8:
                if claim.leading:
                    if holder == name and term == claim.term:
                        version += 1
                        claim.renew(asked)
                    else:
                        claim.lose(term)
                else:
                    claim.see(str(version), clock)
                    others = [other for other in names if other != name]
                    replies = {o: claims[o].bound(now + drift[o]) for o in others if awake(o)}
                    for other in others:
                        if other in replies:
                            claim.answered(other)
                        else:
                            claim.unanswered(other, clock - 0.3, clock)
                    silent = [other for other in others if other not in replies]
                    if claim.may_take(clock, silent) and not any(replies.values()):
                        holder, term, version = name, max(term, claim.term) + 1, version + 1
                        claim.win(term, asked, clock)
            if claim.leading:
                for other in names:
                    reachable = other != name and awake(other) and chance.random() < 0.9
                    if reachable and claims[other].promise(claim.term, now + drift[other]):
                        claim.trust(other, asked)
        steering = [
            name
            for name in names
            if claims[name].may_steer(now + drift[name], [o for o in names if o != name])
        ]
        assert len(steering) <= 1, (step, steering)
        steered += len(steering)
    assert steered > 10_000  # Somebody did steer, most of the time.
