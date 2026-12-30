"""Shiny apps exercised by the browser tests."""

import asyncio
import json
from collections.abc import Awaitable, Callable
from typing import Any

import numpy as np
import plotly.graph_objects as go
from shiny import App, Inputs, Outputs, Session, module, reactive, render, ui

from shiny_plotly import (
    add_traces,
    delete_traces,
    extend_traces,
    output_plotly,
    plotly_js,
    prepend_traces,
    relayout,
    render_plotly,
    restyle,
    update,
)

CLICK_TO_INPUT = """
document.getElementById('{plot_id}').on('plotly_click', function (ev) {
    Shiny.setInputValue('clicked', ev.points[0].x, {priority: 'event'});
});
"""


def bars(n: int) -> go.Figure:
    xs = [f"x{i}" for i in range(n)]
    return go.Figure(go.Bar(x=xs, y=list(range(1, n + 1))))


def make_app() -> App:
    """Fill card plus fixed-height plot; ``plotly_js()`` loaded with the page."""
    app_ui = ui.page_fillable(
        ui.input_slider("n", "Bars", min=1, max=50, value=3),
        ui.input_checkbox("fail", "Fail"),
        ui.input_checkbox("hide", "Hide"),
        ui.output_text("click_info"),
        ui.card(
            ui.card_header("card"),
            output_plotly("fig"),
            full_screen=True,
            id="card",
        ),
        output_plotly("fixed"),
        plotly_js(),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        clicks = reactive.value(0)

        @reactive.calc
        def n() -> int:
            return int(input.n())

        @render_plotly(post_script=CLICK_TO_INPUT)
        def fig():
            if input.fail():
                raise ValueError("the figure failed on purpose")
            if input.hide():
                return None
            return bars(n())

        @render_plotly(height="220px", width="400px")
        def fixed():
            # uirevision keeps the zoom a user dragged across re-renders.
            return bars(n()).update_layout(uirevision="keep")

        @reactive.effect
        @reactive.event(input.clicked)
        def _count_clicks():
            clicks.set(clicks() + 1)

        @render.text
        def click_info():
            if clicks() == 0:
                return "clicked nothing"
            return f"clicked {input.clicked()} ({clicks()})"

    return App(app_ui, server)


def make_lazy_app() -> App:
    """No page-level ``plotly_js()``: the bundle must arrive with the output."""
    app_ui = ui.page_fluid(output_plotly("lazy"))

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def lazy():
            return bars(2)

    return App(app_ui, server)


# --- events to inputs -------------------------------------------------------------------


def as_text(value: Any) -> str:
    """Sorted JSON, so a test can parse exactly what the server received."""
    return json.dumps(value, sort_keys=True)


@module.ui
def events_mod_ui():
    return ui.div(output_plotly("fig", height="200px", width="300px"), ui.output_text("out"))


@module.server
def events_mod_server(input: Inputs, output: Outputs, session: Session):
    @render_plotly(events="click")
    def fig():
        return bars(3)

    @render.text
    def out():
        return as_text(input.fig_click()["points"][0]["x"]) if input.fig_click.is_set() else "-"


def make_events_app() -> App:
    """Every event wired to an input, echoed as JSON; a module instance checks namespacing."""
    app_ui = ui.page_fluid(
        ui.input_slider("n", "Bars", min=2, max=8, value=3),
        output_plotly("fig", height="300px", width="500px"),
        output_plotly("sel", height="300px", width="500px"),
        output_plotly("dense", height="300px", width="500px"),
        output_plotly("leg", height="300px", width="500px"),
        output_plotly("heat", height="300px", width="500px"),
        ui.output_text("click_out"),
        ui.output_text("click_count"),
        ui.output_text("hover_out"),
        ui.output_text("relayout_out"),
        ui.output_text("selected_out"),
        ui.output_text("dense_out"),
        ui.output_text("legendclick_out"),
        ui.output_text("legenddbl_out"),
        ui.output_text("dbl_out"),
        ui.output_text("heat_out"),
        events_mod_ui("m"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        clicks = reactive.value(0)

        @render_plotly(events=("click", "hover", "relayout"))
        def fig():
            n = int(input.n())
            # 2-D numpy customdata travels as bdata; the event must hand back plain lists.
            fig = bars(n)
            fig.data[0].customdata = np.arange(2 * n).reshape(n, 2)
            return fig

        @render_plotly(events=["selected"])
        def sel():
            return bars(4).update_layout(dragmode="select")

        @render_plotly(events="selected", max_event_points=3)
        def dense():
            fig = go.Figure(go.Scatter(x=list(range(8)), y=[1] * 8, mode="markers"))
            return fig.update_layout(dragmode="select")

        @render_plotly(events=("doubleclick", "legendclick", "legenddoubleclick"))
        def leg():
            return go.Figure(
                [go.Scatter(y=[1, 2], name="alpha"), go.Scatter(y=[2, 1], name="beta")]
            )

        @render_plotly(events="click")
        def heat():
            # A cell is addressed by [row, column], and its customdata is itself a list:
            # 3-D numpy customdata, which travels as bdata.
            return go.Figure(
                go.Heatmap(z=[[1, 2], [3, 4]], customdata=np.arange(8).reshape(2, 2, 2))
            )

        @reactive.effect
        @reactive.event(input.fig_click)
        def _count():
            clicks.set(clicks() + 1)

        @render.text
        def click_out():
            return as_text(input.fig_click()) if input.fig_click.is_set() else "-"

        @render.text
        def click_count():
            return str(clicks())

        @render.text
        def hover_out():
            return as_text(input.fig_hover()) if input.fig_hover.is_set() else "-"

        @render.text
        def relayout_out():
            return as_text(input.fig_relayout()) if input.fig_relayout.is_set() else "-"

        @render.text
        def selected_out():
            return as_text(input.sel_selected()) if input.sel_selected.is_set() else "-"

        @render.text
        def dense_out():
            return as_text(input.dense_selected()) if input.dense_selected.is_set() else "-"

        @render.text
        def legendclick_out():
            return as_text(input.leg_legendclick()) if input.leg_legendclick.is_set() else "-"

        @render.text
        def legenddbl_out():
            if not input.leg_legenddoubleclick.is_set():
                return "-"
            return as_text(input.leg_legenddoubleclick())

        @render.text
        def dbl_out():
            return as_text(input.leg_doubleclick()) if input.leg_doubleclick.is_set() else "-"

        @render.text
        def heat_out():
            return as_text(input.heat_click()) if input.heat_click.is_set() else "-"

        events_mod_server("m")

    return App(app_ui, server)


# --- in-place updates -------------------------------------------------------------------


@module.ui
def live_mod_ui():
    return ui.div(
        output_plotly("fig", height="200px", width="300px"),
        ui.input_action_button("recolor", "recolor"),
    )


@module.server
def live_mod_server(input: Inputs, output: Outputs, session: Session):
    @render_plotly
    def fig():
        return bars(2)

    @reactive.effect
    @reactive.event(input.recolor)
    async def _recolor():
        await restyle("fig", {"marker.color": "rgb(255, 0, 0)"})


def make_live_app() -> App:
    """Buttons that update drawn figures in place; one update is sent before its figure."""
    app_ui = ui.page_fluid(
        ui.input_action_button("tick", "tick"),
        ui.input_action_button("recolor", "recolor"),
        ui.input_action_button("retitle", "retitle"),
        ui.input_action_button("redraw", "redraw"),
        ui.input_action_button("nowhere", "nowhere"),
        ui.input_action_button("race_second", "race second"),
        ui.input_action_button("addtrace", "add trace"),
        ui.input_action_button("deltrace", "delete trace"),
        ui.input_action_button("prepend", "prepend"),
        ui.input_action_button("combo", "combo"),
        output_plotly("live", height="300px", width="500px"),
        output_plotly("late", height="200px", width="300px"),
        output_plotly("race", height="200px", width="300px"),
        live_mod_ui("m"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def live():
            input.redraw()  # a re-render starts over from this figure
            return go.Figure([go.Scatter(y=[1, 2, 3]), go.Scatter(y=[3, 2, 1])])

        @reactive.effect
        @reactive.event(input.tick)
        async def _tick():
            await extend_traces("live", {"y": [[input.tick() + 3]]}, indices=0, max_points=4)

        @reactive.effect
        @reactive.event(input.recolor)
        async def _recolor():
            await restyle("live", {"marker.color": "rgb(255, 0, 0)"}, indices=1)

        @reactive.effect
        @reactive.event(input.retitle)
        async def _retitle():
            await relayout("live", {"title.text": f"title {input.retitle()}"})

        @reactive.effect
        @reactive.event(input.nowhere)
        async def _nowhere():
            await relayout("absent", {"title.text": "dropped"})

        @reactive.effect
        @reactive.event(input.addtrace)
        async def _addtrace():
            await add_traces("live", go.Scatter(y=[9, 8, 7]))

        @reactive.effect
        @reactive.event(input.deltrace)
        async def _deltrace():
            await delete_traces("live", 2)

        @reactive.effect
        @reactive.event(input.prepend)
        async def _prepend():
            await prepend_traces("live", {"y": [[0], [4]]}, max_points=3)

        @reactive.effect
        @reactive.event(input.combo)
        async def _combo():
            await update(
                "live",
                restyle={"marker.color": "rgb(0, 128, 0)"},
                relayout={"title.text": "combo"},
                indices=[0],
            )

        @render_plotly
        async def late():
            await asyncio.sleep(0.8)  # the updates below are sent before this figure exists
            return go.Figure(go.Scatter(y=[1]))

        @reactive.effect
        async def _before_the_first_draw():
            await extend_traces("late", {"y": [[9]]})
            await relayout("late", {"title.text": "queued"})

        @render_plotly
        async def race():
            await asyncio.sleep(0.8)
            return go.Figure(go.Scatter(y=[1]))

        @reactive.effect
        async def _race_before_the_first_draw():
            await relayout("race", {"title.text": "first"})

        @reactive.effect
        @reactive.event(input.race_second)
        async def _race_second():
            await relayout("race", {"title.text": "second"})

        live_mod_server("m")

    return App(app_ui, server)


# --- dark mode ------------------------------------------------------------------------------


def make_dark_app() -> App:
    """The README recipe next to the theme option, both driven by the color mode input."""
    app_ui = ui.page_fillable(
        ui.input_dark_mode(id="mode", mode="light"),
        ui.input_action_button("redraw_auto", "redraw auto"),
        ui.card(output_plotly("sales")),
        ui.card(output_plotly("auto")),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def sales():
            template = "plotly_dark" if input.mode() == "dark" else "plotly"
            fig = bars(3).update_layout(template=template)
            # The page's background shows through, so the graph blends into the card.
            return fig.update_layout(paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)")

        @render_plotly(theme="auto")
        def auto():
            # Independent of input.mode: a mode flip cannot re-render this output, so any
            # template change a test observes was made in the browser.
            return bars(3 + input.redraw_auto() % 2)

    return App(app_ui, server)


def make_theme_app() -> App:
    """A theme pair on a page with no color mode input: the OS preference decides."""
    app_ui = ui.page_fluid(ui.card(output_plotly("styled")))

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly(theme=("seaborn", {"layout": {"font": {"color": "rgb(200, 100, 50)"}}}))
        def styled():
            return bars(3)

    return App(app_ui, server)


def make_hidden_app() -> App:
    """One chart per way a page can hide one, plus one that is merely below the fold.

    Shiny does not render an output the browser reports as hidden, which is what the
    README tells readers to lean on. Every container that hides a chart is here, each
    chart with its own bar count so a reveal proves which one arrived, and the chart
    3000px down the page is the control: hiding is not scrolling, so that one is drawn
    at load and its presence proves a test can see a chart when there is one.
    """
    app_ui = ui.page_fluid(
        ui.tags.script(
            # shiny:idle fires once nothing is left to render, so a test can read "not
            # drawn" without a sleep and know it did not simply look too early.
            "$(document).on('shiny:idle', function () {"
            " window.shinyIdleCount = (window.shinyIdleCount || 0) + 1; });"
        ),
        ui.navset_tab(
            ui.nav_panel("First", output_plotly("first", height="150px")),
            ui.nav_panel("Second", output_plotly("second", height="150px")),
            id="tab",
        ),
        ui.navset_card_tab(
            ui.nav_panel("Card one", "nothing here"),
            ui.nav_panel("Card two", output_plotly("card", height="150px")),
            id="card_tab",
        ),
        ui.navset_pill(
            ui.nav_panel("Pill one", "nothing here"),
            ui.nav_panel("Pill two", output_plotly("pill", height="150px")),
            id="pill",
        ),
        ui.accordion(
            ui.accordion_panel("Open section", "nothing here", value="open"),
            ui.accordion_panel("Folded section", output_plotly("folded", height="150px")),
            id="accordion",
            open="open",
            multiple=True,
        ),
        ui.input_switch("show_conditional", "Show the conditional chart", value=False),
        ui.panel_conditional(
            "input.show_conditional", output_plotly("conditional", height="150px")
        ),
        ui.input_switch("show_swapped", "Swap the hidden navset to its chart", value=False),
        ui.navset_hidden(
            ui.nav_panel(None, "nothing here", value="nothing"),
            ui.nav_panel(None, output_plotly("swapped", height="150px"), value="chart"),
            id="swap",
            selected="nothing",
        ),
        ui.div(style="height: 3000px"),
        output_plotly("below", height="150px"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def first():
            return bars(2)

        @render_plotly
        def second():
            return bars(3)

        @render_plotly
        def card():
            return bars(4)

        @render_plotly
        def pill():
            return bars(5)

        @render_plotly
        def folded():
            return bars(6)

        @render_plotly
        def conditional():
            return bars(7)

        @render_plotly
        def swapped():
            return bars(8)

        @render_plotly
        def below():
            return bars(9)

        @reactive.effect
        def _swap_hidden_navset():
            # shiny 1.0, the dependency floor, calls this update_navs; 1.7 renamed it.
            update = getattr(ui, "update_navset", None) or ui.update_navs
            update("swap", selected="chart" if input.show_swapped() else "nothing")

    return App(app_ui, server)


def make_own_mode_app() -> App:
    """The README's recipe for driving the color mode from a control of your own."""
    app_ui = ui.page_fluid(
        ui.input_switch("night", "Night mode"),
        ui.tags.script(
            """
            Shiny.addCustomMessageHandler("color-mode", function (message) {
              document.documentElement.setAttribute("data-bs-theme", message.mode);
            });
            """
        ),
        ui.card(output_plotly("own")),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @reactive.effect
        async def _apply_mode():
            mode = "dark" if input.night() else "light"
            await session.send_custom_message("color-mode", {"mode": mode})

        @render_plotly(theme="auto")
        def own():
            # Independent of the switch: a template change a test sees was made in the browser.
            return bars(3)

    return App(app_ui, server)


def make_scoped_theme_app() -> App:
    """Two charts on one theme, one of them inside a panel that sets its own color mode."""
    app_ui = ui.page_fluid(
        ui.input_dark_mode(id="mode", mode="light"),
        ui.card(output_plotly("page")),
        ui.div(ui.card(output_plotly("panel")), id="dark_panel", data_bs_theme="dark"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly(theme="auto")
        def page():
            return bars(3)

        @render_plotly(theme="auto")
        def panel():
            return bars(3)

    return App(app_ui, server)


def make_post_script_app() -> App:
    """A chart whose post_script throws, with every feature that runs after it switched on."""
    app_ui = ui.page_fluid(
        ui.input_action_button("grow", "grow"),
        output_plotly("fig", height="300px", width="500px"),
        ui.output_text("click_out"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly(
            post_script="throw new Error('post_script failed');", events="click", theme="auto"
        )
        def fig():
            return bars(3)

        @reactive.effect
        @reactive.event(input.grow)
        async def _grow():
            await extend_traces("fig", {"x": [["x3"]], "y": [[4]]}, 0)

        @render.text
        def click_out():
            return as_text(input.fig_click()) if input.fig_click.is_set() else "-"

    return App(app_ui, server)


def burst_steps() -> list[Callable[[str], Awaitable[None]]]:
    """
    Every kind of held update, each a call taking the output id.

    Runs of extends and prepends that can merge, broken up by what must not merge with
    them: a relayout, a restyle, a change of max_points, other data keys, other indices.
    """
    steps: list[Callable[[str], Awaitable[None]]] = []
    for i in range(20):
        steps.append(
            lambda id, i=i: extend_traces(id, {"x": [[f"e{i}"]], "y": [[i]]}, 0, max_points=10)
        )
    # Each run below differs from the one before it in one thing only.
    for i in range(6):  # the cap
        steps.append(
            lambda id, i=i: extend_traces(id, {"x": [[f"f{i}"]], "y": [[100 + i]]}, 0, max_points=4)
        )
    for i in range(3):  # the attributes
        steps.append(lambda id, i=i: extend_traces(id, {"y": [[200 + i]]}, 0, max_points=4))
    steps.append(lambda id: relayout(id, {"title.text": "mid"}))
    for i in range(8):
        steps.append(lambda id, i=i: extend_traces(id, {"y": [[i], [-i]]}, [1, 2]))
    for i in range(4):  # the indices
        steps.append(lambda id, i=i: extend_traces(id, {"y": [[10 + i], [-10 - i]]}, [2, 1]))
    for i in range(10):
        steps.append(
            lambda id, i=i: prepend_traces(id, {"y": [[-100 - i, -200 - i]]}, 1, max_points=15)
        )
    steps.append(lambda id: restyle(id, {"opacity": [0.5]}, [2]))
    for i in range(3):
        steps.append(lambda id, i=i: prepend_traces(id, {"y": [[i]]}, [2]))
    return steps


def make_held_app() -> App:
    """One chart drawn, one in a hidden tab, and a button sending both the same burst."""
    app_ui = ui.page_fluid(
        ui.input_action_button("burst", "burst"),
        ui.output_text("sent"),
        output_plotly("shown", height="200px"),
        ui.navset_tab(
            ui.nav_panel("Empty", "nothing here"),
            ui.nav_panel("Held", output_plotly("held", height="200px")),
            id="tab",
        ),
    )

    def figure() -> go.Figure:
        return go.Figure(
            [
                go.Scatter(x=["a", "b"], y=[1, 2]),
                go.Scatter(y=[5, 6, 7]),
                go.Scatter(y=[8]),
            ]
        )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def shown():
            return figure()

        @render_plotly
        def held():
            return figure()

        done = reactive.value(0)

        @reactive.effect
        @reactive.event(input.burst)
        async def _burst():
            for step in burst_steps():
                await step("shown")
                await step("held")
            done.set(done() + 1)

        @render.text
        def sent():
            return f"sent {done()}"

    return App(app_ui, server)


def make_arrays_app() -> App:
    """
    Figures built from numpy, which plotly 6 sends as binary, updated in place.

    Each button extends or prepends one output, with plain lists and with numpy arrays of
    other dtypes than the figure's: the int8 a small ``np.arange`` travels as must take a
    300 and a 0.5, and no update may reach the figure in any other form than its values.
    """
    app_ui = ui.page_fluid(
        ui.input_action_button("extend_plain", "extend plain"),
        ui.input_action_button("extend_capped", "extend capped"),
        ui.input_action_button("prepend", "prepend"),
        ui.input_action_button("extend_numpy", "extend numpy"),
        ui.input_action_button("replace", "replace"),
        ui.input_action_button("burst", "burst"),
        ui.input_action_button("add_row", "add row"),
        ui.output_text("bursts"),
        output_plotly("ints", height="200px", width="400px"),
        output_plotly("floats", height="200px", width="400px"),
        output_plotly("two", height="200px", width="400px"),
        output_plotly("grid", height="200px", width="400px"),
        ui.navset_tab(
            ui.nav_panel("Empty", "nothing here"),
            ui.nav_panel("Held", output_plotly("held", height="200px", width="400px")),
            id="tab",
        ),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def ints():
            return go.Figure(go.Scatter(x=np.arange(3), y=np.arange(3)))

        @render_plotly
        def floats():
            return go.Figure(go.Scatter(x=np.linspace(0, 1, 3), y=np.array([0.5, 1.5, 2.5])))

        @render_plotly
        def two():
            return go.Figure([go.Scatter(y=np.arange(3)), go.Scatter(y=[5, 6])])

        @render_plotly
        def held():
            return go.Figure(go.Scatter(y=np.arange(3)))

        @render_plotly
        def grid():
            # A 2-D array travels as one binary block with its shape.
            return go.Figure(go.Heatmap(z=np.arange(4).reshape(2, 2)))

        @reactive.effect
        @reactive.event(input.add_row)
        async def _add_row():
            await extend_traces("grid", {"z": [[[40, 50.5]]]})

        @reactive.effect
        @reactive.event(input.extend_plain)
        async def _extend_plain():
            await extend_traces("ints", {"x": [[3, 4]], "y": [[300, 0.5]]})

        @reactive.effect
        @reactive.event(input.extend_capped)
        async def _extend_capped():
            await extend_traces("floats", {"x": [[2]], "y": [[3.5]]}, max_points=3)

        @reactive.effect
        @reactive.event(input.prepend)
        async def _prepend():
            await prepend_traces("two", {"y": [[-1], [4]]}, max_points=3)

        @reactive.effect
        @reactive.event(input.extend_numpy)
        async def _extend_numpy():
            await extend_traces(
                "ints",
                {
                    "x": [np.array([5, 6, 7], dtype=np.uint8)],
                    "y": [np.array([2**40, -1, 7], dtype=np.int64)],
                },
            )
            await extend_traces("floats", {"y": [np.array([0.25], dtype=np.float32)]})

        @reactive.effect
        @reactive.event(input.replace)
        async def _replace():
            await restyle("floats", {"y": [np.array([9.5, 10.5])]})
            await add_traces("two", go.Scatter(y=np.array([-3, 3], dtype=np.int16)))
            await update("two", restyle={"marker.size": [np.array([11.0, 12.0])]}, indices=[1])

        sent = reactive.value(0)

        @reactive.effect
        @reactive.event(input.burst)
        async def _burst():
            for i in range(5):
                await extend_traces("held", {"y": [np.array([10.0 * i + 0.5])]}, max_points=6)
            sent.set(sent() + 1)

        @render.text
        def bursts():
            return f"bursts {sent()}"

    return App(app_ui, server)


RESAMPLE_BUDGET = 1000
BIG = 100_000
SPIKE_AT = 77_777


def make_resample_app() -> App:
    """
    Outputs rendered with ``resample=``: long traces that travel as a sample and are
    resampled on every zoom, on a linear, a date and a log axis, with a click event and
    a re-render that keeps the zoom (``uirevision``). ``reports`` counts the view reports
    the server received, so a test can tell a debounced pan from one report per frame.
    """
    app_ui = ui.page_fluid(
        ui.input_action_button("rerender", "re-render"),
        ui.input_switch("large_data", "Million-point traces", value=False),
        ui.output_text("reports"),
        ui.output_text("click_out"),
        output_plotly("big", height="300px", width="600px"),
        output_plotly("dates", height="300px", width="600px"),
        output_plotly("logx", height="300px", width="600px"),
        output_plotly("clicks", height="300px", width="600px"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        report_count = reactive.value(0)

        @reactive.effect
        @reactive.event(input["big__shiny_plotly_view"])
        def _count():
            report_count.set(report_count.get() + 1)

        @render.text
        def reports():
            return f"reports {report_count()}"

        @render_plotly(resample=RESAMPLE_BUDGET)
        def big():
            offset = 1000.0 * input.rerender()
            n = 1_100_003 if input.large_data() else BIG
            x = np.arange(n)
            y = np.sin(x / 500.0) + offset
            y[SPIKE_AT] = offset + 50.0
            fig = go.Figure(
                [
                    go.Scattergl(x=x, y=y, customdata=x, name="long"),
                    go.Scattergl(x=[0, n - 1], y=[offset, offset], name="short"),
                    go.Scattergl(x=x, y=np.cos(x / 500.0) + offset, name="second"),
                ]
            )
            return fig.update_layout(uirevision="keep", showlegend=False)

        @render_plotly(resample=RESAMPLE_BUDGET)
        def dates():
            x = np.datetime64("2026-01-01T00:00") + np.arange(50_000) * np.timedelta64(1, "m")
            return go.Figure(go.Scattergl(x=x, y=np.sin(np.arange(50_000) / 100.0)))

        @render_plotly(resample=RESAMPLE_BUDGET)
        def logx():
            x = np.arange(1, 50_001, dtype=float)
            fig = go.Figure(go.Scattergl(x=x, y=np.sqrt(x)))
            return fig.update_xaxes(type="log")

        @render_plotly(resample=100, events="click")
        def clicks():
            x = np.arange(5000)
            return go.Figure(
                [
                    go.Scatter(
                        x=None if i == 0 else x,
                        y=np.sin(x / (10.0 + i)) + 3 * i,
                        mode="markers",
                        customdata=x,
                    )
                    for i in range(4)
                ]
            ).update_layout(showlegend=False)

        @render.text
        def click_out():
            if not input.clicks_click.is_set():
                return "-"
            return json.dumps(input.clicks_click()["points"][0])

    return App(app_ui, server)


def make_defer_app(*, coalesce_renders: bool = False) -> App:
    """An on-screen chart and three below the fold, sharing an input."""
    app_ui = ui.page_fluid(
        ui.input_dark_mode(id="mode", mode="light"),
        ui.input_numeric("n", "Bars", value=3),
        ui.input_switch("fail", "Fail", value=False),
        ui.input_switch("hide", "Hide", value=False),
        ui.input_action_button("tick", "tick"),
        output_plotly(
            "near", height="150px", defer_offscreen=True, coalesce_renders=coalesce_renders
        ),
        ui.div(style="height: 3000px"),
        output_plotly(
            "far", height="150px", defer_offscreen=True, coalesce_renders=coalesce_renders
        ),
        output_plotly(
            "far_next", height="150px", defer_offscreen=True, coalesce_renders=coalesce_renders
        ),
        output_plotly("far_plain", height="150px"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly
        def near():
            return bars(input.n())

        @render_plotly(theme="auto")
        def far():
            if input.fail():
                raise ValueError("the figure failed on purpose")
            if input.hide():
                return None
            return bars(input.n())

        @render_plotly
        def far_next():
            return bars(input.n())

        @render_plotly(theme="auto")
        def far_plain():
            return bars(input.n())

        @reactive.effect
        @reactive.event(input.tick)
        async def _tick():
            await extend_traces("far", {"y": [[99]]}, indices=0)
            await extend_traces("far_plain", {"y": [[99]]}, indices=0)

    return App(app_ui, server)


DATE_COUNT = 10_000
DATE_SPIKE = 4321


def make_date_steps_app() -> App:
    """Native dates and x0/dx coordinates, with identical unsampled data."""
    indices = np.arange(DATE_COUNT)
    dates = np.datetime64("2026-03-28T00:00:00.123456") + indices * np.timedelta64(1, "m")
    y = np.sin(indices / 100)
    y[DATE_SPIKE] = 50
    y[4000:4010] = np.nan
    app_ui = ui.page_fluid(
        ui.input_action_button("shift", "Shift"),
        ui.output_text("steps_click_out"),
        output_plotly("native", height="300px", width="600px"),
        output_plotly("steps", height="300px", width="600px"),
    )

    def server(input: Inputs, output: Outputs, session: Session):
        def plot(*, explicit: bool) -> go.Figure:
            return go.Figure(
                go.Scattergl(
                    x=dates if explicit else None,
                    x0=None if explicit else str(dates[0]),
                    dx=None if explicit else 60_000,
                    y=y + input.shift(),
                    customdata=indices,
                    mode="lines+markers",
                    hovertemplate="%{x|%Y-%m-%d %H:%M:%S.%L}: %{y}<extra></extra>",
                )
            ).update_layout(uirevision="keep", xaxis={"type": "date"}, showlegend=False)

        @render_plotly(events="click")
        def native():
            return plot(explicit=True)

        @render_plotly(events="click")
        def steps():
            return plot(explicit=False)

        @render.text
        def steps_click_out():
            if not input.steps_click.is_set():
                return "-"
            return json.dumps(input.steps_click()["points"][0])

    return App(app_ui, server)


def make_numeric_date_app() -> App:
    """Numeric date data must stay whole: browser-local offsets cannot be sampled on server."""
    dates = np.datetime64("2026-03-28T00:00:00.123456") + np.arange(DATE_COUNT) * np.timedelta64(
        1, "m"
    )
    x = dates.astype("datetime64[us]").astype(np.int64) / 1000.0
    y = np.sin(np.arange(DATE_COUNT) / 100)
    y[DATE_SPIKE] = 50

    def server(input: Inputs, output: Outputs, session: Session):
        @render_plotly(resample=200, events="click")
        def numeric():
            return go.Figure(
                go.Scattergl(x=x, y=y, customdata=np.arange(DATE_COUNT), mode="lines+markers")
            ).update_xaxes(type="date")

        @render.text
        def numeric_click_out():
            if not input.numeric_click.is_set():
                return "-"
            return json.dumps(input.numeric_click()["points"][0])

    return App(
        ui.page_fluid(
            output_plotly("numeric", width="600px", height="300px"),
            ui.output_text("numeric_click_out"),
        ),
        server,
    )
