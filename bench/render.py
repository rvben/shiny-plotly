"""Reproducible server-side render timings; run ``make bench-render``.

Times ``render_plotly().transform`` (figure in, websocket value out) over figures of
different shapes, next to Shiny's own encoding of that value, which every render pays on
top. Building the figures and hashing the payloads are outside the timings, and so are the
network and plotly.js. CPU time of the thread is measured rather than elapsed time, and the
minimum reported beside the median, so other work on the machine disturbs a run less.
"""

from __future__ import annotations

import argparse
import gc
import hashlib
import json
import platform
import statistics
import time
from collections.abc import Callable, Iterator
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast

import numpy as np
import pandas as pd
import plotly.graph_objects as go

import shiny_plotly
from shiny_plotly import render_plotly


def figures() -> Iterator[tuple[str, go.Figure]]:
    rng = np.random.default_rng(0)
    months = [f"month {i}" for i in range(12)]
    yield "bar, 12 labels", go.Figure(go.Bar(x=months, y=list(range(12))))
    # As plotly.express builds them: text and mixed values arrive as object arrays.
    frame = pd.DataFrame({"month": months, "value": range(12)})
    yield "bar, text column", go.Figure(go.Bar(x=frame["month"], y=frame["value"]))
    frame = pd.DataFrame({"name": [f"country {i % 142}" for i in range(1704)]})
    frame["year"] = 1952 + 5 * (np.arange(1704) % 12)
    frame["x"], frame["y"] = rng.normal(size=(2, 1704))
    groups = [
        go.Scatter(
            x=rows["x"], y=rows["y"], hovertext=rows["name"], customdata=rows[["name", "year"]]
        )
        for _, rows in frame.groupby(np.arange(1704) % 5)
    ]
    yield "5 scatters, text in hover", go.Figure(groups)
    for points in (100, 2000):
        x = list(range(points))
        y = [(i * 7919) % 101 + 0.5 for i in x]
        yield f"line, list of {points:,}", go.Figure(go.Scatter(x=x, y=y, mode="lines"))
    x = np.arange(1000)
    lines = [go.Scatter(x=x, y=np.sin(x / 30 + shift), mode="lines") for shift in range(2)]
    yield "2 lines, arrays of 1,000", go.Figure(lines)
    x = list(range(250))
    traces = [go.Scatter(x=x, y=rng.normal(size=250).tolist(), name=f"{i}") for i in range(50)]
    yield "50 lines, lists of 250", go.Figure(traces)
    dates = pd.date_range("2026-01-01", periods=10_000, freq="min")
    yield "line, 10,000 dates", go.Figure(go.Scatter(x=dates, y=rng.normal(size=10_000)))
    yield "heatmap, 200 x 200", go.Figure(go.Heatmap(z=rng.normal(size=(200, 200))))
    x = np.arange(100_000)
    y = rng.normal(size=100_000).cumsum()
    yield "line, arrays of 100,000", go.Figure(go.Scattergl(x=x, y=y, mode="lines"))


def render(renderer: render_plotly, figure: go.Figure) -> dict[str, Any]:
    """One render outside a session, where nothing is awaited: no event loop to time."""
    try:
        renderer.transform(figure).send(None)
    except StopIteration as done:
        return cast(dict[str, Any], done.value)
    raise AssertionError("the render waited for something")


def measure(operation: Callable[[], Any], repeats: int) -> dict[str, float]:
    operation()  # warm the operation before measuring
    times = []
    gc.collect()
    gc.disable()
    try:
        for _ in range(repeats):
            start = time.thread_time_ns()
            operation()
            times.append((time.thread_time_ns() - start) / 1000)
    finally:
        gc.enable()
    return {"median_us": statistics.median(times), "min_us": min(times)}


def workload(name: str, figure: go.Figure, repeats: int) -> dict[str, Any]:
    renderer = render_plotly()
    value = render(renderer, figure)
    message = {"values": {"plot": value}}
    # Hashed after parsing, so that two spellings of the same JSON compare equal.
    parsed = json.dumps(json.loads(value["figure"]), sort_keys=True)
    return {
        "figure": name,
        "render": measure(lambda: render(renderer, figure), repeats),
        "shiny_encoding": measure(lambda: json.dumps(message), repeats),
        "message_bytes": len(json.dumps(message)),
        "figure_sha256": hashlib.sha256(parsed.encode()).hexdigest(),
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=100)
    parser.add_argument("--label", default="", help="Commit or comparison label for this run")
    parser.add_argument("--output", type=Path, help="Optional local JSON result file")
    args = parser.parse_args()
    if args.repeats < 1:
        parser.error("repeats must be positive")
    result = {
        "label": args.label,
        "source": str(Path(shiny_plotly.__file__).parent),
        "python": platform.python_version(),
        "platform": platform.platform(),
        "versions": {name: version(name) for name in ("numpy", "pandas", "plotly", "shiny")},
        "repeats": args.repeats,
        "workloads": [workload(name, figure, args.repeats) for name, figure in figures()],
    }
    encoded = json.dumps(result, indent=2) + "\n"
    if args.output:
        args.output.write_text(encoded)
    print(encoded, end="")


if __name__ == "__main__":
    main()
