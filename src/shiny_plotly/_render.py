from __future__ import annotations

import hashlib
import weakref
from collections.abc import Iterable, Mapping, MutableMapping
from typing import Any

import plotly.io as pio
from htmltools import Tag, css, tags
from plotly.io.json import to_json_plotly
from shiny.module import resolve_id
from shiny.render.renderer import Jsonifiable, Renderer, ValueFn
from shiny.session import Session, get_current_session
from shiny.types import SilentCancelOutputException, SilentOperationInProgressException
from shiny.ui.fill import as_fill_item, as_fillable_container

from ._bundle import check_figure
from ._deps import plotly_js, shiny_plotly_js
from ._encode import prepare_figure
from ._html import DEFAULT_CONFIG, Figure, arrays_are_encoded, as_fig_dict, fill_in_margins
from ._serve import enable_compressed_plotly_js
from ._validate import as_positive_int
from ._views import output_view

__all__ = ("DEFAULT_MAX_EVENT_POINTS", "EVENTS", "output_plotly", "render_plotly")

# Plotly events that can be forwarded to Shiny inputs, in the order they are sent.
EVENTS = (
    "click",
    "doubleclick",
    "hover",
    "selected",
    "relayout",
    "legendclick",
    "legenddoubleclick",
)

# Points per event above which the browser sends the count and the selection's geometry
# instead of the points. Each point is about 100 bytes of JSON; at this cap an event is
# about 1 MB and reaches the server in well under a second, while a selection of every
# point of a 200k-point trace would be 20 MB, above the 16 MB websocket message limit
# of uvicorn's default settings, which closes the connection and the session with it.
DEFAULT_MAX_EVENT_POINTS = 10_000


def normalize_events(events: str | Iterable[str] | None) -> tuple[str, ...]:
    """The requested event names, validated, without duplicates, in :data:`EVENTS` order."""
    if events is None:
        return ()
    names = (events,) if isinstance(events, str) else tuple(events)
    unknown = [name for name in names if name not in EVENTS]
    if unknown:
        raise ValueError(
            f"unknown plotly event(s) {', '.join(map(repr, unknown))}; "
            f"events must be among {', '.join(EVENTS)}"
        )
    return tuple(name for name in EVENTS if name in names)


# One theme template: a registered name ("plotly_dark"), a plotly Template object, or a
# template dict ({"layout": {...}, "data": {...}}).
TemplateSpec = str | Mapping[str, Any] | Any


ThemePair = tuple[TemplateSpec, TemplateSpec]


def normalize_theme(theme: str | ThemePair | None) -> ThemePair | None:
    """``None``, or a validated (light, dark) pair of template specs."""
    if theme is None:
        return None
    if isinstance(theme, str):
        if theme == "auto":
            return ("plotly", "plotly_dark")
        raise ValueError(
            f'theme must be "auto" or a (light, dark) pair of templates, got {theme!r}; '
            "for one template in both modes, set layout.template on the figure instead"
        )
    pair = tuple(theme)
    if len(pair) != 2:
        raise ValueError(f"theme must be a (light, dark) pair of templates, got {len(pair)}")
    for spec in pair:
        if isinstance(spec, str):
            if spec not in pio.templates:
                raise ValueError(
                    f"unknown template name {spec!r}; the registered names are "
                    + ", ".join(sorted(pio.templates))
                )
        elif not isinstance(spec, Mapping) and not callable(getattr(spec, "to_plotly_json", None)):
            raise ValueError(
                "a theme template must be a registered name, a plotly Template object "
                f"or a template dict, got {type(spec).__name__}"
            )
    return pair


def _template_json(spec: TemplateSpec) -> dict[str, Any]:
    """The template as a plain dict, backgrounds made transparent in a copy."""
    template: Any = pio.templates[spec] if isinstance(spec, str) else spec
    to_json = getattr(template, "to_plotly_json", None)
    raw: Any = to_json() if callable(to_json) else template
    out: dict[str, Any] = dict(raw)
    layout = dict(out.get("layout") or {})
    # The page's own background shows through, so the graph matches the surface it sits
    # on in both modes. A paper_bgcolor or plot_bgcolor set on the figure's layout still
    # wins, as figure values always do over template values.
    layout["paper_bgcolor"] = "rgba(0,0,0,0)"
    layout["plot_bgcolor"] = "rgba(0,0,0,0)"
    out["layout"] = layout
    return out


# Name of the custom message carrying templates the session has not seen yet.
TEMPLATE_MESSAGE = "shiny-plotly-template"

# Keys of the templates each session has already been sent, by root session. A template is
# about 6.5 kB and every chart on a page usually shares the same one, so it travels once
# per session and the values afterwards carry only its key. The session holds the set, and
# a browser that reconnects gets a new session, so the server can never believe the browser
# has a template it does not; a weak key lets both go when the session ends.
_sent_templates: MutableMapping[Session, set[str]] = weakref.WeakKeyDictionary()


def template_body(spec: TemplateSpec) -> str:
    """One template as the JSON it travels as, through plotly's own encoder."""
    return str(to_json_plotly(_template_json(spec)))


def template_key(template_json: str) -> str:
    """Content address of one serialized template; equal templates share one key."""
    return hashlib.sha256(template_json.encode(), usedforsecurity=False).hexdigest()[:16]


def normalize_max_event_points(value: int | None) -> int | None:
    return None if value is None else as_positive_int(value, "max_event_points")


# The fewest points a trace can be resampled to: its two ends and a few extremes between.
MIN_RESAMPLE = 10


def normalize_resample(value: int | None) -> int | None:
    """``None``, or a validated point budget, with numpy known to be importable."""
    if value is None:
        return None
    budget = as_positive_int(value, "resample")
    if budget < MIN_RESAMPLE:
        raise ValueError(f"resample must be at least {MIN_RESAMPLE}, got {value!r}")
    try:
        import numpy  # noqa: F401
    except ImportError:
        raise ImportError(
            "render_plotly(resample=...) needs numpy. Run pip install 'numpy>=1.26'"
        ) from None
    return budget


def output_plotly(
    id: str,
    *,
    width: str | None = None,
    height: str | None = None,
    defer_offscreen: bool = False,
    coalesce_renders: bool = False,
) -> Tag:
    """
    Placeholder for a :func:`render_plotly` output. A drop-in for ``output_widget(id)``.

    The browser helper binds it and draws each figure into one graph div that it keeps
    across re-renders (``Plotly.react``), so zoom and pan survive a re-render when the
    figure sets ``layout.uirevision``, and event handlers attached by ``post_script`` stay
    attached. The tag carries the plotly.js bundle and the helper, so nothing else needs to
    be added to the page.

    It is fill-aware: inside ``ui.card(full_screen=True)`` or a fillable page the plot
    grows and shrinks with its container. Passing ``height`` fixes the output's height
    instead (the plot fills that height), the same rule ``output_widget`` follows.

    With ``coalesce_renders=True``, redraws run through a browser queue that keeps only
    the latest waiting figure. A draw already started finishes with its trace updates;
    a newer waiting figure replaces the previous one and its updates. The queue yields
    between draws so incoming figures can supersede obsolete work. First draws, empty
    values and server errors remain immediate. Await ``window.shinyPlotly.flush()``
    before reading graph data; asynchronous draw failures are logged and reject that
    promise. This can be combined with ``defer_offscreen=True``.

    With ``defer_offscreen=True``, an already drawn graph more than 200px outside the
    viewport keeps its previous figure until the browser is idle or the output comes
    near the viewport, receives pointer entry or receives focus. Only the latest waiting
    figure is drawn, with its subsequent updates in order. First draws, empty values and
    errors are never deferred. A waiting output carries ``shiny-plotly-stale``, dimmed
    after half a second. Code that reads graph data awaits ``window.shinyPlotly.flush()``;
    it also awaits draws already started and rejects if drawing fails. Before printing
    programmatically, await that promise before calling ``window.print()``. Native print
    requests start a best-effort refresh without waiting for asynchronous drawing.
    """
    tag = tags.div(
        plotly_js(),
        shiny_plotly_js(),
        id=resolve_id(id),  # namespaced inside a module, like every Shiny output
        class_="shiny-plotly-output",
        style=css(width=width, height=height),
        data_shiny_plotly_defer="" if defer_offscreen else None,
        data_shiny_plotly_coalesce="" if coalesce_renders else None,
    )
    # The graph inside fills the output, so the output is a fillable container on every
    # page; these helpers bring the fill CSS, which a plain page does not carry by itself.
    tag = as_fillable_container(tag)
    return as_fill_item(tag) if height is None else tag


class render_plotly(Renderer[Figure]):
    """
    Render a plotly figure into an :func:`output_plotly` output.

    A drop-in for ``@render_widget`` when the function returns a ``go.Figure`` (or its
    dict). Use bare (``@render_plotly``) or with options::

        @render_plotly(height="300px", figurewidget_margins=True)
        def sales():
            return px.bar(df, x="month", y="total")

    The figure travels as plotly JSON and the browser helper draws it with
    ``Plotly.newPlot`` the first time and ``Plotly.react`` after that, into the same graph
    div. Returning ``None`` empties the output. Works in Core and Express; the decorated
    function may be sync or async.

    Plotly events reach the server as inputs named after the output::

        @render_plotly(events=("click", "selected"))
        def sales(): ...

        @render.text
        def picked():
            event = input.sales_click()  # {"points": [{"curveNumber": 0, "x": ..., ...}]}
            ...

    Parameters
    ----------
    height, width
        CSS size of the plot. ``height=None`` (default) fills the output; a value such as
        ``"300px"`` fixes it. See :func:`~shiny_plotly.fig_to_ui`.
    figurewidget_margins
        Fill in unset margin sides with the values shinywidgets applies to a FigureWidget
        (l16/t32/r16/b16), so a migrated app keeps its exact look.
    config
        Extra plotly config, merged over ``{"responsive": True}``.
    post_script
        JavaScript run once the graph div exists and the first figure is drawn, with
        ``{plot_id}`` replaced by the graph div's id. For anything the ``events`` option
        does not cover; handlers attached here stay attached across re-renders.
    events
        Plotly events to forward to Shiny inputs: any of ``"click"``, ``"doubleclick"``,
        ``"hover"``, ``"selected"``, ``"relayout"``, ``"legendclick"`` and
        ``"legenddoubleclick"`` (one name or an iterable of names). Each arrives as
        ``input.<id>_<event>``, namespaced like the output inside a module.
        ``click``, ``hover`` and ``selected`` carry ``{"points": [...]}`` where each point
        holds plotly's scalar fields (``curveNumber``, ``pointNumber``, ``pointIndex``,
        ``x``, ``y``, ``z``, ``text``, ``label``, ``value``, ...) plus ``customdata``,
        ``bbox`` and ``pointNumbers`` when present; a box or lasso selection adds ``range``
        or ``lassoPoints``. ``relayout`` carries plotly's relayout data as is (zoom and pan
        ranges, ``autorange``, ``dragmode``; a resize reports ``{"autosize": true}``).
        ``doubleclick`` (the double-click on the plot area that resets the axes) carries a
        running count of double-clicks, since plotly hands it no data; the change is what
        invalidates the input. ``legendclick`` and ``legenddoubleclick`` carry
        ``{"curve_number", "expanded_index", "name", "visible"}`` for the trace whose
        legend item was clicked, with ``visible`` as it stood before the click's toggle
        (``True`` or ``"legendonly"``), plus ``label`` for trace types whose legend items
        are labels (pie, funnelarea); the default toggle still happens.
        A click fires on every click, repeated or not, and so do the legend events; hover
        is debounced and becomes ``None`` once the pointer leaves the graph; a
        double-click deselect sets ``selected`` to ``None``.
    max_event_points
        The most points one event carries, 10 000 by default. An event with more points
        (a box or lasso over a dense trace) arrives with ``"points": None`` and
        ``"point_count"`` set, plus its ``range`` or ``lassoPoints`` as usual, so the
        selection is known and membership can be recomputed on the server, where the
        data is. At 10 000 points an event is about 1 MB; ``None`` lifts the cap, and a
        selection of 150 000 points or more then exceeds the 16 MB websocket message
        limit uvicorn applies by default, which closes the session.
    resample
        Draw long line traces as a sample, refreshed from the full data on zoom and pan.
        The most finite points a trace shows at once, 10 or more; gap markers can add
        points. ``None`` (the default) sends every point. A ``scatter`` or ``scattergl``
        trace with more points than this is drawn as the minimum and maximum of
        equal-width buckets plus both ends, with a
        gap wherever the data has one, so spikes and breaks survive; the full data stays
        in the session on the server, and each zoom or pan (settled for 100 ms) redraws
        the visible range from it. Point events report original point numbers. A trace
        that cannot be sampled faithfully (unsorted or non-numeric x, stacked, filled to
        another trace, per-point error bars, xperiod, an axis with a rangeslider or of
        category type) is sent whole with a warning saying why. On a resampled output,
        in-place updates that would put the data and the sample out of step (extending
        or adding traces, restyling data or per-point attributes of a resampled trace,
        changing an axis type) raise ``ValueError``; re-render instead. Requires NumPy
        1.26 or later. If missing, run ``pip install 'numpy>=1.26'``.
    theme
        Make the figure follow the page's color mode, in the browser, with no server
        round-trip. ``"auto"`` uses plotly's own pair: the ``"plotly"`` template in light
        mode and ``"plotly_dark"`` in dark. A ``(light, dark)`` pair picks the templates,
        each a registered name (``"seaborn"``), a plotly ``Template`` object or a template
        dict. Both templates get transparent ``paper_bgcolor`` and ``plot_bgcolor`` so the
        page shows through (a figure-level background still wins), and a template the
        figure baked in via ``layout.template`` is dropped. Each template travels once per
        session, so a page of charts sharing a theme sends one copy of it and every render
        after that carries only its key. The browser applies the mode's template before the
        first draw and switches it with ``Plotly.relayout`` when the mode flips: the mode is
        the ``data-bs-theme`` of the output's nearest ancestor that sets one (what
        ``ui.input_dark_mode()`` sets on ``<html>``, or a container that themes part of a
        page), the OS ``prefers-color-scheme`` otherwise. Template names resolve when the
        decorator runs; an unknown name raises right there. Default ``None``: the figure's
        own template, fixed.
    """

    def __init__(
        self,
        _fn: ValueFn[Figure | None] | None = None,
        *,
        height: str | None = None,
        width: str = "100%",
        figurewidget_margins: bool = False,
        config: Mapping[str, Any] | None = None,
        post_script: str | None = None,
        events: str | Iterable[str] | None = None,
        max_event_points: int | None = DEFAULT_MAX_EVENT_POINTS,
        theme: str | ThemePair | None = None,
        resample: int | None = None,
    ) -> None:
        self.height = height
        self.width = width
        self.figurewidget_margins = figurewidget_margins
        self.config = config
        self.post_script = post_script
        self.events = normalize_events(events)
        self.max_event_points = normalize_max_event_points(max_event_points)
        self.theme = normalize_theme(theme)
        self.resample = normalize_resample(resample)
        # Resolved and serialized once, here, so an unknown name fails at decoration time
        # and a render costs nothing extra.
        self._theme_templates: dict[str, str] = {}
        self._theme_keys: dict[str, Any] | None = None
        self._themes_json: str | None = None
        if self.theme is not None:
            light, dark = (template_body(spec) for spec in self.theme)
            self._theme_keys = {"light": template_key(light), "dark": template_key(dark)}
            self._theme_templates = {
                self._theme_keys["light"]: light,
                self._theme_keys["dark"]: dark,
            }
            # The inline form, for a render with no session to cache against. Built from
            # the same two strings, so both paths carry byte-identical templates.
            self._themes_json = f'{{"light":{light},"dark":{dark}}}'
        # Registers _fn (sets output_id from its name) when used as a bare decorator.
        super().__init__(_fn)  # type: ignore[arg-type]

    def __call__(self, _fn: ValueFn[Figure | None]) -> render_plotly:  # type: ignore[override]
        super().__call__(_fn)
        # Registration happens inside the session, the first point at which the app is
        # reachable; from here on plotly.min.js is served compressed and immutable.
        if self._session is not None:
            enable_compressed_plotly_js(getattr(self._session, "app", None))
        return self

    def auto_output_ui(self) -> Tag:
        return output_plotly(self.output_id)

    async def _cache_templates(self) -> dict[str, Any] | None:
        """
        The keys of this renderer's templates, once the session is known to hold them.

        ``None`` when there is no session to cache against (a render outside a session, or
        Express's stub session, which drops custom messages), and the templates then travel
        inline with the value instead.
        """
        session = get_current_session()
        if session is None or session.is_stub_session():
            return None
        sent = _sent_templates.setdefault(session.root_scope(), set())
        new = {key: body for key, body in self._theme_templates.items() if key not in sent}
        if new:
            # Sent from inside the render, so it is its own websocket message ahead of the
            # one carrying the values: the browser has the template before it is asked to
            # draw with it. Batching it into the value message would invert that, since
            # Shiny dispatches its custom handlers after its output values.
            await session.send_custom_message(TEMPLATE_MESSAGE, {"templates": new})
            # Recorded only once the send has gone through. A repeat send costs a message
            # the browser overwrites with the same bytes, while a key recorded for a
            # template that never arrived would leave the figure unthemed for the session.
            sent.update(new)
        return self._theme_keys

    def _output_name(self) -> tuple[Session, str] | None:
        """The session and namespaced id of this output, when it renders in a real one."""
        session = get_current_session()
        if session is None or session.is_stub_session():
            return None
        return session, session.ns(self.output_id)

    async def render(self) -> Jsonifiable:
        # Keep the displayed figure's guards while an async value function runs. Only
        # a replacement, an empty value or a visible error invalidates its full data.
        output = self._output_name() if self.resample is not None else None
        if output is None:
            return await super().render()
        state = output_view(*output)
        try:
            value = await super().render()
        except (SilentCancelOutputException, SilentOperationInProgressException):
            # These leave the browser's previous figure intact. Its view requests and
            # update guards must continue to refer to the same server-side data.
            raise
        except BaseException:
            state.revision += 1
            state.sampled = None
            raise
        if value is None:
            state.revision += 1
            state.sampled = None
        return value

    def _resample(self, fig_dict: dict[str, Any]) -> tuple[dict[str, Any], Any]:
        """The figure with long traces sampled, and what the browser needs to know of it."""
        from ._resample import full_index_maps, resample_figure, watch_view

        assert self.resample is not None
        output = self._output_name()
        if output is not None:
            state = output_view(*output)
            state.revision += 1
            state.sampled = None
        fig_dict, record = resample_figure(fig_dict, self.resample)
        if not record.series:
            return fig_dict, None
        revision = None
        if output is not None:
            state = output_view(*output)
            state.sampled = record
            revision = state.revision
            watch_view(*output)
        # Without a session there is no one to ask for a closer view: the overview stands.
        return fig_dict, {
            "revision": revision,
            "axes": {str(index): axis for index, axis in record.axes.items()},
            "index_maps": full_index_maps(record),
        }

    async def transform(self, value: Figure) -> Jsonifiable:
        # The figure is read in place rather than copied, so it has to be serialised before
        # the first await: from there on, app code may run and change it.
        fig_dict = as_fig_dict(value)
        check_figure(fig_dict)
        if self.figurewidget_margins:
            fill_in_margins(fig_dict)
        resampled = None
        if self.resample is not None:
            fig_dict, resampled = self._resample(fig_dict)
        if self._theme_templates:
            # The browser picks the mode's template; the one the figure baked in at
            # construction would only add dead weight and a flash of the wrong theme.
            # Resampling still reads it: axis types can come from a template.
            fig_dict["layout"].pop("template", None)
        fig_dict = prepare_figure(
            fig_dict,
            encode=arrays_are_encoded(value),
            sampled_traces=() if resampled is None else resampled["index_maps"],
        )
        # Serialised by plotly, not Shiny: numpy and pandas values, datetimes and NaN only
        # work through plotly's encoder.
        figure = to_json_plotly(fig_dict)
        themes_json, theme_keys = self._themes_json, None
        if self._theme_templates:
            theme_keys = await self._cache_templates()
            if theme_keys is not None:
                themes_json = None
        return {
            "figure": figure,
            "config": {**DEFAULT_CONFIG, **(self.config or {})},
            "height": self.height,
            "width": self.width,
            "post_script": self.post_script,
            "events": list(self.events),
            "max_event_points": self.max_event_points,
            "themes": themes_json,
            "theme_keys": theme_keys,
            "resample": resampled,
        }
