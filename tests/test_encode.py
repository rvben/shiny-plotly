"""The figure JSON sent to the browser: what plotly would write, read off the figure in place."""

import asyncio
import datetime
import decimal
import json
import re
import sys
from collections import UserDict
from typing import Any, cast

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import plotly.io as pio
import pytest
from plotly.io.json import config as json_config

from shiny_plotly import _encode, fig_to_ui, render_plotly
from shiny_plotly._encode import prepare
from shiny_plotly._html import as_fig_dict

from helpers import run

DATES = pd.date_range("2026-01-01", periods=4, freq="h")

FIGURES = {
    "empty": lambda: go.Figure(),
    "lists": lambda: go.Figure(go.Scatter(x=[1, 2], y=[1.5, None], text=["<b>a/b</b>", "\u2028"])),
    "dtypes": lambda: go.Figure(
        [
            go.Scatter(y=np.array([1, 2, 3], dtype=dtype))
            for dtype in ("i1", "u1", "i2", "u2", "i4", "u4", "i8", "u8", "f4", "f8", "?")
        ]
    ),
    "wide integers": lambda: go.Figure(go.Scatter(y=np.array([1, 2**40]), x=[2**60, 3])),
    "gaps": lambda: go.Figure(go.Scatter(y=np.array([1.0, np.nan, np.inf]))),
    "two dimensions": lambda: go.Figure(
        go.Heatmap(z=np.arange(6.0).reshape(2, 3), customdata=np.arange(12).reshape(2, 3, 2))
    ),
    "strided and Fortran": lambda: go.Figure(
        go.Heatmap(z=np.asfortranarray(np.arange(12.0).reshape(3, 4))[::2], x=np.arange(8)[::2])
    ),
    "nested": lambda: go.Figure(
        go.Scatter(y=[1, 2], marker={"color": np.arange(2.0), "size": np.array([3, 4])}),
        layout={"meta": {"deep": ({"values": np.arange(3)}, [np.arange(2), 1])}},
    ),
    "keys plotly leaves alone": lambda: go.Figure(
        go.Choropleth(locations=["a"], z=np.arange(1), geojson={"bbox": np.arange(4)}),
        layout={
            "xaxis": {"range": np.array([0, 5])},
            "meta": {"layer": np.arange(2), "layers": [{"x": np.arange(2)}], "range": np.arange(2)},
        },
    ),
    "dates": lambda: go.Figure(
        [
            go.Scatter(x=DATES, y=np.arange(4)),
            go.Scatter(x=DATES.tz_localize("Europe/Brussels"), y=np.arange(4)),
            go.Scatter(x=[datetime.date(2026, 1, 1)], y=[datetime.datetime(2026, 1, 1, 12)]),
        ]
    ),
    "strings and mixed values": lambda: go.Figure(
        go.Bar(
            x=pd.Series(["a", "b"]),
            y=pd.Series([1, 2]),
            customdata=[["a", 1], [None, {"k": np.arange(2)}]],
            text=pd.Categorical(["u", "v"]),
        )
    ),
    "text columns": lambda: go.Figure(
        go.Scatter(
            x=pd.Series(["a", None, "c"], dtype=object),
            y=[1, 2, 3],
            text=np.array(["<u>", "v/w", "\u2028"]),
            customdata=pd.DataFrame({"t": ["p", "q", None], "n": [1, 2.5, 3], "d": DATES[:3]}),
            hovertext=pd.Series(["r", float("nan"), "s"], dtype=object),
        )
    ),
    "numpy values": lambda: go.Figure(
        go.Scatter(
            y=[np.float32(1.5), np.float64("nan"), np.int8(3)],
            meta=[np.True_, np.str_("s"), np.datetime64("2026-01-01T12:00:00", "s")],
        )
    ),
    "values missing from columns": lambda: go.Figure(
        go.Scatter(
            y=pd.Series([1, None, 3], dtype="Int64"),
            text=pd.Series(["a", None, "c"], dtype=object),
            customdata=np.array([["a", pd.NaT], ["b", DATES[0]]], dtype=object),
        )
    ),
    "pandas NA": lambda: with_pandas_na(),
    "pandas in metadata": lambda: go.Figure(
        go.Scatter(meta={"series": pd.Series([1.5, 2.5]), "index": pd.Index([1, 2])})
    ),
    "shapes and buttons": lambda: go.Figure(
        go.Scatter(y=[1]),
        layout={
            "shapes": [{"type": "line", "x0": 0, "x1": 1}],
            "updatemenus": [{"buttons": [{"method": "restyle", "args": ["y", [np.arange(2)]]}]}],
        },
    ),
    "frames": lambda: go.Figure(
        go.Scatter(y=np.arange(3)),
        frames=[go.Frame(name=str(i), data=[go.Scatter(y=np.arange(3) + i)]) for i in range(2)],
    ),
    "only plotly can clean": lambda: go.Figure(
        go.Scatter(y=[1], meta={"price": decimal.Decimal("1.5"), "when": DATES[0], "none": pd.NaT})
    ),
}


def with_pandas_na() -> go.Figure:
    fig = go.Figure(go.Scatter(y=[1, 2], text=pd.Series(["a", pd.NA], dtype="string")))
    try:
        pio.to_json(fig, validate=False)
    except TypeError:
        pytest.skip("this plotly cannot write pd.NA")
    return fig


def dates_to_the_second(figure: Any) -> Any:
    """``figure`` with ``.000000`` off its dates: plotly writes a datetime64 column to the
    microsecond when the figure also holds text, and to the second when it does not."""
    return json.loads(re.sub(r"(T\d\d:\d\d:\d\d)\.0+\"", r'\1"', json.dumps(figure)))


def as_plotly_sends(fig: Any) -> dict[str, Any]:
    return json.loads(cast(str, pio.to_json(fig, validate=False)))


def rendered(fig: Any, **options: Any) -> dict[str, Any]:
    return json.loads(cast(Any, run(render_plotly(**options).transform(fig)))["figure"])


@pytest.fixture(params=["orjson", "json"])
def engine(request, monkeypatch):
    if request.param == "orjson":
        pytest.importorskip("orjson")
    monkeypatch.setattr(json_config, "default_engine", request.param)
    return request.param


@pytest.mark.parametrize("name", FIGURES)
def test_a_figure_is_sent_as_plotly_serialises_it(name, engine):
    fig = FIGURES[name]()

    assert dates_to_the_second(rendered(fig)) == dates_to_the_second(as_plotly_sends(fig))


@pytest.mark.parametrize("name", FIGURES)
def test_a_figure_dict_is_sent_as_plotly_serialises_it(name, engine):
    fig_dict = FIGURES[name]().to_dict()

    assert dates_to_the_second(rendered(fig_dict)) == dates_to_the_second(as_plotly_sends(fig_dict))


@pytest.mark.parametrize("name", FIGURES)
def test_rendering_leaves_the_figure_as_it_was(name):
    """It is read in place, so an edit meant for the payload would show up in the app."""
    fig = FIGURES[name]()

    def stored() -> str:
        return repr((fig._data, fig._layout, [frame._props for frame in fig._frame_objs]))

    before = stored()

    rendered(fig, figurewidget_margins=True, theme="auto")
    fig_to_ui(fig, figurewidget_margins=True)

    assert stored() == before


def test_rendering_does_not_copy_the_figure(monkeypatch):
    """A figure's data and template take far longer to copy than to write out."""
    fig = go.Figure(go.Scatter(x=np.arange(3), y=[1, 2, 3], customdata=[{"k": 1}] * 3))
    expected = json.loads(cast(str, pio.to_json(fig, validate=False)))

    def refuse(*args, **kwargs):
        pytest.fail("the figure was copied")

    monkeypatch.setattr("plotly.basedatatypes.deepcopy", refuse)
    monkeypatch.setattr("copy.deepcopy", refuse)

    assert rendered(fig) == expected


def refuse_cleaning(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        pytest.fail("cleaned by plotly")

    monkeypatch.setattr("plotly.io._json.clean_to_json_compatible", refuse)


@pytest.mark.parametrize(
    "name", ["dates", "strings and mixed values", "text columns", "numpy values"]
)
def test_a_pandas_column_does_not_send_the_whole_figure_through_plotlys_cleaning(name, monkeypatch):
    """Which visits the template and every item of every list, once for each render."""
    pytest.importorskip("orjson")
    fig = FIGURES[name]()

    refuse_cleaning(monkeypatch)

    assert len(rendered(fig)["data"]) == len(fig._data)


@pytest.mark.parametrize("options", [{}, {"resample": 10}])
def test_text_in_a_dict_or_a_sampled_trace_is_not_cleaned_by_plotly_either(monkeypatch, options):
    pytest.importorskip("orjson")
    refuse_cleaning(monkeypatch)
    text = np.array([str(i) for i in range(50)])
    trace = {"type": "scatter", "mode": "lines", "y": np.arange(50), "text": text}

    for given in ({"data": [trace]}, go.Figure(trace)):
        sent = rendered(given, **options)["data"][0]["text"]
        assert set(sent) <= set(text)
        assert (len(sent) < 50) == bool(options)


def test_a_date_column_is_spelled_the_same_beside_a_text_column():
    pytest.importorskip("orjson")
    dates = np.array(["2026-01-01", "2026-01-02"], dtype="datetime64[us]")
    fig = go.Figure(go.Scatter(x=dates, y=[1, 2]))
    expected = rendered(fig)["data"][0]["x"]

    fig.update_traces(text=np.array(["a", "b"], dtype=object))

    assert (
        rendered(fig)["data"][0]["x"] == expected == ["2026-01-01T00:00:00", "2026-01-02T00:00:00"]
    )


@pytest.mark.parametrize("text", [None, np.array(["a", "b"], dtype=object)])
@pytest.mark.parametrize("unit", ["D", "s", "ms", "us", "ns"])
def test_a_missing_date_is_sent_as_missing(unit, text, engine):
    """orjson writes the integer behind it, a date in 1677 or 1970 that stretches the axis.
    Plotly passes that on, unless another value in the figure makes it write the date itself."""
    dates = np.array(["2026-01-01", "NaT"], dtype=f"datetime64[{unit}]")
    meta = {"last": dates[1], "all": [dates[1], 1], "columns": [dates]}
    fig = go.Figure(go.Scatter(x=dates, y=[1, 2], text=text, meta=meta))

    for given in (fig, {"data": [{"x": dates, "text": text, "meta": meta}]}):
        assert not re.search("1677-|1970-", str(fig_to_ui(given)))
        trace = rendered(given)["data"][0]
        assert trace["x"][0].startswith("2026-01-01")
        assert trace["x"][1] == "NaT"
        meta_sent = trace["meta"]
        assert meta_sent["last"] == meta_sent["all"][0] == meta_sent["columns"][0][1] == "NaT"


def test_a_missing_date_in_the_range_of_a_figure_dict_is_sent_as_missing(engine):
    """Plotly does not encode what is under ``range``; a figure's validator drops the date."""
    limits = np.array(["2026-01-01", "NaT"], dtype="datetime64[ns]")

    for given in (limits, list(limits)):
        sent = rendered({"layout": {"xaxis": {"range": given}}})
        assert sent["layout"]["xaxis"]["range"][1] == "NaT"


def test_containers_without_arrays_are_shared_and_the_others_replaced():
    plain, column = {"title": {"text": "t"}}, [1, 2]
    value = {"plain": plain, "column": column, "rows": [{"y": np.arange(2)}, plain]}

    encoded = prepare(value, encode=True)

    assert encoded["plain"] is plain
    assert encoded["column"] is column
    assert encoded["rows"][1] is plain
    assert isinstance(value["rows"][0]["y"], np.ndarray)
    assert prepare(plain, encode=True) is plain
    mixed = [{"k": 1}, [2]]
    assert prepare(mixed, encode=True) is mixed


def test_neither_numpy_nor_pandas_is_needed(monkeypatch):
    """Plotly requires neither, so a figure of lists can be rendered without them."""
    for module in ("numpy", "pandas"):
        monkeypatch.delitem(sys.modules, module)
    _encode._is_written_well.cache_clear()
    dates = {"x": [datetime.date(2026, 1, 1), None], "last": datetime.date(2026, 1, 2)}

    assert prepare(dates, encode=False) is dates

    _encode._is_written_well.cache_clear()  # what was asked without the modules loaded


def test_map_data_is_not_searched():
    """It is JSON already, and can hold far more points than the rest of the figure."""

    class Unread(dict):
        def items(self):
            pytest.fail("read")

    geojson = Unread(type="FeatureCollection")
    if not _encode._is_skipped_key("geojson"):
        pytest.skip("this plotly names no keys to leave alone")

    assert prepare({"geojson": geojson}, encode=True)["geojson"] is geojson


def test_without_plotlys_binary_encoder_arrays_are_sent_as_lists(monkeypatch):
    monkeypatch.setattr(_encode, "_typed_array_spec", None)

    assert rendered(go.Figure(go.Scatter(y=np.arange(3.0))))["data"][0]["y"] == [0, 1, 2]


def test_a_fragment_embedded_in_html_holds_arrays_as_plotly_encodes_them():
    fig = go.Figure(go.Scatter(y=np.arange(3.0)))
    (encoded,) = as_plotly_sends(fig)["data"]

    # The JSON escapes of plotly are undone first, as a script element would.
    html = str(fig_to_ui(fig)).replace("\\u002f", "/")

    assert f'"y":{json.dumps(encoded["y"], separators=(",", ":"))}' in html


def test_a_fragment_embedded_in_html_keeps_plotlys_escapes():
    text = "</script><script>alert(1)</script>"
    html = str(fig_to_ui(go.Figure(go.Scatter(y=[1], text=[text]))))

    if text in str(pio.to_html(go.Figure(go.Scatter(y=[1], text=[text])), full_html=False)):
        pytest.skip("this plotly does not escape")
    assert text not in html


@pytest.mark.parametrize("options", [{}, {"resample": 10}])
def test_a_figure_with_its_own_to_dict_is_sent_as_that_dict(options):
    raw = {"data": [{"type": "scatter", "y": np.arange(2)}]}

    class Custom(go.Figure):
        def to_dict(self):
            return raw

    sent = rendered(Custom(), figurewidget_margins=True, **options)

    assert sent["data"] == [{"type": "scatter", "y": [0, 1]}], "its arrays included"
    assert '"y":[0,1]' in str(fig_to_ui(Custom()))
    assert sent["layout"]["margin"] == {"l": 16, "t": 32, "r": 16, "b": 16}
    assert list(raw) == ["data"], "the dict is the subclass's own"


@pytest.mark.parametrize("attribute, kind", [("_data", tuple), ("_layout", UserDict)])
def test_a_figure_stored_in_another_way_is_read_through_to_dict(attribute, kind):
    fig = go.Figure(go.Scatter(y=[1, 2]), layout={"title": {"text": "t"}})
    expected = rendered(fig)
    vars(fig)[attribute] = kind(getattr(fig, attribute))

    assert as_fig_dict(fig)["data"][0] is not fig._data[0]
    assert rendered(fig) == expected


@pytest.mark.parametrize("options", [{}, {"resample": 10}])
def test_a_figure_changed_while_the_templates_are_sent_is_sent_as_it_was(monkeypatch, options):
    """The one await of a render is where other app code gets to run."""
    fig = go.Figure(go.Scatter(x=np.arange(50.0), y=np.arange(50.0), name="before"))
    fig.add_trace(go.Scatter(y=[1, 2], name="before"))  # nothing to encode, so not replaced
    renderer = render_plotly(theme="auto", **options)
    expected = rendered(fig, theme="auto", **options)
    sending = asyncio.Event()

    async def cache_templates():
        sending.set()
        await asyncio.sleep(0)
        return None

    monkeypatch.setattr(renderer, "_cache_templates", cache_templates)

    async def scenario() -> Any:
        render = asyncio.ensure_future(cast(Any, renderer.transform(fig)))
        await sending.wait()
        for trace in cast(Any, fig.data):
            trace.update(name="after", y=[0])
        return await render

    assert json.loads(run(scenario())["figure"]) == expected


def test_columns_in_update_arguments_keep_gaps_and_offsets(engine):
    values = {
        "x": [pd.to_datetime(["2026-01-01", None])],
        "customdata": [pd.Series(pd.to_datetime(["2026-01-01", None], utc=True))],
        "text": [pd.Series(["hi", pd.NA], dtype="string")],
        "y": [pd.Series([2, 3])],
        "meta": [pd.Timestamp("2026-01-01T04:05:06.112233445Z")],
    }
    encoded = pio.json.to_json_plotly(prepare(values, encode=False))
    assert isinstance(encoded, str)
    sent = json.loads(encoded)
    assert sent["x"][0][0].startswith("2026-01-01")
    assert sent["x"][0][1] in (None, "NaT")
    assert sent["customdata"] == [["2026-01-01T00:00:00+00:00", None]]
    assert sent["text"] == [["hi", None]]
    assert sent["y"] == [[2, 3]]
    assert sent["meta"] == ["2026-01-01T04:05:06.112233445+00:00"]


@pytest.mark.parametrize("path", ["map.layers", "map.layers[0].source", "geojson.features"])
def test_map_updates_do_not_walk_geojson(path):
    class Coordinates(list):
        def __iter__(self):
            pytest.fail("walked coordinates")

    data = {path: {"coordinates": Coordinates([[1, 2]])}}
    assert prepare(data, encode=False) is data


@pytest.mark.parametrize("unit", ["ns", "us"])
def test_duration_columns_remain_iso_durations(engine, unit):
    times = pd.to_timedelta(["2 days 01:02:03", None]).astype(f"timedelta64[{unit}]")
    args = prepare([times, pd.Series(times)], encode=False)
    encoded = pio.json.to_json_plotly(args)
    assert isinstance(encoded, str)
    assert json.loads(encoded) == [["P2DT1H2M3S", None]] * 2
