"""What an OpenADR 3 event means, checked against the examples and rules of the user guide."""

from typing import Any

import pytest
from ebb.openadr import Limits, parse_duration, parse_time, periods

T0 = parse_time("2026-07-01T14:00:00Z")
HOUR = 3600.0


def event(**fields: Any) -> dict[str, Any]:
    return {
        "id": "event-1",
        "programID": "44",
        "intervalPeriod": {"start": "2026-07-01T14:00:00Z", "duration": "PT30M"},
        "payloadDescriptors": [{"payloadType": "IMPORT_CAPACITY_LIMIT", "units": "KW"}],
        "intervals": [limit(0, 10.0), limit(1, 8.0)],
        **fields,
    }


def limit(number: int, value: Any, **period: str) -> dict[str, Any]:
    payload = {"type": "IMPORT_CAPACITY_LIMIT", "values": [value]}
    found: dict[str, Any] = {"id": number, "payloads": [payload]}
    return {**found, "intervalPeriod": period} if period else found


def spans(found: dict[str, Any], seen: float = T0) -> list[tuple[int, float, float]]:
    return [(p.interval, p.start - T0, p.end - T0) for p in periods(found, seen)]


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("PT0S", 0),
        ("PT1H", 3600),
        ("PT1H30M10.5S", 5410.5),
        ("P1DT2H", 93_600),
        ("P2W", 1_209_600),
        ("P1M", 30 * 86_400),
        ("P9999Y", float("inf")),
        ("-PT5M", -300),
    ],
)
def test_durations(text: str, seconds: float) -> None:
    assert parse_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "P", "PT", "1H", "PT1X"])
def test_durations_that_make_no_sense(text: str) -> None:
    with pytest.raises(ValueError, match="duration"):
        parse_duration(text)


def test_intervals_follow_each_other() -> None:
    assert spans(event()) == [(0, 0, 1800), (1, 1800, 3600)]


def test_an_interval_can_have_its_own_length() -> None:
    longer = event(intervals=[limit(0, 10), limit(1, 8, duration="PT2H"), limit(2, 10)])
    assert spans(longer) == [(0, 0, 1800), (1, 1800, 9000), (2, 9000, 10_800)]


def test_an_interval_can_have_its_own_start() -> None:
    later = event(intervals=[limit(0, 10), limit(1, 8, start="2026-07-01T16:00:00Z"), limit(2, 9)])
    assert spans(later) == [(0, 0, 1800), (1, 7200, 9000), (2, 9000, 10_800)]


@pytest.mark.parametrize("start", ["0001-01-01", "0001-01-01T00:00:00", "0001-01-01T00:00:00Z"])
def test_an_event_can_start_now(start: str) -> None:
    now = event(intervalPeriod={"start": start, "duration": "PT5M"})
    assert spans(now, seen=T0 + 7) == [(0, 7, 307), (1, 307, 607)]


def test_the_length_of_an_event_cuts_its_intervals_short() -> None:
    assert spans(event(duration="PT45M")) == [(0, 0, 1800), (1, 1800, 2700)]


def test_an_event_can_repeat() -> None:
    limits = Limits(event(duration="P9999Y"), T0)
    assert limits.at(T0 + 100 * HOUR + 60).value == 10
    assert limits.at(T0 + 100 * HOUR + 1860).value == 8
    assert limits.at(T0 + 100 * HOUR + 1860).end == T0 + 101 * HOUR


def test_an_event_without_end_has_a_limit_for_ever() -> None:
    forever = event(
        intervalPeriod={"start": "0001-01-01", "duration": "P9999Y"}, intervals=[limit(0, 5)]
    )
    found = Limits(forever, T0).at(T0 + 1000 * HOUR)
    assert found.watts(1.0) == 5000
    assert found.end == float("inf")


def test_nothing_applies_before_after_or_between() -> None:
    gap = event(intervals=[limit(0, 10), limit(1, 8, start="2026-07-01T16:00:00Z")])
    limits = Limits(gap, T0)
    assert limits.at(T0 - 1) is None
    assert limits.at(T0) is not None
    assert limits.at(T0 + HOUR) is None
    assert limits.at(T0 + 2 * HOUR) is not None
    assert limits.at(T0 + 3 * HOUR) is None


@pytest.mark.parametrize(
    ("kind", "units", "value", "watts"),
    [
        ("IMPORT_CAPACITY_LIMIT", "KW", 400, 400_000),
        ("IMPORT_CAPACITY_LIMIT", "MW", 0.4, 400_000),
        ("IMPORT_CAPACITY_LIMIT", None, 400, 400_000),
        ("DISPATCH_SETPOINT", "KW", 350.5, 350_500),
        ("DISPATCH_SETPOINT_RELATIVE", "KW", -100, 500_000),
        ("DISPATCH_SETPOINT_RELATIVE", "PERCENTAGE", -25, 450_000),
    ],
)
def test_ways_to_ask_for_less_power(
    kind: str, units: str | None, value: float, watts: float
) -> None:
    asked = event(
        payloadDescriptors=[{"payloadType": kind, "units": units}],
        intervals=[{"id": 0, "payloads": [{"type": kind, "values": [value]}]}],
    )
    assert Limits(asked, T0).at(T0).watts(usual=600_000) == pytest.approx(watts)


@pytest.mark.parametrize(
    ("change", "problem"),
    [
        ({"intervals": [limit(0, -5)]}, "negative"),
        ({"intervals": [limit(0, "lots")]}, "number"),
        ({"intervals": [limit(0, float("nan"))]}, "number"),
        ({"intervals": [limit(0, True)]}, "number"),
        ({"intervals": None}, "interval"),
        ({"intervalPeriod": None}, "start"),
        (
            {"payloadDescriptors": [{"payloadType": "IMPORT_CAPACITY_LIMIT", "units": "AMPS"}]},
            "AMPS",
        ),
    ],
)
def test_a_limit_that_makes_no_sense_is_refused(change: dict[str, Any], problem: str) -> None:
    with pytest.raises(ValueError, match=problem):
        Limits(event(**change), T0)


def test_overlapping_limits_are_refused() -> None:
    double = event(intervals=[limit(0, 10), limit(1, 8, start="2026-07-01T14:10:00Z")])
    with pytest.raises(ValueError, match="overlap"):
        Limits(double, T0)


def test_several_values_share_an_interval() -> None:
    packed = event(intervals=[limit(0, 10)])
    packed["intervals"][0]["payloads"][0]["values"] = [10, 8, 9]
    limits = Limits(packed, T0)
    assert [limits.at(T0 + minute * 60).value for minute in (0, 11, 21)] == [10, 8, 9]


def test_how_long_a_site_stays_limited() -> None:
    limits = Limits(event(), T0)
    assert limits.ends_after(T0 + 60, most=86_400) == 3540
    assert Limits(event(duration="P9999Y"), T0).ends_after(T0, most=86_400) == 86_400


def test_a_random_shift_moves_every_interval() -> None:
    assert [p.start - T0 for p in periods(event(), T0, shift=-20)] == [-20, 1780]


def test_an_event_about_prices_sets_no_limit() -> None:
    price = event(intervals=[{"id": 0, "payloads": [{"type": "PRICE", "values": [0.17]}]}])
    assert Limits(price, T0).at(T0) is None


def test_a_cancelled_event_sets_no_limit() -> None:
    cancelled = event(intervalPeriod={"start": "0001-01-01", "duration": "PT0S"})
    assert Limits(cancelled, T0).at(T0) is None
