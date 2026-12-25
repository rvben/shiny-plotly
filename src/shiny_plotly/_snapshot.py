"""Owned copies of object arrays, without rebuilding their immutable items one by one."""

from __future__ import annotations

import datetime
import sys
from copy import deepcopy

import numpy as np

# Exact types whose instances cannot change, so a copy of the array can hold the same ones.
_IMMUTABLE = frozenset(
    {
        *(type(None), bool, int, float, str, bytes, datetime.date),
        *(np.bool_, np.int64, np.float64, np.str_, np.datetime64),
    }
)


def snapshot(values: np.ndarray) -> np.ndarray:
    """``deepcopy(values)`` for an object array; the usual labels, numbers and dates take a
    fraction of the time."""
    # Whoever made Timestamps has loaded pandas, which shiny-plotly does not require.
    pandas = sys.modules.get("pandas")
    timestamp = None if pandas is None else pandas.Timestamp
    dated = set(map(type, values.flat)) - _IMMUTABLE
    if dated and (
        not dated <= {datetime.datetime, timestamp} or not _have_fixed_dates(values, timestamp)
    ):
        return deepcopy(values)
    owned = values.copy(order="K")
    if pandas is None or timestamp not in dated:
        return owned
    # A Timestamp's date is fixed, but the instance takes new attributes at any time, one
    # that shadows isoformat() included, so each needs a clone.
    if all(type(value) is timestamp for value in values.flat):
        try:
            owned.flat[:] = pandas.DatetimeIndex(values.ravel()).to_numpy(dtype=object, copy=True)
        except (TypeError, ValueError, OverflowError):
            return deepcopy(values)  # mixed zones, or dates pandas cannot hold in one index
        return owned
    for index, value in enumerate(values.flat):
        if type(value) is timestamp:
            try:
                owned.flat[index] = value.replace()
            except (TypeError, ValueError, OverflowError):
                owned.flat[index] = deepcopy(value)
    return owned


def _have_fixed_dates(values: np.ndarray, timestamp: type | None) -> bool:
    """Whether every datetime in ``values`` is free of state that can change under it."""
    zones: dict[int, bool] = {}
    for value in values.flat:
        if not isinstance(value, datetime.datetime):
            continue
        if getattr(value, "__dict__", None):
            return False  # attributes its owner added to a Timestamp
        if type(value) is timestamp and not 1 <= value.year <= 9999:
            return False  # pandas wraps years outside Python's range when it boxes them
        zone = value.tzinfo
        if zone is None:
            continue
        if id(zone) not in zones:
            # pytz and cached ZoneInfo zones are their own deep copy; a user's need not be.
            zones[id(zone)] = type(zone) is datetime.timezone or deepcopy(zone) is zone
        if not zones[id(zone)]:
            return False
    return True
