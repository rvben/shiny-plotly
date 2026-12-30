"""Compare batched zooms with the independent per-trace sampler."""

from unittest.mock import patch

import numpy as np
import pytest
from plotly.io.json import to_json_plotly

from shiny_plotly._resample import Series, resample_figure, view_update


def lines(rows, n):
    x = np.arange(n) // 2
    return [
        {
            "type": "scattergl",
            "x": x,
            "y": np.roll(np.resize([2, -1, 2, 4, -1, 0, 0], n), i) if i else np.ones(n),
            "customdata": np.column_stack((x, x + i)),
            "selectedpoints": [0, 5, n // 2, n - 1],
        }
        for i in range(rows)
    ]


def direct(record, axes):
    result = {}
    for i, series in record.series.items():
        if series.axis in axes:
            kept = record.pick(i, axes[series.axis])
            result[str(i)] = {"attributes": series.attributes(kept), "index_map": kept.tolist()}
    return result or None


@pytest.mark.parametrize("rows,n", [(65, 500), (10, 16000)])
def test_zoom_bounds_each_matrix_in_rows_and_bytes(rows, n):
    _, record = resample_figure({"data": [{"y": np.arange(n)} for _ in range(rows)]}, 125)
    with patch.object(np, "empty", wraps=np.empty) as empty:
        result = view_update(record, {"axes": {"x": (0, n)}})
    assert result is not None and len(result) == rows
    matrices = [
        call.args[0]
        for call in empty.call_args_list
        if isinstance(call.args[0], tuple) and len(call.args[0]) == 2 and call.args[0][1] >= n - 2
    ]
    assert sum(height for height, _ in matrices) == rows
    assert all(height <= 32 and height * width <= 65536 for height, width in matrices)


@pytest.mark.parametrize(
    "rows,n,budget", [(4, 55, 11), (67, 1259, 126), (17, 10001, 2000), (5, 32, 31)]
)
def test_shared_grid_batches_preserve_the_entire_message(rows, n, budget):
    traces = lines(rows, n)
    traces.insert(1, {"y": [0, 1]})
    _, record = resample_figure({"data": traces}, budget)
    assert len(record.series) == rows
    spans: list[tuple[float, float]] = [(0, n), (n // 2, 0)]
    if n > 32:
        spans.append((3.5, n // 2 - 1.5))
    for span in spans:
        axes = {"x": span}
        expected = direct(record, axes)
        with patch.object(Series, "pick", side_effect=AssertionError("per-trace sampling")):
            actual = view_update(record, {"axes": axes})
        assert to_json_plotly(actual) == to_json_plotly(expected)


def test_only_default_x_uses_the_compact_map_on_a_shared_grid():
    traces = lines(4, 500)
    for t in traces:
        del t["x"]
    traces[1]["x"] = np.arange(500)
    traces[2]["x0"] = 0
    traces[3]["dx"] = 1
    _, record = resample_figure({"data": traces}, 100)
    axes = {"x": (20, 400)}
    expected = direct(record, axes)
    assert expected is not None
    with patch.object(Series, "pick", side_effect=AssertionError("per-trace sampling")):
        actual = view_update(record, {"axes": axes, "index_from_x": True})
    assert actual is not None
    assert actual["0"]["index_map"] == "x"
    np.testing.assert_array_equal(actual["0"]["attributes"]["x"], expected["0"]["index_map"])
    for i in ("1", "2", "3"):
        assert to_json_plotly(actual[i]) == to_json_plotly(expected[i])


def test_date_grid_reuses_the_overview_and_draws_each_point_on_narrow_zooms():
    traces = lines(8, 150)
    dates = np.datetime64("2026-01-01", "ms") + np.arange(150) * np.timedelta64(1, "s")
    for t in traces:
        t["x"] = dates
    _, record = resample_figure({"data": traces}, 21)
    a = record.series[0].coords
    for axes in ({"x": (a[125], a[12])}, {"x": (a[2], a[4])}, {"x": None}, {"x2": (0, 4)}):
        actual = view_update(record, {"axes": axes})
        assert to_json_plotly(actual) == to_json_plotly(direct(record, axes))


@pytest.mark.parametrize("case", ["nan", "inf", "log", "offset", "axis", "oversized"])
def test_other_grids_and_gaps_stay_on_the_individual_sampler(case):
    n = 33000 if case == "oversized" else 223
    traces = lines(5, n)
    layout = {}
    if case in ("nan", "inf"):
        traces[-1]["y"] = np.asarray(traces[-1]["y"], dtype=float)
        traces[-1]["y"][100] = float(case)
    elif case == "log":
        layout = {"yaxis": {"type": "log"}}
    elif case == "offset":
        traces[-1]["x"] = traces[-1]["x"] + 5
    elif case == "axis":
        traces[-1]["xaxis"] = "x2"
    _, record = resample_figure({"data": traces, "layout": layout}, 23)
    assert len(record.series) == 5
    axes = {"x": (0, n), "x2": (4, 70)}
    expected = direct(record, axes)
    with patch.object(record, "pick", wraps=record.pick) as pick:
        assert to_json_plotly(view_update(record, {"axes": axes})) == to_json_plotly(expected)
        assert pick.call_count == 5
