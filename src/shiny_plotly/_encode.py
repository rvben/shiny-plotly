"""What plotly's encoder is handed for a figure that is read in place: nothing here writes to
its input."""

from __future__ import annotations

import sys
from collections.abc import Callable, Iterable
from functools import lru_cache
from typing import Any

from _plotly_utils import utils as plotly_utils
from _plotly_utils.basevalidators import is_homogeneous_array

# Plotly 6 sends arrays as base64 ({"dtype", "bdata"}). Its Figure.to_dict() encodes them by
# writing into a deep copy of the figure. The same two functions decide here what is encoded
# and how, so dtype and shape rules stay plotly's. Plotly 5 has neither, and sends lists.
_typed_array_spec: Callable[[Any], Any] | None = getattr(plotly_utils, "to_typed_array_spec", None)
# A figure repeats a few hundred keys many times over; the bound covers user-supplied ones.
_is_skipped_key: Callable[[Any], bool] = lru_cache(maxsize=1024)(
    getattr(plotly_utils, "is_skipped_key", lambda key: False)
)

_SCALARS = frozenset({str, int, float, bool, type(None)})
_CONTAINERS = (dict, list, tuple)


@lru_cache(maxsize=1024)
def _map_path(key: str) -> bool:
    """Plotly relayout keys can address the map data inside a layer directly."""
    return any(part.partition("[")[0] in {"geojson", "layers", "layer"} for part in key.split("."))


def prepare(value: Any, *, encode: bool) -> Any:
    """
    ``value`` with the numpy and pandas values plotly's encoder is slow at, or wrong about,
    replaced by plain ones (see :func:`_plain`) and, with ``encode``, its arrays in plotly's
    binary encoding, as ``Figure.to_dict()`` has them.

    Only the containers on the way to a replaced value are copied; all else is shared with
    ``value``, which is left as it was.
    """
    if isinstance(value, dict):
        replaced: dict[Any, Any] = {}
        for key, item in value.items():
            if type(item) in _SCALARS:
                continue
            if not encode and isinstance(key, str) and _map_path(key):
                continue
            if _is_skipped_key(key):
                if key != "range":
                    continue  # map data, which is JSON already and can be most of a figure
                new = prepare(item, encode=False)
            elif isinstance(item, _CONTAINERS):
                new = prepare(item, encode=encode)
            elif encode and _typed_array_spec is not None and is_homogeneous_array(item):
                new = _plain(_typed_array_spec(item))
            else:
                new = _plain(item)
            if new is not item:
                replaced[key] = new
        return {**value, **replaced} if replaced else value
    if isinstance(value, (list, tuple)):
        # Most lists are columns of plain values. Looking at the types they hold, instead
        # of at each value, keeps a long one cheap. As in plotly, an array that is itself
        # an item of a list is not encoded.
        if all(map(_is_written_well, set(map(type, value)))):
            return value
        items = [prepare(item, encode=encode) for item in value]
        if any(new is not item for new, item in zip(items, value, strict=True)):
            return items
        return value
    return _plain(value)


def prepare_figure(
    fig_dict: dict[str, Any], *, encode: bool, sampled_traces: Iterable[str] = ()
) -> dict[str, Any]:
    """``fig_dict`` with :func:`prepare` applied. Sampled traces are never encoded: their few
    points travel as plain lists."""
    sampled = set(sampled_traces)
    return {
        key: [
            prepare(trace, encode=encode and str(index) not in sampled)
            for index, trace in enumerate(value)
        ]
        if key == "data"
        else prepare(value, encode=encode)
        for key, value in fig_dict.items()
    }


def _plain(value: Any) -> Any:
    """
    ``value``, or what plotly makes of it when it is text or a date from numpy or pandas.

    Text columns, mixed ones and Timestamps are not left to plotly: it cleans the whole
    figure once it holds one such value, its template and every item of every list included.

    Nor are missing dates: orjson, which plotly uses when it is installed, writes the integer
    behind them, a date in 1677 for nanoseconds and in 1970 for days.
    """
    numpy, pandas = sys.modules.get("numpy"), sys.modules.get("pandas")
    if numpy is not None and isinstance(value, (numpy.ndarray, numpy.generic)):
        kind = value.dtype.kind
        if kind == "M" and numpy.isnat(value).any():
            return numpy.datetime_as_string(value).tolist()
        if kind == "U":
            return value.tolist()
        if kind == "O":
            items = value.tolist()
            # Asked once of the array, not of each of its rows.
            if all(map(_is_written_well, set(map(type, value.flat)))):
                return items
            return prepare(items, encode=False)
    elif pandas is not None:
        if type(value) is pandas.Timestamp:
            return value.isoformat() if value.nanosecond else value.to_pydatetime()
        if isinstance(value, (pandas.Series, pandas.Index)):
            if value.dtype.kind == "m":
                # NumPy converts durations to integers or datetime.timedelta depending on units.
                return [None if pandas.isna(t) else t.isoformat() for t in value]
            # An extension dtype may carry a timezone or an explicit missing-value mask.
            if isinstance(value.dtype, pandas.api.extensions.ExtensionDtype):
                return _plain(value.to_numpy(dtype=object, na_value=None))
            return _plain(value.to_numpy())
    return value


@lru_cache(maxsize=256)
def _is_written_well(kind: type) -> bool:
    """Whether a list can leave its values of type ``kind`` to plotly's encoder as they are."""
    if kind in _SCALARS:
        return True
    # A value of these types cannot exist before its module is loaded, so a cached answer
    # stays right.
    numpy, pandas = sys.modules.get("numpy"), sys.modules.get("pandas")
    replaced = _CONTAINERS
    if numpy is not None:
        replaced += (numpy.ndarray, numpy.datetime64)
    if pandas is not None:
        replaced += (pandas.Series, pandas.Index, pandas.Timestamp)
    return not issubclass(kind, replaced)
