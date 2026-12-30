# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [0.6.4](https://github.com/rvben/shiny-plotly/compare/v0.6.3...v0.6.4) - 2026-12-30

### Performance

- send point numbers once when resampling traces with default x coordinates ([94dde14](https://github.com/rvben/shiny-plotly/commit/94dde14d36b62c2a1fcf2d33a4af84097f67d71b))

## [0.6.3](https://github.com/rvben/shiny-plotly/compare/v0.6.2...v0.6.3) - 2026-12-29

### Fixed

- preserve resampled NumPy arrays with non-native byte order ([cc332f7](https://github.com/rvben/shiny-plotly/commit/cc332f7a071f5dedb6de3343cd92cfd10631e2d5))

### Performance

- batch shared-grid zooms and speed up numeric Plotly updates ([1922e8e](https://github.com/rvben/shiny-plotly/commit/1922e8efb92b9084d4a54f35978a678d66771e86))

## [0.6.2](https://github.com/rvben/shiny-plotly/compare/v0.6.1...v0.6.2) - 2026-12-29

### Fixed

- preserve missing dates and speed up mixed-column Plotly updates ([9fb672b](https://github.com/rvben/shiny-plotly/commit/9fb672b0ddce325dd104d475f0f14dd94445c27f))

### Performance

- serialize plain Plotly update lists in one pass with orjson ([c3d84d1](https://github.com/rvben/shiny-plotly/commit/c3d84d136c8135dd9a1ba87e2f9ec195ce6d1a37))

## [0.6.1](https://github.com/rvben/shiny-plotly/compare/v0.6.0...v0.6.1) - 2026-12-28

### Changed

- Resampling long lines with missing readings masks the data in batches, reducing temporary memory use while preserving extrema and gaps.
- `render_plotly` reads a figure in place and serializes it before anything else can run, instead of copying it first. The server-side work of a render is 2.8 times faster on average over the ten figures of `make bench-render`, from 1.2 times for a line of 100,000 points to 5.2 times for 50 short ones: a small chart takes about 0.1 ms instead of 0.4 ms. The time plotly.js needs to draw is unchanged.
- Text columns and pandas timestamps, which most plotly express figures hold, no longer send the whole figure through plotly's slower encoder. A date column beside them is written as `2026-01-01T00:00:00`, as it already was in figures without text, and no longer as `2026-01-01T00:00:00.000000` or, for whole days, `2026-01-01`. It is the same moment on a date axis; the text differs where a date is shown as it was sent, such as in `customdata`.
- Resampling copies the arrays it retains and no others, so a render no longer copies the rest of the figure.

### Fixed

- A missing date in a numpy or pandas date column is sent as missing. In a figure without text columns it could arrive as a date in 1677 (nanoseconds, the default of pandas 2) or 1970 (whole days), which stretched the axis.
- **ci**: test the Pages demo before merging dependencies ([711262c](https://github.com/rvben/shiny-plotly/commit/711262c062862f3178cecea38b5b0dcb0763f43d))
- **ci**: run both Pages probes through one entry point ([0d3af38](https://github.com/rvben/shiny-plotly/commit/0d3af38b972a7971e932970025b785c727cd9629))

## [0.6.0](https://github.com/rvben/shiny-plotly/compare/v0.5.0...v0.6.0) - 2026-10-08

### Added

- `output_plotly(..., coalesce_renders=True)` keeps only the latest waiting browser redraw, including visible charts, and yields between draws to receive newer snapshots. Active draws and their trace updates finish in order; `flush()` waits for queued work and reports failures. The option combines with offscreen deferral and is disabled by default.
- Compressed plotly.js encodings persist in a bounded, transactional cache shared across local workers and restarts. Warm starts serve cached encodings immediately, with content- and codec-keyed ETags. `SHINY_PLOTLY_CACHE_DIR` sets the location and `SHINY_PLOTLY_NO_CACHE=1` disables persistence; unavailable storage falls back to background compression.
- `use_plotly_bundle(path)` and `SHINY_PLOTLY_BUNDLE` select a partial or custom plotly.js dist bundle matching the installed plotly's target version. The process-wide choice is fixed by the first plotly dependency, and the validated bytes are served from a private snapshot under a variant- and content-keyed URL with the existing compression and immutable caching.
- Figures, animation frames, `fig_to_ui` fragments, added traces and trace-type updates are checked against the selected bundle's trace types. Missing types raise `ValueError` on the server, including types in NumPy updates and explicit resets to scatter.
- Browser benchmarks measure cold and warm startup through the first chart, burst redraws, and normal reactive dashboards with native slider debounce and animation. Drawing profiles include separate CPU/timeline captures, native regular-date controls, sampling and trace-count comparisons. The regular-date recipe uses Plotly’s native `x0`/`dx`; browser tests cover date hover, gaps, zoom, point-event mapping and zoom preservation in multiple browser timezones.

### Changed

- Native datetime resampling avoids redundant full-size copies without modifying or aliasing the caller's date array.

### Fixed

- The shared `ResizeObserver` now replaces Plotly's per-chart window resize handlers, avoiding duplicate resize requests and preventing window resizes from redrawing waiting offscreen figures. The native handlers remain the fallback without an observer.
- Resampling sends numeric x values on a date axis (explicit or inferred from another native-date trace) whole with a warning. Plotly interprets those numbers in the browser's local timezone, so server-side sampling could return the wrong time window, especially across daylight-saving transitions.

## [0.5.0](https://github.com/rvben/shiny-plotly/compare/v0.4.3...v0.5.0) - 2026-10-07

### Added

- `output_plotly(defer_offscreen=True)` postpones redraws of already drawn graphs more than 200px outside the viewport. Waiting figures draw one at a time when the browser is idle, or sooner on scrolling near, pointer entry, or focus. Only the latest waiting figure and its subsequent updates are retained. Waiting outputs carry an overridable, delayed `shiny-plotly-stale` indicator. First draws, empty values, and errors are not deferred. Off by default.
- `window.shinyPlotly.flush()` draws waiting figures and awaits active browser redraws, queued updates, and resizing. It rejects on failure; a new figure clears the failure, and subsequent updates are dropped with a warning until then. It does not wait for server resampling answers requested by a preserved zoom. Native printing starts a best-effort refresh.
- `render_plotly(resample=N)` draws long `scatter` and `scattergl` traces as a sample of at most N finite points plus gap markers and keeps the full data in the session on the server. Each zoom or pan redraws the visible range from the full data, so the detail is there at every zoom while the page receives a few thousand points instead of millions. The sample is the minimum and maximum of equal-width buckets, both ends and every gap, so spikes survive and gaps are never bridged. Point events report positions in the full data, and per-point attributes such as `customdata` and `marker.color` are sliced with the points. A trace that cannot be sampled faithfully is sent whole, with a warning saying why, and in-place updates that would put the data and the drawn sample out of step raise `ValueError`. Needs numpy: `pip install shiny-plotly[resample]`.
- A many-trace example using explicit targeted updates, plus checksum-pinned real-world server benchmarks and a browser comparison of targeted updates against full re-renders. Downloaded fixtures and generated results stay outside the repository.

### Changed

- Resampling works on native figure arrays before encoding the sample, avoiding the full-array Base64 encode/decode cycle with Plotly 6.
- The sampler reduces finite data through array views and reuses one work buffer for data with gaps, reducing allocations while keeping the same points and gap boundaries.
- Resampling reuses the renderer's owned float64 snapshots and checks sorted coordinates without allocating their differences. Caller-owned arrays and log-axis masking retain independent copies.
- Repeated broad zooms and pans of very long traces build a small, exact extrema index lazily. Initial draws, narrow views, and densely gapped data retain the direct sampler; indexed views preserve the same spikes, ties, gaps, and point indices.
- Fully missing long traces keep their endpoints without allocating extrema buffers or enumerating every gap.
- Resampling converts object timestamps in bulk when pandas 2 or newer is already loaded, retaining Plotly's wall-clock date semantics, including mixed offsets and nonexistent DST times. Unsupported dates keep the element-wise fallback.
- Owned figure snapshots avoid reconstructing immutable date elements, while keeping array/list buffers, mutable custom data, date subclasses and custom timezone state independently copied. pandas remains optional.

### Fixed

- Cancelled resampled renders preserve the displayed figure's view answers and update guards, including while an extended task is in progress.
- A failed deferred draw cannot reject its replacement or prevent later outputs in the same message from rendering. Failed first draws recover with their events, view tracking, and post-script initialized.
- Figures with animation frames or local `restyle`, `update`, or `animate` controls send long traces whole with a warning, preventing those controls from replacing a sample while retaining incorrect point-event maps. Local axis-type and rangeslider controls also fall back to full traces.

## [0.4.3](https://github.com/rvben/shiny-plotly/compare/v0.4.2...v0.4.3) - 2026-09-25

### Fixed

- `extend_traces` and `prepend_traces` work on traces built from numpy arrays or pandas columns with plotly 6. plotly 6 sends those arrays in binary form, which `Plotly.extendTraces` refuses ("cannot extend missing or non-array attribute"), so the update failed in the browser and the chart stopped updating. The new points now land as their own values, even ones the original array's type could not hold, such as 300 or 0.5 added to `np.arange(3)`. This covers held updates and 2-D arrays such as a heatmap's `z`.
- `extend_traces` and `prepend_traces` are typed to take numpy arrays as the per-trace values (`{"y": [np.array([...])]}`), which they always accepted at runtime.

## [0.4.2](https://github.com/rvben/shiny-plotly/compare/v0.4.1...v0.4.2) - 2026-09-25

### Fixed

- A numpy bool is refused as `indices`, `max_points` or `max_event_points`, like a Python `bool`. With numpy older than 2.3, `np.True_` was taken as the integer 1 (with only a DeprecationWarning), so `max_points=np.True_` capped a trace at one point instead of raising.

## [0.4.1](https://github.com/rvben/shiny-plotly/compare/v0.4.0...v0.4.1) - 2026-09-25

### Fixed

- A click, hover or selection on a heatmap (or any trace that addresses a point by row and column) now carries the point's `pointNumber` as `[row, column]` and its `customdata`. Both were dropped: the pair is not a scalar, so it was left out, and looking customdata up by it came back empty. Customdata is now the value plotly itself puts on the point, for every trace type.
- A `post_script` that throws no longer stops the chart it belongs to. The error is logged to the browser console with the output's id; until now it also left the output never marked as drawn, so updates sent to it were held forever, a themed chart stopped following the color mode, and Shiny reported a client error.
- Updates held for an output that has no figure drawn, such as one in a closed tab, no longer pile up one per call. Consecutive `extend_traces` calls to the same traces with the same attributes and `max_points` are merged as they arrive, cut to `max_points`, and so are consecutive `prepend_traces` calls. A chart streaming at 50 Hz in a tab closed for ten seconds held 500 updates and drew each one when the tab opened; it now holds one and draws once, to the same result.
- The in-place updates take a numpy integer for `indices`, where it failed with `TypeError: 'numpy.int64' object is not iterable`, and `extend_traces` and `prepend_traces` take one for `max_points`, as `render_plotly` does for `max_event_points`, where both were refused as not a positive integer. Indices that are not integers (a float, a string, a `bool`) are refused with a `ValueError` naming the argument instead of being sent to the browser.
- A client that refuses an encoding by name in `Accept-Encoding` is no longer sent it because the header also has a `*`: `gzip;q=0, *` asked for anything but gzip and got gzip. A refusal is also read wherever `q` stands among the entry's parameters.
- `If-None-Match` for plotly.min.js now matches a weak validator (`W/"..."`, as a proxy may send it) and `*`, returning 304 instead of the whole bundle again.
- plotly.min.js served raw while its compression is still running, which happens only on the first requests of a process, is marked `Cache-Control: no-cache` instead of immutable for a year. A browser that asked for brotli or gzip revalidates it on the next visit and gets the compressed file, instead of keeping the 4.8 MB raw file in its cache.

## [0.4.0](https://github.com/rvben/shiny-plotly/compare/v0.3.3...v0.4.0) - 2026-08-21

### Changed

- `brotli` is a dependency, so a plain `uv add shiny-plotly` serves plotly.min.js in the smaller encoding (1.2 MB on the wire against 1.5 MB gzipped) instead of only where someone thought to ask for it. It carries the marker `sys_platform != 'emscripten'`: under pyodide the compressing route is never installed, so a shinylive export would have downloaded a 307 kB wasm wheel to compress nothing. An install that still ends up without brotli (a lock file older than this release, a platform with no wheel) falls back to gzip and logs the same one-off warning as before, now naming the fix.
- README: the note on hidden outputs now names every container Shiny defers a chart in (an inactive `ui.navset_tab`, `ui.navset_card_tab`, `ui.navset_pill` or `ui.navset_hidden` panel, a closed `ui.accordion` section, and a false `ui.panel_conditional` from Shiny 1.6.1 on, which is where that last one changed), and says what it does not cover: a chart scrolled below the fold is drawn with the rest at load. A browser test holds every case, so a Shiny release that changes the behavior breaks the suite rather than the advice.

### Fixed

- A client that refuses an encoding with `Accept-Encoding: br;q=0.0` is no longer served it. RFC 9110 lets a qvalue of zero be written `q=0`, `q=0.0` or `q=0.000`, and only the first spelling was read as a refusal, so plotly.min.js could arrive in an encoding the client had said it would not take.

### Removed

- The `brotli` extra, now that brotli is a plain dependency. An install that still names it (`shiny-plotly[brotli]`) gets the same package, plus a warning from pip or uv that the extra does not exist; drop the `[brotli]`.

## [0.3.3](https://github.com/rvben/shiny-plotly/compare/v0.3.2...v0.3.3) - 2026-08-21

### Added

- A themed chart takes its color mode from the nearest ancestor that carries `data-bs-theme`, itself included, instead of from `<html>` alone. Bootstrap honors the attribute on any element, so `ui.div(..., data_bs_theme="dark")` around part of a page now themes the charts inside it while the rest of the page follows the page mode. The observer watches the whole subtree, so the attribute can be set on a container after the charts are drawn; that is all a control of your own needs to drive the mode, and the README carries the recipe.
- A warning, said once per process, when `plotly.min.js` is served gzipped because `brotli` is not installed: it names the size being served and the roughly 17% brotli would save. Without it a deployment has no way to notice, since the bundle is compressed, cached and immutable either way, just bigger. Silence it with `logging.getLogger("shiny_plotly").setLevel(logging.ERROR)`.
- README: what each chart on a page costs to draw, and that Shiny suspends outputs hidden in an inactive `ui.nav_panel`, so charts in tabs are drawn when their tab is first opened rather than on load.

### Changed

- Every app serves plotly.min.js compressed and immutable from its first request, with no call of its own: importing `shiny_plotly` wraps `shiny.App.__init__`, so the route is added as each app is built, Core and Express alike. Until now it arrived with the first session, which is after the page load that opened that session had already pulled 4.9 MB from Shiny's static mount with no `Cache-Control` at all; the background compression now starts while the app is being built instead of when the first visitor is already waiting. `enable_compressed_plotly_js(app)` stays for an app constructed before the import, `SHINY_PLOTLY_NO_COMPRESS=1` still leaves Shiny's static serving untouched, and a failure to install the route is logged rather than raised: it can never keep an app from being built.
- The templates behind `@render_plotly(theme=...)` travel once per session instead of once per figure. A template is about 6.5 kB, and every chart on a page usually shares one pair, so the first themed value carries the pair and every value afterwards names it by content hash: a page of ten charts sends about 13 kB of templates instead of 135 kB. Two outputs on different themes each send their own pair, a module shares the cache with the page around it, and a reconnecting browser gets a new session and so a fresh copy. A render with no session to cache against (a value produced outside a session, or Express's stub session before it connects) still carries its templates inline.

## [0.3.2](https://github.com/rvben/shiny-plotly/compare/v0.3.1...v0.3.2) - 2026-08-20

### Added

- Three more forwardable events: `doubleclick` arrives as a running count of plot-area double-clicks (plotly hands the event no data; the count's change invalidates the input); `legendclick` and `legenddoubleclick` arrive as the clicked trace's `curve_number`, `expanded_index`, `name` and pre-toggle `visible`, plus `label` for trace types whose legend items are labels. The default toggle and isolate behaviors still happen.
- `examples/streaming_app.py`: a live rolling window fed by `extend_traces`, with a pause switch and a window slider; a browser test drives the example file itself and proves the stream flows and pauses.
- A live demo at https://rvben.github.io/shiny-plotly/: `examples/shinylive/app.py` grew into a two-tab showcase (a streaming figure, click and box-select events, a dark mode toggle), deployed to GitHub Pages by a workflow that builds the site from the checkout's own wheel (`make site`) and gates the deploy on a headless Chromium watching both tabs render (`make site-check`). The committed example still installs from PyPI, so `uvx shinylive export examples/shinylive site` keeps working as documented.

## [0.3.1](https://github.com/rvben/shiny-plotly/compare/v0.3.0...v0.3.1) - 2026-08-20

### Added

- `@render_plotly(theme="auto")`: the figure follows the page's color mode in the browser, with no server round-trip. `"auto"` pairs plotly's `"plotly"` and `"plotly_dark"` templates; a `(light, dark)` tuple picks others, each a registered name, a `Template` object or a template dict. Both templates travel with the figure with transparent backgrounds so the page shows through; the browser applies the mode's template before the first draw and switches it with `Plotly.relayout` when `data-bs-theme` (what `ui.input_dark_mode()` sets) or the OS `prefers-color-scheme` flips. Unknown template names raise at decoration time.
- The in-place update family is complete: `add_traces`, `delete_traces`, `prepend_traces` and `update` (a restyle and a relayout in one redraw) join `extend_traces`, `restyle` and `relayout`. Same contract as the first three: values through plotly's encoder, ids namespaced inside a module, updates held and applied in order while the output has no figure drawn.
- Examples for dark mode (`examples/dark_app.py`), dense-trace selections (`examples/events_app.py`) and a ready-to-export shinylive app (`examples/shinylive/`); a test keeps every example building.

### Fixed

- Shinylive: under pyodide the compressed plotly.js route is skipped instead of crashing the session. Pyodide cannot start threads, so the compression thread raised `RuntimeError: can't start new thread` from the first `@render_plotly` of every session and no figure ever rendered; there is also nothing to serve there, as the browser loads assets from the shinylive bundle. Verified against a real `shinylive export`: 0.3.0 crashes, this version renders.

## [0.3.0](https://github.com/rvben/shiny-plotly/compare/v0.2.0...v0.3.0) - 2026-08-20

### Added

- `@render_plotly(events=...)` forwards plotly events to Shiny inputs: any of `click`, `hover`, `selected` and `relayout` arrive as `input.<id>_<event>` (namespaced inside a module), carrying plotly's event data cut to what serializes (`points` with each point's scalar fields plus `customdata`, `bbox`, `pointNumbers`; `range` or `lassoPoints` for selections; relayout data as is). A click fires on every click; hover is debounced and becomes `None` when the pointer leaves; a deselect sets `selected` to `None`. Handlers attach once per graph div and survive re-renders. `max_event_points` (default 10 000) caps the points one event carries: above it the value arrives with `"points": None` and `point_count` set, its `range` or `lassoPoints` intact, because a point is about 100 bytes of JSON and a box over a dense trace would otherwise build a message of many megabytes, or one above uvicorn's default 16 MB websocket limit, which closes the session (`make bench-events` measures it; 200 000 selected points are 20.9 MB).
- `extend_traces(id, data, indices=None, *, max_points=None)`, `restyle(id, update, indices=None)` and `relayout(id, update)`: in-place updates to the figure an output holds, sent as Shiny custom messages and applied in the browser with `Plotly.extendTraces`, `Plotly.restyle` and `Plotly.relayout`. Values go through plotly's encoder; the id is namespaced inside a module; an update sent while the output has no figure drawn is held and applied after its next draw; a re-render replaces the figure, updates included.
- `enable_compressed_plotly_js(app)` is public: a Core app can serve plotly.js compressed and immutable from its very first request instead of from its first session on.

### Fixed

- `output_plotly()` now carries the htmltools fill CSS itself. On a page that did not load it otherwise (`ui.page_fluid` without a card), a fixed-height output (`output_plotly(id, height="200px")`) with a bare `@render_plotly` drew a 400px graph that overflowed the output and whatever sat below it.
- `output_plotly(id)` (and the Express auto output) did not namespace its id inside a Shiny module, so a `@render_plotly` in a module never found its output.
- The declared dependency floor was wrong: `plotly>=5.0` and `htmltools>=0.5` could not work (`fig_to_ui` needs `to_html(div_id=...)`, which plotly 5.5 introduced; shiny 1.0 itself needs htmltools 0.5.2). The bounds are now `plotly>=5.5`, `htmltools>=0.5.2`, and CI installs exactly that floor (with shiny 1.0) and runs the whole suite against it, browser tests included (`make check-floor`).

## [0.2.0](https://github.com/rvben/shiny-plotly/compare/v0.1.0...v0.2.0) - 2026-08-19

### Changed

- `@render_plotly` is now a Shiny output binding instead of a `render.ui`: the figure travels as plotly JSON and `shiny-plotly.js` draws it with `Plotly.newPlot` the first time and `Plotly.react` on every re-render, into one graph div it keeps. Handlers attached by `post_script` stay attached (it runs once, not on every render), a figure with `layout.uirevision` keeps the user's zoom and pan across re-renders, a render error shows in place and `None` empties the output. Trace data is serialized by plotly's encoder, so numpy arrays, pandas columns and datetimes work as they do in `fig.to_json()`.
- `output_plotly()` carries the plotly.js and helper dependencies itself, so a page-level `plotly_js()` call is no longer needed for it.
- **Breaking:** `@render_plotly` requires `output_plotly(id)`; `ui.output_ui(id)` no longer draws it. `fig_to_ui` is unchanged and remains the path for `@render.ui`.

### Added

- `plotly.min.js` is served pre-compressed (brotli with the optional `brotli` extra, gzip otherwise) with `Cache-Control: public, max-age=31536000, immutable`, `Vary: Accept-Encoding` and an `ETag` per encoding, through a route added in front of Shiny's static mount when the first session renders a figure. Compression runs once per process in a background thread. `SHINY_PLOTLY_NO_COMPRESS=1` turns the route off.
- `shiny-plotly[brotli]` extra.
- Bench: one warm-up visit per server before measuring, HTTP accounting from the browser's Resource Timing (cache hits count as zero bytes), and rows for plotly.js on the wire and requests that left the cache on a repeat visit.

## [0.1.0] - 2026-08-19

### Added

- `@render_plotly`: a `shiny.render.ui` subclass that renders a `plotly.graph_objects.Figure` (or its dict) as HTML drawn with `Plotly.newPlot`. Works in Core and Express, sync or async, bare or with options; `None` renders nothing.
- `output_plotly(id, width=, height=)`: fill-aware placeholder, a drop-in for `output_widget`. No height fills the container from a 400px basis; an explicit height is fixed and opts out of filling.
- `fig_to_ui(...)`: the lower-level fragment builder for use from `@render.ui` or any htmltools context.
- `plotly_js()`: `HTMLDependency` serving plotly.js straight from the installed `plotly` wheel at `/lib/plotly-<version>/plotly.min.js`; every figure carries it, so a page-level call is optional.
- `shiny_plotly_js()` and the `shiny-plotly.js` helper: a `ResizeObserver` keeps each graph sized to its container when the container changes without a window resize, and purges a graph once Shiny replaces the output holding it.
- `figurewidget_margins=True` fills in unset margin sides with the values shinywidgets applies to a `FigureWidget` (l16/t32/r16/b16), for pixel-identical migrations.
- `config` (merged over `{"responsive": True}`) and `post_script` (with `{plot_id}` substitution) options for forwarding plotly events to Shiny inputs.
- Test suite: unit tests, in-process Shiny end-to-end tests over a real websocket, and a headless Chromium suite covering sizing, resize tracking, purge on re-render, full screen and `post_script` wiring.
