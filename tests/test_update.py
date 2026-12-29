"""extend_traces, restyle and relayout: in-place updates sent to a drawn figure."""

import json

import plotly.graph_objects as go
import pytest
from shiny import App, Inputs, Outputs, Session, module, reactive, ui
from starlette.testclient import TestClient

from shiny_plotly import (
    add_traces,
    delete_traces,
    extend_traces,
    output_plotly,
    prepend_traces,
    relayout,
    render_plotly,
    restyle,
    update,
)

from helpers import run


def bar() -> go.Figure:
    return go.Figure(go.Bar(x=["a", "b"], y=[1, 2]))


@module.server
def mod_server(input: Inputs, output: Outputs, session: Session):
    @render_plotly
    def fig():
        return bar()

    @reactive.effect
    @reactive.event(input.go)
    async def _():
        await relayout("fig", {"title.text": "from the module"})


def make_app() -> App:
    np = pytest.importorskip("numpy")
    app_ui = ui.page_fluid(
        ui.input_action_button("go", "go"),
        output_plotly("fig"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def fig():
            return bar()

        @reactive.effect
        @reactive.event(input.go)
        async def _():
            await extend_traces("fig", {"y": [np.array([3.5])]}, max_points=10)
            await extend_traces("fig", {"x": [["c"]], "y": [[4]]}, indices=0)
            await restyle("fig", {"marker.color": "red"})
            await restyle("fig", {"opacity": [0.5, 1]}, indices=[0, 1])
            await relayout("fig", {"title.text": "updated"})
            await add_traces("fig", {"y": [7], "type": "bar"})
            await add_traces("fig", go.Scatter(y=[1, 2]), indices=0)
            await delete_traces("fig", 1)
            await prepend_traces("fig", {"y": [[0]]}, indices=0, max_points=4)
            await update("fig", restyle={"marker.color": "red"}, relayout={"title.text": "u"})
            await update("fig", restyle={"opacity": [0.5]}, indices=[0])
            # What a dataframe or an event hands back: numpy integers, not Python ints.
            await extend_traces("fig", {"y": [[5]]}, indices=np.int64(0), max_points=np.int32(3))
            await restyle("fig", {"opacity": [1]}, indices=np.array([0]))

        mod_server("m")

    return App(app_ui, server)


MESSAGE_COUNT = 14


def custom_messages(client: TestClient) -> list[dict]:
    """Press the button like the browser would and collect the shiny-plotly messages."""
    with client.websocket_connect("/websocket/") as ws:
        ws.receive_json()
        ws.send_json({"method": "init", "data": {}})
        ws.send_json({"method": "update", "data": {"go": 1, "m-go": 1}})
        found: list[dict] = []
        for _ in range(80):
            msg = ws.receive_json()
            if "custom" in msg and "shiny-plotly" in msg["custom"]:
                found.append(msg["custom"]["shiny-plotly"])
            if len(found) == MESSAGE_COUNT:
                return found
        pytest.fail(f"expected {MESSAGE_COUNT} shiny-plotly messages, got {found}")


@pytest.fixture(scope="module")
def messages() -> list[dict]:
    with TestClient(make_app()) as client:
        received = custom_messages(client)

    # Shiny can schedule the two effects in either order. The messages emitted
    # by each effect must still arrive in the order that effect sent them.
    root = [message for message in received if message["id"] == "fig"]
    module = [message for message in received if message["id"] == "m-fig"]
    assert len(root) == 13
    assert len(module) == 1
    return root + module


def test_extend_traces_sends_plotly_serialised_data_indices_and_max_points(messages):
    first, second = messages[0], messages[1]

    assert first["id"] == "fig"
    assert first["method"] == "extendTraces"
    assert json.loads(first["args"]) == [{"y": [[3.5]]}, None, 10]
    assert json.loads(second["args"]) == [{"x": [["c"]], "y": [[4]]}, [0], None]


def test_restyle_sends_the_update_and_optional_indices(messages):
    first, second = messages[2], messages[3]

    assert first["method"] == "restyle"
    assert json.loads(first["args"]) == [{"marker.color": "red"}, None]
    assert json.loads(second["args"]) == [{"opacity": [0.5, 1]}, [0, 1]]


def test_relayout_sends_the_layout_update(messages):
    msg = messages[4]

    assert msg["method"] == "relayout"
    assert json.loads(msg["args"]) == [{"title.text": "updated"}]


def test_add_traces_normalizes_one_trace_and_optional_indices(messages):
    first, second = messages[5], messages[6]

    assert first["method"] == "addTraces"
    assert json.loads(first["args"]) == [[{"y": [7], "type": "bar"}]]
    assert json.loads(second["args"]) == [[{"y": [1, 2], "type": "scatter"}], [0]]


def test_delete_traces_sends_the_indices(messages):
    msg = messages[7]

    assert msg["method"] == "deleteTraces"
    assert json.loads(msg["args"]) == [[1]]


def test_prepend_traces_mirrors_extend_traces(messages):
    msg = messages[8]

    assert msg["method"] == "prependTraces"
    assert json.loads(msg["args"]) == [{"y": [[0]]}, [0], 4]


def test_update_sends_restyle_and_relayout_in_one_call(messages):
    both, restyle_only = messages[9], messages[10]

    assert both["method"] == "update"
    assert json.loads(both["args"]) == [{"marker.color": "red"}, {"title.text": "u"}]
    assert json.loads(restyle_only["args"]) == [{"opacity": [0.5]}, {}, [0]]


def test_numpy_integers_are_taken_as_indices_and_max_points(messages):
    extend, restyle_np = messages[11], messages[12]

    assert json.loads(extend["args"]) == [{"y": [[5]]}, [0], 3]
    assert json.loads(restyle_np["args"]) == [{"opacity": [1]}, [0]]


def test_ids_are_namespaced_inside_a_module(messages):
    msg = messages[13]

    assert msg["id"] == "m-fig"
    assert json.loads(msg["args"]) == [{"title.text": "from the module"}]


@pytest.mark.parametrize("bad", [0, -5, 2.5, "100", True])
def test_max_points_must_be_a_positive_integer(bad):
    """A bool too: plotly.js reads a JSON true as non-numeric and quietly drops the cap."""
    with pytest.raises(ValueError, match="max_points"):
        run(extend_traces("fig", {"y": [[1]]}, max_points=bad))


@pytest.mark.parametrize("bad", [0, -5, 2.5, "100", True])
def test_prepend_traces_max_points_must_be_a_positive_integer(bad):
    with pytest.raises(ValueError, match="max_points"):
        run(prepend_traces("fig", {"y": [[1]]}, max_points=bad))


@pytest.mark.parametrize("bad", [0.5, "0", True, None])
def test_indices_must_be_integers(bad):
    """Caught here, where the call is, rather than as a plotly.js error in the browser."""
    with pytest.raises(ValueError, match="indices"):
        run(restyle("fig", {"opacity": 1}, indices=[0, bad]))
    with pytest.raises(ValueError, match="indices"):
        run(delete_traces("fig", bad if bad is not None else 1.5))  # type: ignore[arg-type]


def test_numpy_non_integers_are_refused_like_their_python_counterparts():
    np = pytest.importorskip("numpy")
    with pytest.raises(ValueError, match="max_points"):
        run(extend_traces("fig", {"y": [[1]]}, max_points=np.float64(3)))
    with pytest.raises(ValueError, match="max_points"):
        run(extend_traces("fig", {"y": [[1]]}, max_points=np.bool_(True)))
    with pytest.raises(ValueError, match="indices"):
        run(restyle("fig", {"opacity": 1}, indices=np.array([0.5])))
    # numpy before 2.3 still reads its bools as indices 0 and 1, warning only.
    with pytest.raises(ValueError, match="indices"):
        run(restyle("fig", {"opacity": 1}, indices=np.True_))
    with pytest.raises(ValueError, match="indices"):
        run(restyle("fig", {"opacity": 1}, indices=np.array([True, False])))


def test_add_traces_requires_at_least_one_trace():
    with pytest.raises(ValueError, match="trace"):
        run(add_traces("fig", []))


def test_delete_traces_requires_indices():
    with pytest.raises(ValueError, match="indices"):
        run(delete_traces("fig", None))  # type: ignore[arg-type]


def test_update_requires_restyle_or_relayout():
    with pytest.raises(ValueError, match="restyle"):
        run(update("fig"))


def test_outside_a_session_it_fails_loudly():
    with pytest.raises(RuntimeError):
        run(relayout("fig", {"title.text": "x"}))


@pytest.mark.parametrize("engine", ["json", "orjson"])
def test_updates_preserve_missing_dates_and_numeric_gaps(engine, monkeypatch):
    from plotly.io.json import config

    if engine == "orjson":
        pytest.importorskip("orjson")
    monkeypatch.setattr(config, "default_engine", engine)
    np = pytest.importorskip("numpy")
    dates = np.array(["2026-01-01", "NaT"], dtype="datetime64[ns]")
    data = {"x": [dates], "y": [np.array([1.5, np.nan])]}

    def server(input, output, session):
        @reactive.effect
        async def send():
            await extend_traces("fig", data, indices=0)
            await update(
                "fig",
                restyle={"text": [np.array(["a", "b"], dtype=object)]},
                relayout={"xaxis.range": dates},
                indices=0,
            )

    with (
        TestClient(App(ui.page_fluid(output_plotly("fig")), server)) as client,
        client.websocket_connect("/websocket/") as ws,
    ):
        ws.receive_json()
        ws.send_json({"method": "init", "data": {}})
        received = []
        for _ in range(20):
            message = ws.receive_json()
            if "shiny-plotly" in message.get("custom", {}):
                received.append(json.loads(message["custom"]["shiny-plotly"]["args"]))
            if len(received) == 2 or message.get("busy") == "idle":
                break

    extended, updated = received
    assert extended[0]["x"][0][0].startswith("2026-01-01")
    assert extended[0]["x"][0][1] == "NaT"
    assert extended[0]["y"] == [[1.5, None]]
    assert updated[0]["text"] == [["a", "b"]]
    assert updated[1]["xaxis.range"] == extended[0]["x"][0]
    assert data["x"][0] is dates
    assert np.isnat(dates[1])


def test_plain_updates_take_one_pass_and_nested_dates_still_get_prepared(monkeypatch):
    from plotly.io.json import config, to_json_plotly

    from shiny_plotly import _update

    pytest.importorskip("orjson")
    np = pytest.importorskip("numpy")
    monkeypatch.setattr(config, "default_engine", "orjson")
    prepared = []
    original = _update.prepare

    def track(value, *, encode):
        prepared.append(value)
        return original(value, encode=encode)

    monkeypatch.setattr(_update, "prepare", track)

    class Sink:
        def ns(self, name):
            return name

        def root_scope(self):
            return self

        async def send_custom_message(self, kind, message):
            self.args = message["args"]

    from typing import cast

    sink = Sink()
    session = cast(Session, sink)
    column = [1.5, None, *range(10000)]
    data = {"y": [column]}
    run(update("fig", restyle=data, session=session))
    assert json.loads(sink.args) == [data, {}]
    assert not prepared
    column.append(np.datetime64("NaT", "ns"))
    run(update("fig", restyle=data, session=session))
    assert json.loads(sink.args)[0]["y"][0][-1] == "NaT"
    text = {"text": ["</script>\u2028\u2029"]}
    run(update("fig", restyle=text, session=session))
    assert json.loads(sink.args) == json.loads(to_json_plotly([text, {}]))
    assert not any(char in sink.args for char in "<>/\u2028\u2029")
    assert len(prepared) == 0
