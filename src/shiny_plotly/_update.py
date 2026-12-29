"""
In-place updates to a drawn figure: plotly.js's extendTraces, prependTraces, addTraces,
deleteTraces, restyle, relayout and update, called from the server on the graph div a
:class:`~shiny_plotly.render_plotly` output keeps.

A re-render sends the whole figure; these send only the change, which is what a live
dashboard wants for a new point every second. They ride on Shiny's custom messages and
are applied by the browser helper to the graph div of the named output. One sent while
the output has no figure drawn (its first render is still running, it sits in a hidden
tab, it shows an error or was emptied by ``None``) is held and applied, in order, right
after the output's next draw; consecutive held extends (or prepends) to the same traces,
attributes and ``max_points`` are merged into one as they arrive. A re-render replaces
the figure, updates included, with what the render function returns. All of these are
coroutines: await them from an ``async def`` effect.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from typing import Any

from plotly.io.json import config, to_json_plotly
from plotly.optional_imports import get_module
from shiny.session import Session, require_active_session

from ._bundle import check_style, check_trace_types, trace_types
from ._encode import _plain, prepare
from ._validate import as_int, as_positive_int
from ._views import check_update

__all__ = (
    "add_traces",
    "delete_traces",
    "extend_traces",
    "prepend_traces",
    "relayout",
    "restyle",
    "update",
)

MESSAGE_TYPE = "shiny-plotly"

Indices = int | Sequence[int] | None

# One trace: a dict of trace attributes or a graph object such as ``go.Scatter``.
Trace = Mapping[str, Any] | Any


def _indices(indices: Indices) -> list[int] | None:
    """Trace indices as a list of Python ints; numpy integers and arrays are taken too."""
    if indices is None:
        return None
    try:
        return [as_int(indices)]
    except TypeError:
        pass
    try:
        return [as_int(index) for index in indices]  # type: ignore[union-attr]
    except TypeError:
        raise ValueError(f"indices must be an integer or integers, got {indices!r}") from None


def _max_points(max_points: int | None) -> int | None:
    # A JSON true, which a Python bool would become, reads to plotly.js as non-numeric and
    # quietly means no cap at all; as_positive_int refuses it here instead.
    return None if max_points is None else as_positive_int(max_points, "max_points")


def _trace_json(trace: Trace) -> Any:
    to_json = getattr(trace, "to_plotly_json", None)
    return to_json() if callable(to_json) else trace


def _traces(traces: Trace | Sequence[Trace]) -> list[Any]:
    one = isinstance(traces, Mapping) or hasattr(traces, "to_plotly_json")
    out = [_trace_json(t) for t in ([traces] if one else list(traces))]
    if not out:
        raise ValueError("add_traces needs at least one trace")
    check_trace_types(trace_types(out))
    return out


def _plain_column(value: Any) -> Any:
    # A text column can follow a large list that orjson has already encoded.
    # Hand unsupported types back to Plotly, including native numeric arrays.
    converted = _plain(value)
    if converted is value:
        raise TypeError
    return converted


# Plotly escapes these characters in JSON strings for embedding in HTML.
_ESCAPES = tuple((char, f"\\u{ord(char):04x}") for char in "<>/\u2028\u2029")


def _encode_args(args: Sequence[Any]) -> str:
    # Let orjson consume ordinary columns in one pass. Leave NumPy support off
    # here so even a single nested NaT reaches _plain before serialization.
    if config.default_engine in ("auto", "orjson") and (codec := get_module("orjson")):
        try:
            raw = codec.dumps(args, default=_plain_column)
        except TypeError:
            pass
        else:
            text = raw.decode("utf8")
            for char, escape in _ESCAPES:
                if char in text:
                    text = text.replace(char, escape)
            return text
    return str(to_json_plotly(prepare(list(args), encode=False)))


async def _send(id: str, method: str, args: Sequence[Any], session: Session | None) -> None:
    session = require_active_session(session)
    name = session.ns(id)
    check_update(session, name, method, args)
    # Prepare dates and text as for a full render. Plotly.js updates need plain
    # arrays, including when a trace was originally drawn from binary data.
    message = {"id": name, "method": method, "args": _encode_args(args)}
    await session.send_custom_message(MESSAGE_TYPE, message)


async def extend_traces(
    id: str,
    data: Mapping[str, Sequence[Any]],
    indices: Indices = None,
    *,
    max_points: int | None = None,
    session: Session | None = None,
) -> None:
    """
    Append points to traces of the figure in output ``id`` (``Plotly.extendTraces``).

    ``data`` maps an array attribute to one sequence of new values per trace, in the
    order of ``indices``: ``{"x": [[t]], "y": [[v]]}`` appends one point to one trace,
    ``{"y": [[1], [2]]}`` with ``indices=[0, 1]`` one point to each of two traces.
    ``indices`` defaults to every trace in the figure. ``max_points`` drops the oldest
    points past that many, for a rolling window.

    The update is sent to the session's client; outside a session it fails. Use it
    from a reactive effect, for instance one driven by ``reactive.invalidate_later``.
    """
    await _send(id, "extendTraces", [data, _indices(indices), _max_points(max_points)], session)


async def prepend_traces(
    id: str,
    data: Mapping[str, Sequence[Any]],
    indices: Indices = None,
    *,
    max_points: int | None = None,
    session: Session | None = None,
) -> None:
    """
    Prepend points to traces of the figure in output ``id`` (``Plotly.prependTraces``).

    The mirror of :func:`extend_traces`: the new values go in front of the existing
    ones, and ``max_points`` drops the newest points past that many instead of the
    oldest. Same ``data`` and ``indices`` shapes.
    """
    await _send(id, "prependTraces", [data, _indices(indices), _max_points(max_points)], session)


async def add_traces(
    id: str,
    traces: Trace | Sequence[Trace],
    indices: Indices = None,
    *,
    session: Session | None = None,
) -> None:
    """
    Add whole traces to the figure in output ``id`` (``Plotly.addTraces``).

    ``traces`` is one trace or a sequence of traces, each a graph object
    (``go.Scatter(y=[1, 2])``) or a dict of trace attributes (``{"y": [1], "type":
    "bar"}``). ``indices`` says where each lands in the figure's trace order; without
    it they are appended. The added traces count from then on for :func:`restyle`,
    :func:`extend_traces` and :func:`delete_traces` indices.
    """
    args: list[Any] = [_traces(traces)]
    if indices is not None:
        args.append(_indices(indices))
    await _send(id, "addTraces", args, session)


async def delete_traces(
    id: str,
    indices: int | Sequence[int],
    *,
    session: Session | None = None,
) -> None:
    """
    Remove traces from the figure in output ``id`` (``Plotly.deleteTraces``).

    ``indices`` names the traces to remove, by position in the figure's trace order
    (an int or a sequence of ints; negatives count from the end). The remaining traces
    renumber, exactly as a Python list does on ``del``.
    """
    if indices is None:
        raise ValueError("delete_traces needs the indices of the traces to remove")
    await _send(id, "deleteTraces", [_indices(indices)], session)


async def restyle(
    id: str,
    update: Mapping[str, Any],
    indices: Indices = None,
    *,
    session: Session | None = None,
) -> None:
    """
    Change trace attributes of the figure in output ``id`` (``Plotly.restyle``).

    ``update`` maps attribute paths to values: ``{"marker.color": "red"}`` applies to
    every trace in ``indices`` (default: all); a list value applies per trace, as in
    ``{"opacity": [0.5, 1]}`` with ``indices=[0, 1]``. Array attributes take a list of
    arrays, one per trace: ``{"y": [[1, 2, 3]]}``.
    """
    check_style(update)
    await _send(id, "restyle", [update, _indices(indices)], session)


async def relayout(
    id: str,
    update: Mapping[str, Any],
    *,
    session: Session | None = None,
) -> None:
    """
    Change the layout of the figure in output ``id`` (``Plotly.relayout``).

    ``update`` maps layout attribute paths to values: ``{"title.text": "Live"}``,
    ``{"xaxis.range": [0, 10]}``, ``{"xaxis.autorange": True}``. With the ``relayout``
    event enabled on the output, the browser reports the result back as
    ``input.<id>_relayout``, the same as a user's zoom.
    """
    await _send(id, "relayout", [update], session)


async def update(
    id: str,
    restyle: Mapping[str, Any] | None = None,
    relayout: Mapping[str, Any] | None = None,
    indices: Indices = None,
    *,
    session: Session | None = None,
) -> None:
    """
    Change trace attributes and the layout of the figure in output ``id`` in one
    redraw (``Plotly.update``).

    ``restyle`` takes what :func:`restyle` takes and ``relayout`` what
    :func:`relayout` takes; at least one is required. ``indices`` scopes the trace
    part, like the ``indices`` of :func:`restyle`. One call means one redraw, where
    separate :func:`restyle` and :func:`relayout` calls would draw twice.
    """
    if restyle is None and relayout is None:
        raise ValueError("update needs restyle or relayout (or both)")
    check_style(restyle)
    args: list[Any] = [restyle or {}, relayout or {}]
    if indices is not None:
        args.append(_indices(indices))
    await _send(id, "update", args, session)
