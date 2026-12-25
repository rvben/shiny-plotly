"""Copies of object arrays: the values deepcopy gives, isolated from their owner."""

import datetime
import sys
from copy import deepcopy
from typing import Any, cast
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd
import pytest
from plotly.io.json import to_json_plotly

from shiny_plotly import _snapshot
from shiny_plotly._snapshot import snapshot


def objects(*values: Any) -> np.ndarray:
    array = np.empty(len(values), dtype=object)
    array[:] = values
    return array


@pytest.fixture
def no_deepcopy(monkeypatch):
    """Copying values one by one is what a snapshot is there to avoid."""

    def refuse(value, memo=None):
        # Asking whether a timezone copies to itself is how a shared one is recognised.
        if isinstance(value, datetime.tzinfo):
            return deepcopy(value)
        pytest.fail(f"deepcopied {value!r}")

    monkeypatch.setattr(_snapshot, "deepcopy", refuse)


@pytest.mark.parametrize(
    "values",
    [
        [],
        ["a", "b"],
        ["a", 1, 2.5, None, True, b"b"],
        [np.int64(1), np.float64(2.5), np.str_("c"), np.bool_(True)],
        [datetime.date(2026, 1, 1)],
        [datetime.datetime(2026, 1, 1)],
        [datetime.datetime(2026, 1, 1, tzinfo=datetime.timezone.utc)],
        [datetime.datetime(2026, 1, 1, tzinfo=ZoneInfo("Europe/Brussels")), "label"],
        [np.datetime64("2026-01-01")],
    ],
)
def test_immutable_values_are_shared_in_an_array_of_their_own(no_deepcopy, values):
    source = objects(*values)

    owned = snapshot(source)

    assert not np.shares_memory(owned, source)
    assert owned.dtype == object
    assert all(a is b for a, b in zip(owned, source, strict=True))


@pytest.mark.parametrize(
    "values",
    [
        [pd.Timestamp("2026-01-01", tz="Europe/Brussels")],
        [pd.Timestamp("1969-12-31T23:59:59.999999999"), pd.Timestamp("2026-01-02")],
        [datetime.date(2026, 1, 1), pd.Timestamp("2026-01-02")],
        ["label", None, pd.Timestamp("2026-01-02T00:00:00.000000001")],
    ],
)
def test_timestamps_are_cloned_since_an_instance_can_take_attributes(no_deepcopy, values):
    def dates(array: np.ndarray) -> list[Any]:
        return [v.isoformat() if isinstance(v, datetime.date) else v for v in array]

    source = objects(*values)
    before = dates(source)

    owned = snapshot(source)
    for value in source:
        if type(value) is pd.Timestamp:
            cast(Any, value).isoformat = lambda: "changed"

    assert "changed" in dates(source)
    assert dates(owned) == before


class MutableZone(datetime.tzinfo):
    def __init__(self):
        self.offset = datetime.timedelta(hours=2)

    def utcoffset(self, dt):
        return self.offset

    def dst(self, dt):
        return datetime.timedelta(0)

    def tzname(self, dt):
        return "mutable"


def test_a_datetime_in_a_mutable_timezone_is_isolated_from_it():
    zone = MutableZone()
    source = objects(datetime.datetime(2026, 1, 1, tzinfo=zone))

    owned = snapshot(source)
    zone.offset = datetime.timedelta(hours=3)

    assert owned[0].utcoffset() == datetime.timedelta(hours=2)


def test_a_date_subclass_with_state_is_isolated_from_it():
    class Date(datetime.date):
        extra: list[int]

        def __deepcopy__(self, memo):
            result = Date(self.year, self.month, self.day)
            result.extra = list(self.extra)
            return result

    day = Date(2026, 1, 1)
    day.extra = [1]

    owned = snapshot(objects(day))
    day.extra.append(2)

    assert owned[0].extra == [1]


def test_nested_values_are_isolated():
    source = objects({"values": [1]}, [2], "label")

    owned = snapshot(source)
    source[0]["values"].append(9)
    source[1].append(9)

    assert owned.tolist() == [{"values": [1]}, [2], "label"]


def test_a_timestamp_with_attributes_added_is_isolated_from_them():
    timestamp = pd.Timestamp("2026-01-01")
    cast(Any, timestamp).extra = [1]
    source = objects(timestamp)

    owned = snapshot(source)

    assert owned[0] is not timestamp
    assert owned[0] == timestamp


def test_pandas_is_not_needed(monkeypatch):
    monkeypatch.delitem(sys.modules, "pandas")
    source = objects(datetime.date(2026, 1, 1), "label")

    assert snapshot(source).tolist() == source.tolist()


def test_the_shape_and_memory_order_are_kept():
    dates = np.asfortranarray(np.array([[pd.Timestamp("2026-01-01")] * 2] * 2, dtype=object))

    owned = snapshot(dates)

    assert owned.flags.f_contiguous
    np.testing.assert_array_equal(owned, dates)
    assert not np.shares_memory(owned, dates)


def test_folded_pytz_timestamps_keep_offsets_and_nanoseconds():
    pytz = pytest.importorskip("pytz")
    zone = pytz.timezone("Europe/Brussels")
    values = list(pd.date_range("2021-10-31 01:00", periods=6, freq="h", tz=zone))
    values.append(values[-1] + pd.Timedelta(1, unit="ns"))
    source = objects(*values)

    owned = snapshot(source)

    assert list(owned) == values
    assert [v.utcoffset() for v in owned] == [v.utcoffset() for v in values]
    assert [v.nanosecond for v in owned] == [v.nanosecond for v in values]


@pytest.mark.parametrize("companion", [(), (datetime.date(2021, 3, 27),)])
def test_timestamps_a_bulk_copy_would_change_match_deepcopy(companion):
    gap = datetime.datetime(2021, 3, 28, 2, 30, tzinfo=ZoneInfo("Europe/Brussels"))
    mixed = [pd.Timestamp("2026-01-01", tz="UTC"), pd.Timestamp("2026-01-02", tz="Asia/Tokyo")]
    for dates in ([pd.Timestamp(gap)], mixed):
        source = objects(*companion, *dates)
        assert to_json_plotly(snapshot(source)) == to_json_plotly(deepcopy(source))


def test_timestamps_beyond_pythons_years_are_deepcopied(monkeypatch):
    huge = pd.Timestamp(np.datetime64("20000-01-01", "s")).tz_localize("UTC")
    for values in ([huge], [datetime.date(2026, 1, 1), huge]):
        assert snapshot(objects(*values))[-1].asm8 == huge.asm8


def test_a_timestamp_that_cannot_be_cloned_is_deepcopied(monkeypatch):
    def unsupported(*args, **kwargs):
        raise ValueError("not representable")

    monkeypatch.setattr(pd.Timestamp, "replace", unsupported)
    source = objects(datetime.date(2026, 1, 1), pd.Timestamp("2026-01-02"))

    owned = snapshot(source)

    assert owned[1] == source[1]
    assert owned[1] is not source[1]
