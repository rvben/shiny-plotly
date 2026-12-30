// The browser half of shiny-plotly: an output binding that draws render_plotly values and
// forwards plotly events to Shiny inputs, a handler that applies the in-place updates sent
// by extend_traces, restyle and relayout, a theme switcher that keeps a figure rendered
// with theme= on the page's color mode, and a size tracker shared with fig_to_ui fragments.
//
// The binding keeps one plotly graph div per output. The first figure is drawn with
// Plotly.newPlot; every later one with Plotly.react, which diffs the figure into the graph
// that is already there instead of tearing it down. So the DOM node, its event handlers
// (post_script and the events option attach once) and plotly's per-graph state survive a
// re-render, and a figure that sets layout.uirevision keeps the zoom and pan the user dragged.
//
// Plotly re-measures a responsive graph only on window resize, and it registers one window
// listener per graph div. So a graph whose card changes size without a window resize (a
// sibling output rendering, a sidebar toggle) stays at its old size, and a graph removed
// from the page is kept alive by that listener forever. One ResizeObserver covers both: a
// size change re-lays the graph out, and the notification for a detached element (size 0x0,
// no longer in the document) purges it, which removes the listener and plotly's state.
(function () {
  "use strict";

  var FILL_BASIS = "400px"; // height of a filling plot when nothing constrains it
  var HOVER_DELAY_MS = 100; // quiet time before a hover (or the pointer leaving) is sent
  var VIEW_DELAY_MS = 100; // quiet time before a zoom or pan asks for a closer sample
  var observer = null;

  function differs(actual, laidOut) {
    // Same tolerance plotly's own autosize applies before it redraws.
    return Math.abs(actual - laidOut) > 1;
  }

  function onResize(entries) {
    for (var i = 0; i < entries.length; i++) {
      var gd = entries[i].target;
      if (!gd.isConnected) {
        observer.unobserve(gd);
        if (gd._shinyPlotlyOutput && !gd._shinyPlotlyOutput.isConnected) {
          cancelDeferred(gd._shinyPlotlyOutput);
        }
        forget(gd);
        if (window.Plotly) window.Plotly.purge(gd);
        continue;
      }
      var rect = entries[i].contentRect;
      var layout = gd._fullLayout;
      if (!layout || (rect.width === 0 && rect.height === 0)) continue;
      if (gd._shinyPlotlyOutput &&
          gd._shinyPlotlyOutput.classList.contains("shiny-plotly-stale")) continue;
      if (differs(rect.width, layout.width) || differs(rect.height, layout.height)) {
        window.Plotly.Plots.resize(gd);
      }
    }
  }

  function track(gd) {
    if (!gd) return;
    if (observer === null && typeof ResizeObserver === "function") {
      observer = new ResizeObserver(onResize);
    }
    if (observer !== null) {
      observer.observe(gd);
      // The observer covers viewport and container changes. Plotly's per-graph window
      // handler would schedule the same resize again and bypass off-screen deferral.
      // Retain its identity: Plotly checks this field before installing a handler on
      // internal redraws, and clears it when responsive is disabled or the graph purged.
      if (gd._responsiveChartHandler) {
        window.removeEventListener("resize", gd._responsiveChartHandler);
      }
    }
  }

  function release(gd) {
    if (observer !== null) observer.unobserve(gd);
    forget(gd);
    if (gd._shinyPlotlyHover) clearTimeout(gd._shinyPlotlyHover.timer);
    if (gd._shinyPlotlyView) clearTimeout(gd._shinyPlotlyView.timer);
    if (window.Plotly && gd._fullLayout) window.Plotly.purge(gd);
  }

  // --- theme: follow the page's color mode ----------------------------------------------
  // A value rendered with theme= names two templates and carries no baked-in one; the
  // mode's template goes into the figure before it is drawn, and a mode flip relayouts it
  // into every themed graph on the page, with no server round-trip. The mode is the
  // data-bs-theme of the graph's nearest ancestor that sets one (ui.input_dark_mode() sets
  // it on <html>), the OS preference otherwise.
  //
  // The templates themselves arrive over their own message and are held here by key, so a
  // page of charts sharing a theme is sent one copy of it rather than one per render. They
  // are held as text and parsed per draw: plotly writes into the layout it is handed, so
  // two graphs must never share one template object.

  var templates = {}; // template JSON text, by key
  var themed = []; // graph divs carrying templates for both modes
  var modeWatcher = null;

  function onTemplates(message) {
    var sent = message.templates;
    for (var key in sent) {
      if (Object.prototype.hasOwnProperty.call(sent, key)) templates[key] = sent[key];
    }
  }

  function themesFor(value) {
    // Inline, for a render with no session to hold the cache (a stub session under Express
    // before it connects, or a value produced outside a session at all).
    if (value.themes) return JSON.parse(value.themes);
    var keys = value.theme_keys;
    if (!keys) return null;
    if (templates[keys.light] === undefined || templates[keys.dark] === undefined) {
      // Only reachable if the message carrying them was lost, which would also have closed
      // the websocket. Drawing untemplated beats not drawing at all.
      console.warn("shiny-plotly: theme templates for this output never arrived; drawing it with plotly's default template");
      return null;
    }
    return {
      light: JSON.parse(templates[keys.light]),
      dark: JSON.parse(templates[keys.dark])
    };
  }

  function colorSchemeQuery() {
    return window.matchMedia ? window.matchMedia("(prefers-color-scheme: dark)") : null;
  }

  function pageMode(el) {
    // Bootstrap honours data-bs-theme on any element, so a card or a sidebar can set a mode
    // for part of a page; the nearest ancestor that names one wins, el itself included.
    for (var node = el; node; node = node.parentElement) {
      var attr = node.getAttribute && node.getAttribute("data-bs-theme");
      if (attr === "dark" || attr === "light") return attr;
    }
    var query = colorSchemeQuery();
    return query && query.matches ? "dark" : "light";
  }

  function retheme(gd) {
    // Not drawn yet: relayout would throw; the retheme chained after the draw catches up.
    if (!gd._shinyPlotlyThemes || !gd._shinyPlotlyDrawn) return Promise.resolve();
    var mode = pageMode(gd);
    if (gd._shinyPlotlyMode === mode) return Promise.resolve();
    gd._shinyPlotlyMode = mode;
    return window.Plotly.relayout(gd, { template: gd._shinyPlotlyThemes[mode] });
  }

  function onModeChange() {
    themed = themed.filter(function (gd) { return gd.isConnected; });
    themed.forEach(function (gd) { retheme(gd); });
  }

  function watchMode(gd) {
    if (themed.indexOf(gd) === -1) themed.push(gd);
    if (modeWatcher !== null) return;
    modeWatcher = new MutationObserver(onModeChange);
    // The whole tree, not just <html>: a container deeper in the page can set the mode for
    // the graphs under it. Every themed graph re-reads its own nearest ancestor, and one
    // whose mode did not change is left alone.
    modeWatcher.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ["data-bs-theme"],
      subtree: true
    });
    var query = colorSchemeQuery();
    if (query && query.addEventListener) query.addEventListener("change", onModeChange);
  }

  function forget(gd) {
    var at = themed.indexOf(gd);
    if (at !== -1) themed.splice(at, 1);
  }

  // --- events to inputs ---------------------------------------------------------------
  // What plotly hands an event handler holds the full trace and axis objects, circular and
  // large; what travels is each point's scalar fields plus the few objects worth having
  // (bbox, pointNumbers, customdata, and a pointNumber that is a [row, column] pair on a
  // 2-D trace such as a heatmap), the same cut Dash makes. Typed arrays, which is how
  // plotly holds decoded bdata, become plain arrays so they serialize as lists.

  function plain(value) {
    if (ArrayBuffer.isView(value)) return Array.prototype.slice.call(value);
    if (Array.isArray(value)) return value.map(plain);
    return value;
  }

  function pointData(gd, point) {
    var out = {};
    for (var key in point) {
      var v = point[key];
      if (v === null || typeof v !== "object") out[key] = v;
    }
    if (point.bbox) out.bbox = point.bbox;
    if (point.pointNumbers) out.pointNumbers = point.pointNumbers;
    // A resampled trace draws a sample; the server knows its points by their place in
    // the full data, so the numbers go out as those.
    var map = gd._shinyPlotlyResample && gd._shinyPlotlyResample.index_maps[point.curveNumber];
    if (map) {
      if (typeof out.pointNumber === "number") out.pointNumber = map[out.pointNumber];
      if (typeof out.pointIndex === "number") out.pointIndex = map[out.pointIndex];
      if (out.pointNumbers) out.pointNumbers = out.pointNumbers.map(function (i) { return map[i]; });
    }
    if (Array.isArray(point.pointNumber)) out.pointNumber = point.pointNumber.slice();
    // Plotly puts the point's customdata on the point itself, looked up the way the trace
    // type addresses its points; a trace without customdata leaves it undefined.
    if (point.customdata !== undefined) out.customdata = plain(point.customdata);
    return out;
  }

  // Above maxPoints (null: no cap) the points stay here and the value carries their count
  // and the selection's geometry, so the server knows what was selected and can recompute
  // membership from its own data; a 100-byte point times a dense trace would otherwise
  // build a message of many megabytes, or one that closes the websocket.
  function pointsData(gd, ev, maxPoints) {
    if (!ev || !ev.points) return null; // a selection cleared by clicking empty space
    var out = {};
    if (maxPoints !== null && maxPoints !== undefined && ev.points.length > maxPoints) {
      out.points = null;
      out.point_count = ev.points.length;
    } else {
      out.points = ev.points.map(function (p) { return pointData(gd, p); });
    }
    if (ev.range) out.range = ev.range;
    if (ev.lassoPoints) out.lassoPoints = ev.lassoPoints;
    return out;
  }

  function relayoutData(ev) {
    var out = {};
    for (var key in ev) out[key] = plain(ev[key]);
    return out;
  }

  // A legend event names a trace, not points: the trace's index and, because the event
  // fires before the default toggle, the visibility the click is about to change. For a
  // trace type whose legend items are labels (pie, funnelarea) plotly adds the label.
  function legendData(gd, ev) {
    var out = { curve_number: ev.curveNumber, expanded_index: ev.expandedIndex };
    var trace = gd._fullData && gd._fullData[ev.curveNumber];
    if (trace) {
      out.name = trace.name;
      out.visible = trace.visible;
    }
    if (ev.label !== undefined) out.label = ev.label;
    return out;
  }

  // Wires the requested plotly events of one graph div to inputs named <output id>_<event>.
  // Called once per graph div, right after its first draw; Plotly.react keeps the handlers.
  function attachEvents(gd, outputId, names, maxPoints) {
    var hover = { timer: null };
    gd._shinyPlotlyHover = hover;
    function send(name, value, options) {
      window.Shiny.setInputValue(outputId + "_" + name, value, options);
    }
    function hoverLater(value) {
      clearTimeout(hover.timer);
      hover.timer = setTimeout(function () { send("hover", value); }, HOVER_DELAY_MS);
    }
    function points(ev) {
      return pointsData(gd, ev, maxPoints);
    }
    names.forEach(function (name) {
      if (name === "click") {
        // Every click counts, a repeated one too; the same rule as Shiny's plot clicks.
        gd.on("plotly_click", function (ev) { send("click", points(ev), { priority: "event" }); });
      } else if (name === "hover") {
        gd.on("plotly_hover", function (ev) { hoverLater(points(ev)); });
        gd.on("plotly_unhover", function () { hoverLater(null); });
      } else if (name === "selected") {
        gd.on("plotly_selected", function (ev) { send("selected", points(ev)); });
        gd.on("plotly_deselect", function () { send("selected", null); });
      } else if (name === "relayout") {
        gd.on("plotly_relayout", function (ev) { send("relayout", relayoutData(ev)); });
      } else if (name === "doubleclick") {
        // The event hands its handler nothing, so the value is a count kept on the graph
        // div: it changes on every double-click, which is what invalidates the input.
        gd.on("plotly_doubleclick", function () {
          gd._shinyPlotlyDblclicks = (gd._shinyPlotlyDblclicks || 0) + 1;
          send("doubleclick", gd._shinyPlotlyDblclicks);
        });
      } else if (name === "legendclick" || name === "legenddoubleclick") {
        // priority event, like click: a repeated click on the same item counts again.
        gd.on("plotly_" + name, function (ev) {
          send(name, legendData(gd, ev), { priority: "event" });
        });
      }
    });
  }

  // --- resampling: a closer sample for every zoom and pan --------------------------------
  // A figure rendered with resample= draws a sample of each long trace, and the server
  // keeps the full data. When the view of an axis carrying one changes, the graph reports
  // the new range (null for an autoranged axis, which wants the whole trace back) through
  // the input <output id>__shiny_plotly_view, and the server answers with a sample of just
  // that range, restyled into the traces.
  //
  // Every change of view takes a new sequence number at once, before the quiet period, and
  // an answer is drawn only for the latest number and the figure's current revision. So an
  // answer about a view the user has already left, or about a figure since re-rendered, is
  // dropped rather than drawn over what is on screen.

  var CONTINUOUS = ["linear", "date", "log"];

  function axisKey(name) {
    return name.charAt(0) + "axis" + name.slice(1); // "x2" -> "xaxis2"
  }

  // The range of each axis carrying a resampled trace, in the unit plotly computes with
  // (milliseconds for dates, the value itself for a log axis); an axis that is no longer
  // a continuous one is left out, and its traces keep the sample they have.
  function currentView(gd) {
    var sampled = gd._shinyPlotlyResample;
    var axes = {};
    Object.keys(sampled.axes).forEach(function (index) {
      var name = sampled.axes[index];
      var ax = gd._fullLayout[axisKey(name)];
      if (!ax || CONTINUOUS.indexOf(ax.type) === -1) return;
      axes[name] = ax.autorange ? null : [ax.r2c(ax.range[0]), ax.r2c(ax.range[1])];
    });
    return axes;
  }

  function requestView(gd) {
    var view = gd._shinyPlotlyView;
    var axes = currentView(gd);
    view.requested = JSON.stringify(axes);
    window.Shiny.setInputValue(view.outputId + "__shiny_plotly_view", {
      revision: gd._shinyPlotlyResample.revision,
      seq: view.seq,
      index_from_x: true,
      axes: axes
    }, { priority: "event" });
  }

  function onViewChange(gd) {
    var view = gd._shinyPlotlyView;
    if (!gd._shinyPlotlyResample || gd._shinyPlotlyResample.revision === null) return;
    if (view.timer === null && JSON.stringify(currentView(gd)) === view.requested) return;
    view.seq += 1;
    clearTimeout(view.timer);
    view.timer = setTimeout(function () {
      view.timer = null;
      requestView(gd);
    }, VIEW_DELAY_MS);
  }

  function watchView(gd, outputId) {
    gd._shinyPlotlyView = { outputId: outputId, seq: 0, timer: null, requested: null };
    gd.on("plotly_relayout", function () { onViewChange(gd); });
  }

  // After each draw: a fresh sample is of the full range, so a view the user kept across
  // a re-render (layout.uirevision) or a range the figure sets asks for its own at once.
  function afterSampledDraw(gd) {
    var view = gd._shinyPlotlyView;
    view.seq += 1;
    clearTimeout(view.timer);
    view.timer = null;
    var sampled = gd._shinyPlotlyResample;
    if (!sampled || sampled.revision === null) return;
    var axes = currentView(gd);
    var zoomed = Object.keys(axes).some(function (name) { return axes[name] !== null; });
    if (zoomed) requestView(gd);
    else view.requested = JSON.stringify(axes);
  }

  // The server's answer: [revision, seq, {trace index: {attributes, index_map}}], drawn in
  // one restyle. A trace without some attribute leaves that entry undefined, which restyle
  // skips.
  function applySample(gd, args) {
    var sampled = gd._shinyPlotlyResample;
    var view = gd._shinyPlotlyView;
    if (!sampled || args[0] !== sampled.revision || args[1] !== view.seq) return Promise.resolve();
    var traces = args[2];
    var indices = Object.keys(traces).map(Number);
    var update = {};
    indices.forEach(function (index, at) {
      var attributes = traces[index].attributes;
      Object.keys(attributes).forEach(function (path) {
        if (!update[path]) update[path] = new Array(indices.length);
        // Plain arrays: restyle reads an array of per-trace arrays, which a binary
        // {dtype, bdata} object is not.
        update[path][at] = plainArray(attributes[path]);
      });
      var map = traces[index].index_map;
      sampled.index_maps[index] = map === "x" ? update.x[at].slice() : map;
    });
    return window.Plotly.restyle(gd, update, indices);
  }

  // --- off-screen deferral -------------------------------------------------------------
  // Each figure owns its updates. A waiting figure can be replaced; an active draw cannot
  // be interrupted, so its successor waits for it. flush also waits for these active draws.
  var DEFER_MARGIN_PX = 200;
  var deferredOutputs = new Set();
  var viewWatcher = null;
  var removalWatcher = null;
  var readyScheduled = false;
  var drainScheduled = false;
  var drainRunning = false;
  var viewScheduled = false;

  // ResizeObserver only tracks successfully drawn graphs. Watch removal while work or a
  // failure is retained too, including a first draw that has not yet installed its tracker.
  function rememberDeferred(el) {
    var first = deferredOutputs.size === 0;
    deferredOutputs.add(el);
    if (!first) return;
    if (removalWatcher === null) {
      removalWatcher = new MutationObserver(function () {
        Array.from(deferredOutputs).forEach(function (output) {
          if (output.isConnected) return;
          cancelDeferred(output);
          var gd = graphDiv(output);
          if (gd) release(gd);
        });
      });
    }
    removalWatcher.observe(document.documentElement, { childList: true, subtree: true });
  }

  function forgetDeferred(el) {
    deferredOutputs.delete(el);
    if (deferredOutputs.size === 0 && removalWatcher) removalWatcher.disconnect();
  }

  function deferrable(el) {
    var gd = graphDiv(el);
    if (!gd || !gd._shinyPlotlyDrawn) return false;
    var rect = el.getBoundingClientRect();
    var height = window.innerHeight || document.documentElement.clientHeight;
    var width = window.innerWidth || document.documentElement.clientWidth;
    return rect.bottom < -DEFER_MARGIN_PX || rect.top > height + DEFER_MARGIN_PX ||
      rect.right < -DEFER_MARGIN_PX || rect.left > width + DEFER_MARGIN_PX;
  }

  function deferredState(el) {
    if (!el._shinyPlotlyDeferred) {
      el._shinyPlotlyDeferred = { waiting: null, active: null, error: null };
      el.addEventListener("pointerenter", function () { drawNear(el, true); });
      el.addEventListener("focusin", function () { drawNear(el, true); });
    }
    return el._shinyPlotlyDeferred;
  }

  function stopWatching(el) {
    if (viewWatcher) viewWatcher.unobserve(el);
  }

  function cancelDeferred(el) {
    var state = el._shinyPlotlyDeferred;
    if (!state) return;
    if (state.active) {
      state.active.cancelled = true;
      state.active._shinyPlotlyPending = null;
      // The graph is being removed. A fresh first draw gets a new graph div and need not
      // wait for Plotly to finish work on the detached one.
      state.active = null;
    }
    state.waiting = null;
    state.error = null;
    stopWatching(el);
    forgetDeferred(el);
    el.classList.remove("shiny-plotly-stale");
  }

  function reportDraw(el, promise) {
    promise.catch(function (err) {
      console.error("shiny-plotly: deferred draw of '" + el.id + "' failed:", err);
    });
  }

  function drawNear(el, force) {
    if (!el.isConnected) { cancelDeferred(el); return; }
    var state = el._shinyPlotlyDeferred;
    if (!state || !state.waiting || (!force && deferrable(el))) return;
    state.waiting.ready = true;
    stopWatching(el);
    if (coalesces(el)) scheduleReady();
    else reportDraw(el, settleDeferred(el, false));
  }

  function watchWaiting(el) {
    if (viewWatcher === null && typeof IntersectionObserver === "function") {
      viewWatcher = new IntersectionObserver(function (entries) {
        entries.forEach(function (entry) { drawNear(entry.target, false); });
      }, { rootMargin: DEFER_MARGIN_PX + "px" });
    }
    if (viewWatcher) viewWatcher.observe(el);
  }

  // IntersectionObserver clips against scrolling ancestors. Also check viewport bounds
  // on scroll/resize, so eligibility and promotion use the same viewport-only rule.
  function checkDeferredView() {
    if (viewScheduled || deferredOutputs.size === 0) return;
    viewScheduled = true;
    window.requestAnimationFrame(function () {
      viewScheduled = false;
      Array.from(deferredOutputs).forEach(function (el) { drawNear(el, false); });
    });
  }

  function finishDeferred(el, job, err) {
    var state = el._shinyPlotlyDeferred;
    if (state.active !== job) return;
    state.active = null;
    if (err && !job.cancelled && !state.waiting) state.error = err;
    if (!state.waiting && !state.error) {
      forgetDeferred(el);
      el.classList.remove("shiny-plotly-stale");
    }
    scheduleReady();
    scheduleDrain();
  }

  function startDeferred(el) {
    var state = el._shinyPlotlyDeferred;
    var job = state.waiting;
    state.waiting = null;
    state.active = job;
    // Move this output behind the others so a frequently updated chart cannot starve them.
    deferredOutputs.delete(el);
    deferredOutputs.add(el);
    stopWatching(el);
    // Keep active set through the draw, the updates and the final resize. New messages
    // continue to queue on this job, never on a graph that is still being replaced.
    function finishUpdates() {
      if (job.cancelled || !el.isConnected) return Promise.resolve();
      return applyPending(job, graphDiv(el), function () {
        return !job.cancelled && el.isConnected;
      }).then(function () {
        if (job.cancelled || !el.isConnected) return;
        if (job._shinyPlotlyPending) return finishUpdates();
        var gd = graphDiv(el);
        return retheme(gd).then(function () {
          if (job.cancelled || !el.isConnected) return;
          if (gd._fullLayout && (differs(gd.clientWidth, gd._fullLayout.width) ||
              differs(gd.clientHeight, gd._fullLayout.height))) {
            return window.Plotly.Plots.resize(gd);
          }
        }).then(function () {
          if (job._shinyPlotlyPending) return finishUpdates();
        });
      });
    }
    job.promise = Promise.resolve().then(function () {
      if (job.cancelled || !el.isConnected) return;
      return draw(el, job.value);
    }).then(finishUpdates).then(function () {
      finishDeferred(el, job, null);
    }, function (err) {
      finishDeferred(el, job, err);
      if (!job.cancelled) throw err;
    });
    return job.promise;
  }

  function settleDeferred(el, force) {
    if (!el.isConnected) { cancelDeferred(el); return Promise.resolve(); }
    var state = el._shinyPlotlyDeferred;
    if (!state) return Promise.resolve();
    if (force && state.waiting) state.waiting.ready = true;
    if (state.active) {
      // A predecessor's failure belongs to it. A replacement still gets its own draw;
      // without a replacement, settleDeferred reports the retained failure below.
      var next = function () { return settleDeferred(el, force); };
      return state.active.promise.then(next, next);
    }
    if (state.waiting && state.waiting.ready) {
      return startDeferred(el).then(function () { return settleDeferred(el, force); });
    }
    if (state.error) return Promise.reject(state.error);
    return Promise.resolve();
  }

  function coalesces(el) {
    return el.hasAttribute("data-shiny-plotly-coalesce");
  }

  // Yield between visible redraws so WebSocket messages can replace waiting snapshots.
  // A timer progresses in hidden tabs too, where animation frames may be suspended.
  // Start one output per turn; moving it to the back in startDeferred keeps this fair.
  function scheduleReady() {
    if (readyScheduled) return;
    var candidate = function (el) {
      var state = el._shinyPlotlyDeferred;
      return coalesces(el) && state.waiting && state.waiting.ready && !state.active;
    };
    if (!Array.from(deferredOutputs).some(candidate)) return;
    readyScheduled = true;
    setTimeout(function () {
      readyScheduled = false;
      var el = Array.from(deferredOutputs).find(candidate);
      if (!el) return;
      if (!el.isConnected) cancelDeferred(el);
      else reportDraw(el, startDeferred(el));
      scheduleReady();
    }, 0);
  }

  function renderDeferred(el, value) {
    var state = deferredState(el);
    state.error = null;
    // Replacing a waiting figure drops its updates. Updates belonging to a draw already
    // started finish with that draw; the replacement then overwrites them normally.
    var pending = !state.waiting && !state.active ? el._shinyPlotlyPending : null;
    el._shinyPlotlyPending = null;
    state.waiting = { value: value,
      ready: !el.hasAttribute("data-shiny-plotly-defer") || !deferrable(el),
      cancelled: false, _shinyPlotlyPending: pending };
    rememberDeferred(el);
    if (state.waiting.ready) {
      var gd = graphDiv(el);
      if (coalesces(el) && gd && gd._shinyPlotlyDrawn) {
        el.classList.add("shiny-plotly-stale");
        scheduleReady();
        return;
      }
      var promise = settleDeferred(el, false);
      reportDraw(el, promise);
      // Shiny awaits output bindings serially. Retain the failure for flush(), but
      // let the rest of this values message render even if this output failed.
      return promise.catch(function () {});
    }
    el.classList.add("shiny-plotly-stale");
    watchWaiting(el);
    scheduleDrain();
  }

  // One background draw at a time, even when another value arrives during an idle draw.
  // A timeout ensures progress on busy pages; a timer supplies the same behavior in Safari.
  function scheduleDrain() {
    if (drainScheduled || drainRunning) return;
    var candidate = Array.from(deferredOutputs).some(function (el) {
      var state = el._shinyPlotlyDeferred;
      return state.waiting && !state.active && !(coalesces(el) && state.waiting.ready);
    });
    if (!candidate) return;
    drainScheduled = true;
    var callback = function () {
      drainScheduled = false;
      var el = Array.from(deferredOutputs).find(function (output) {
        var state = output._shinyPlotlyDeferred;
        return state.waiting && !state.active && !(coalesces(output) && state.waiting.ready);
      });
      if (!el) return;
      if (!el.isConnected) { cancelDeferred(el); scheduleDrain(); return; }
      drainRunning = true;
      el._shinyPlotlyDeferred.waiting.ready = true;
      var promise = startDeferred(el);
      reportDraw(el, promise);
      function next() { drainRunning = false; scheduleDrain(); }
      promise.then(next, next);
    };
    if (window.requestIdleCallback) window.requestIdleCallback(callback, { timeout: 1000 });
    else setTimeout(callback, 50);
  }

  function flushDeferred() {
    return Promise.all(Array.from(deferredOutputs).map(function (el) {
      return settleDeferred(el, true);
    })).then(function () {});
  }

  // --- the output binding -------------------------------------------------------------

  function graphDiv(el) {
    return el.querySelector(":scope > .shiny-plotly > .plotly-graph-div");
  }

  function clear(el) {
    var gd = graphDiv(el);
    if (gd) release(gd);
    while (el.firstChild) el.removeChild(el.firstChild);
  }

  // Builds the container and graph div for an output that has none yet; the container
  // carries the size options and the fill class, the graph div fills the container.
  function create(el, value) {
    var container = document.createElement("div");
    container.className = value.height ? "shiny-plotly" : "shiny-plotly html-fill-item";
    container.style.height = value.height || FILL_BASIS;
    container.style.width = value.width || "100%";
    var gd = document.createElement("div");
    gd.id = el.id + "-plotly";
    gd._shinyPlotlyOutput = el;
    gd.className = "plotly-graph-div";
    gd.style.height = "100%";
    gd.style.width = "100%";
    container.appendChild(gd);
    el.appendChild(container);
    return gd;
  }

  // The figure is drawn by the time the script runs, so a script that throws is reported
  // and the chart carries on: held updates, theming and events do not depend on it.
  function runPostScript(gd, script) {
    if (!script) return;
    try {
      /* eslint-disable-next-line no-new-func */
      new Function(script.replace(/\{plot_id\}/g, gd.id))();
    } catch (err) {
      console.error("shiny-plotly: post_script of '" + gd.id + "' failed:", err);
    }
  }

  function draw(el, value) {
    if (value === null || value === undefined) {
      clear(el);
      return Promise.resolve();
    }
    if (!window.Plotly) {
      throw new Error("plotly.js is not loaded; use output_plotly() for render_plotly outputs");
    }
    var figure = JSON.parse(value.figure);
    figure.config = value.config;
    var themes = themesFor(value);
    var gd = graphDiv(el);
    var redraw = gd !== null && gd._shinyPlotlyDrawn;
    if (!redraw) {
      clear(el); // an error message may be showing
      gd = create(el, value);
    }
    // The graph div exists before the mode is read: the mode comes from where the graph
    // sits on the page, so there has to be a graph there to ask about.
    gd._shinyPlotlyThemes = themes;
    gd._shinyPlotlyResample = value.resample || null;
    if (themes) {
      gd._shinyPlotlyMode = pageMode(gd);
      figure.layout = figure.layout || {};
      figure.layout.template = themes[gd._shinyPlotlyMode];
      watchMode(gd);
    }
    if (redraw) {
      // The retheme covers a mode that flipped while the draw was in flight.
      return window.Plotly.react(gd, figure).then(function () {
        if (!gd.isConnected || graphDiv(el) !== gd) { release(gd); return; }
        track(gd); // react can install a new responsive handler after a config change
        afterSampledDraw(gd);
        return retheme(gd);
      });
    }
    return window.Plotly.newPlot(gd, figure).then(function () {
      if (!gd.isConnected || graphDiv(el) !== gd) { release(gd); return; }
      track(gd);
      watchView(gd, el.id);
      if (value.events && value.events.length) {
        attachEvents(gd, el.id, value.events, value.max_event_points);
      }
      runPostScript(gd, value.post_script);
      gd._shinyPlotlyDrawn = true;
      afterSampledDraw(gd);
      return applyPending(el, gd).then(function () { return retheme(gd); });
    });
  }

  // --- in-place updates -----------------------------------------------------------------
  // extend_traces, restyle and relayout send {id, method, args}: the output id, the name of
  // the Plotly function, and its arguments after the graph div as plotly JSON. An update for
  // an output that has no figure drawn right now (a slow first render, an output in a hidden
  // tab, an output showing an error or emptied by a None) is held on the output element and
  // applied, in order, right after its next draw. One for an id with no output on the page
  // is dropped with a warning.
  //
  // A stream into an output in a hidden tab would otherwise queue one update per tick, each
  // a redraw on reveal, so a held extend or prepend is folded into the one held just before
  // it when both name the same traces, attributes and cap: their points are joined and cut
  // to the cap, which is exactly what the two calls would have left on the traces.

  // Per-trace arrays for every attribute, one per index; anything else (a scalar, a typed
  // array spelled as bdata) is applied as sent.
  function perTraceArrays(data) {
    var keys = Object.keys(data);
    if (keys.length === 0) return null;
    var count = null;
    for (var i = 0; i < keys.length; i++) {
      var column = data[keys[i]];
      if (!Array.isArray(column) || !column.every(Array.isArray)) return null;
      if (count !== null && column.length !== count) return null;
      count = column.length;
    }
    return keys.sort();
  }

  function mergeable(held, next) {
    if (held.method !== next.method) return false;
    if (next.method !== "extendTraces" && next.method !== "prependTraces") return false;
    var a = held.args, b = next.args;
    if (JSON.stringify(a[1]) !== JSON.stringify(b[1])) return false;
    if (a[2] !== b[2] || (a[2] !== null && typeof a[2] !== "number")) return false;
    var keys = perTraceArrays(a[0]);
    return keys !== null && JSON.stringify(keys) === JSON.stringify(perTraceArrays(b[0]));
  }

  // Folds next into held: extend appends and keeps the last maxPoints, prepend puts the
  // newer points in front and keeps the first maxPoints, as Plotly does to the trace.
  function merge(held, next) {
    var cap = held.args[2];
    var extend = held.method === "extendTraces";
    Object.keys(held.args[0]).forEach(function (key) {
      var older = held.args[0][key], newer = next.args[0][key];
      held.args[0][key] = older.map(function (points, i) {
        var joined = extend ? points.concat(newer[i]) : newer[i].concat(points);
        if (cap === null || joined.length <= cap) return joined;
        return extend ? joined.slice(joined.length - cap) : joined.slice(0, cap);
      });
    });
  }

  function hold(el, update) {
    var queue = el._shinyPlotlyPending || (el._shinyPlotlyPending = []);
    var held = { method: update.method, args: JSON.parse(update.args) };
    var last = queue[queue.length - 1];
    if (last && mergeable(last, held)) merge(last, held);
    else queue.push(held);
  }

  // plotly 6 sends a figure's numpy arrays as binary, {dtype, bdata[, shape]}, which
  // plotly.js keeps on the trace as sent and draws from a typed array.
  var TYPED_ARRAYS = {
    i1: Int8Array, u1: Uint8Array, u1c: Uint8ClampedArray, i2: Int16Array, u2: Uint16Array,
    i4: Int32Array, u4: Uint32Array, f4: Float32Array, f8: Float64Array
  };

  function isBinary(value) {
    return value !== null && typeof value === "object" && typeof value.bdata === "string" &&
      TYPED_ARRAYS.hasOwnProperty(value.dtype);
  }

  // The values of a 1-D binary array as a typed array, of a 2-D one as rows of them; null
  // for more dimensions, which no update extends.
  function decodeBinary(spec) {
    var shape = spec.shape ? String(spec.shape).split(",").map(Number) : [];
    if (shape.length > 2) return null;
    var bytes = window.atob(spec.bdata);
    var buffer = new Uint8Array(bytes.length);
    for (var i = 0; i < bytes.length; i++) buffer[i] = bytes.charCodeAt(i);
    var flat = new TYPED_ARRAYS[spec.dtype](buffer.buffer);
    if (shape.length < 2) return flat;
    var rows = [];
    for (var r = 0; r < shape[0]; r++) rows.push(flat.subarray(r * shape[1], (r + 1) * shape[1]));
    return rows;
  }

  // An array of values, or of rows of values, as plain arrays, whatever form it came in;
  // anything else as it is.
  function plainArray(value) {
    var decoded = isBinary(value) ? decodeBinary(value) : value;
    if (decoded === null) return value;
    if (ArrayBuffer.isView(decoded)) return Array.prototype.slice.call(decoded);
    if (Array.isArray(decoded)) {
      return decoded.map(function (v) { return ArrayBuffer.isView(v) ? plainArray(v) : v; });
    }
    return decoded;
  }

  // extendTraces and prependTraces join plain arrays to plain arrays and a typed array only
  // to one of its own type, so a trace built from numpy (an int8 np.arange, say) could take
  // no new points at all. The attributes an extend or prepend reaches become plain arrays
  // of their values first, as if the figure had been built from lists; a plain array holds
  // a 300 or a 0.5 where an int8 array would wrap or truncate them.
  function plainTargets(gd, data, indices) {
    Object.keys(data).forEach(function (key) {
      var path = key.split(".");
      indices.forEach(function (index) {
        var node = gd.data[index < 0 ? gd.data.length + index : index];
        for (var i = 0; node && i < path.length - 1; i++) node = node[path[i]];
        var last = path[path.length - 1];
        if (node && node[last] !== undefined) node[last] = plainArray(node[last]);
      });
    });
  }

  function applyUpdate(gd, update) {
    var args = update.args;
    if (update.method === "resample") return applySample(gd, args);
    if (update.method === "extendTraces" || update.method === "prependTraces") {
      // Both want an array of indices and no maxPoints rather than null.
      if (args[1] === null) args[1] = gd.data.map(function (_, i) { return i; });
      if (args[2] === null) args.length = 2;
      plainTargets(gd, args[0], args[1]);
    }
    return window.Plotly[update.method].apply(window.Plotly, [gd].concat(args));
  }

  function applyPending(el, gd, current) {
    var queue = el._shinyPlotlyPending || [];
    el._shinyPlotlyPending = null;
    return queue.reduce(function (chain, update) {
      return chain.then(function () {
        if (!current || current()) return applyUpdate(gd, update);
      });
    }, Promise.resolve());
  }

  function onUpdate(update) {
    var el = document.getElementById(update.id);
    if (!el) {
      console.warn("shiny-plotly: " + update.method + " for '" + update.id + "' dropped: no such output on the page");
      return;
    }
    var state = el._shinyPlotlyDeferred;
    if (state && state.waiting) { hold(state.waiting, update); return; }
    if (state && state.active && !state.active.cancelled) {
      hold(state.active, update);
      return;
    }
    if (state && state.error) {
      // The current figure is unreliable. A replacement resets it and supersedes its
      // updates, so retaining a stream here would grow a queue that cannot be applied.
      console.warn("shiny-plotly: " + update.method + " for '" + el.id +
        "' dropped after a failed draw; re-render the output to recover");
      return;
    }
    var gd = graphDiv(el);
    if (gd && gd._shinyPlotlyDrawn) {
      applyUpdate(gd, { method: update.method, args: JSON.parse(update.args) });
      return;
    }
    hold(el, update);
  }

  function register() {
    if (!window.Shiny || !window.Shiny.OutputBinding) return false;
    var binding = new window.Shiny.OutputBinding();
    binding.find = function (scope) {
      return window.jQuery(scope).find(".shiny-plotly-output");
    };
    binding.renderValue = function (el, value) {
      if (value !== null && value !== undefined &&
          (el.hasAttribute("data-shiny-plotly-defer") || coalesces(el))) {
        return renderDeferred(el, value);
      }
      cancelDeferred(el);
      return draw(el, value);
    };
    // Shiny's default renderError writes the message over the output's children, which
    // would leave plotly's state behind; release the graph first. The classes match the
    // default so Shiny's error styling applies.
    binding.renderError = function (el, err) {
      this.clearError(el);
      cancelDeferred(el);
      clear(el);
      if (err.message === "") return;
      el.classList.add("shiny-output-error");
      if (err.type) {
        var types = Array.isArray(err.type) ? err.type : [err.type];
        for (var i = 0; i < types.length; i++) el.classList.add("shiny-output-error-" + types[i]);
      }
      el.textContent = err.message;
    };
    window.Shiny.outputBindings.register(binding, "shiny-plotly.output");
    window.Shiny.addCustomMessageHandler("shiny-plotly", onUpdate);
    window.Shiny.addCustomMessageHandler("shiny-plotly-template", onTemplates);
    window.addEventListener("scroll", checkDeferredView, { capture: true, passive: true });
    window.addEventListener("resize", checkDeferredView);
    // Native print events cannot await a promise. Start a best-effort refresh; callers
    // needing a complete printed snapshot await flush() before invoking window.print().
    window.addEventListener("beforeprint", function () {
      reportDraw({ id: "beforeprint" }, flushDeferred());
    });
    return true;
  }

  window.shinyPlotly = {
    // Called from a fig_to_ui fragment right after Plotly.newPlot resolves.
    track: track,
    // Resolves after waiting and active figures, their updates and resizing finish.
    flush: flushDeferred
  };

  if (!register()) {
    document.addEventListener("DOMContentLoaded", register);
  }
})();
