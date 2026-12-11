/* chart.js - the live chart page. It draws the candles, the bid and ask lines and the header, and it keeps
   the two tables up to date, from each state the bridge sends (Server-Sent Events at /api/stream).
   The arithmetic is in chart_math.js. The colours are the reference palette's dark steps. */
(function () {
  "use strict";

  const M = window.ChartMath;
  const COLOR = {
    surface: "#1a1a19", grid: "#2c2c2a", primary: "#f0efec", secondary: "#c3c2b7", muted: "#898781",
    up: "#26a69a", down: "#ef5350", bid: "#3987e5", ask: "#d95926",
  };
  // Status is a fixed scale with an icon and a word, never colour alone (good, warning, critical).
  const STATUS = {
    live: { icon: "●", color: "#0ca30c" },
    STALE: { icon: "▲", color: "#fab219" },
    STOPPED: { icon: "■", color: "#e66767" },
    waiting: { icon: "○", color: "#898781" },
    offline: { icon: "×", color: "#e66767" },
  };
  const MONO = "12px Consolas, 'Cascadia Mono', monospace";
  const MONO_BOLD = "bold 12px Consolas, 'Cascadia Mono', monospace";
  const SANS = "13px system-ui, -apple-system, 'Segoe UI', sans-serif";

  const $ = (id) => document.getElementById(id);
  const wrap = $("chart-wrap");
  const canvas = $("chart");
  const tip = $("tip");
  const ctx = canvas.getContext("2d");

  let state = null;         // the last message from the bridge
  let pointer = null;       // the pointer over the canvas, in CSS pixels, or null
  let queued = false;       // a paint is waiting for the next animation frame
  let barsKey = "";         // the bars table is rebuilt only when the bars change

  const fmt = (value) => M.formatPrice(value, state ? state.digits : 0);

  function queuePaint() {
    if (!queued) {
      queued = true;
      requestAnimationFrame(paint);
    }
  }

  // ---- painting ----------------------------------------------------------

  function paint() {
    queued = false;
    const rect = wrap.getBoundingClientRect();
    const dpr = window.devicePixelRatio || 1;
    const width = Math.max(1, Math.floor(rect.width));
    const height = Math.max(1, Math.floor(rect.height));
    if (canvas.width !== Math.round(width * dpr) || canvas.height !== Math.round(height * dpr)) {
      canvas.width = Math.round(width * dpr);
      canvas.height = Math.round(height * dpr);
    }
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.fillStyle = COLOR.surface;
    ctx.fillRect(0, 0, width, height);
    if (!state) {
      centered("connecting to the bridge...", width, height);
      return;
    }
    const scene = M.buildScene(state, width, height);
    if (scene.kind !== "chart") {
      centered(scene.kind === "no-bars" ? "no bars yet" : state.note || "waiting for the feeder", width, height);
      tip.hidden = true;
      return;
    }
    const hover = pointer ? M.indexAt(scene, pointer.x) : -1;
    drawGrid(scene);
    scene.candles.forEach((c, i) => drawCandle(c, i === hover));
    drawLines(scene);
    drawAxisLabels(scene);
    if (hover >= 0) {
      drawCrosshair(scene, hover);
      showTip(scene.candles[hover], width, height);
    } else {
      tip.hidden = true;
    }
  }

  function text(value, x, y, color, options = {}) {
    ctx.font = options.font || MONO;
    ctx.fillStyle = color;
    ctx.textAlign = options.align || "left";
    ctx.textBaseline = options.baseline || "middle";
    ctx.fillText(value, x, y);
  }

  // A straight line. Lines that are 1 or 3 pixels wide sit on whole pixels, so they stay sharp.
  function line(x0, y0, x1, y1, color, width, dash = []) {
    const half = width % 2 === 1 ? 0.5 : 0;
    const vertical = x0 === x1;
    const horizontal = y0 === y1;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = width;
    ctx.lineCap = "round";
    ctx.setLineDash(dash);
    ctx.beginPath();
    ctx.moveTo(vertical ? Math.round(x0) + half : x0, horizontal ? Math.round(y0) + half : y0);
    ctx.lineTo(vertical ? Math.round(x1) + half : x1, horizontal ? Math.round(y1) + half : y1);
    ctx.stroke();
    ctx.restore();
  }

  function centered(value, width, height) {
    text(value, width / 2, height / 2, COLOR.muted, { font: SANS, align: "center" });
  }

  function drawGrid(scene) {
    const b = scene.box;
    for (const g of scene.gridLines) {
      line(b.left, g.y, b.right, g.y, COLOR.grid, 1);
      if (g.showLabel) text(g.text, b.right + 10, g.y, COLOR.muted);
    }
    for (const t of scene.timeLabels) {                       // keep each label inside the plot
      ctx.font = MONO;
      const half = ctx.measureText(t.text).width / 2;
      const x = Math.min(Math.max(t.x, b.left + half), b.right - half);
      text(t.text, x, b.bottom + 6, COLOR.muted, { align: "center", baseline: "top" });
    }
  }

  function drawCandle(c, lifted) {
    const color = c.up ? COLOR.up : COLOR.down;
    line(c.x, c.wickTop, c.x, c.wickBottom, color, 1);
    ctx.fillStyle = color;
    ctx.fillRect(c.x - c.half, c.bodyTop, c.half * 2, c.bodyBottom - c.bodyTop);
    if (c.forming || lifted) {                 // the forming bar and the hovered bar get an outline
      ctx.save();
      ctx.strokeStyle = COLOR.primary;
      ctx.lineWidth = 1;
      ctx.strokeRect(c.x - c.half - 0.5, c.bodyTop - 0.5, c.half * 2 + 1, c.bodyBottom - c.bodyTop + 1);
      ctx.restore();
    }
  }

  function drawLines(scene) {
    const b = scene.box;
    line(b.left, scene.bid.y, b.right, scene.bid.y, COLOR.bid, 2);
    line(b.left, scene.ask.y, b.right, scene.ask.y, COLOR.ask, 2, [6, 4]);
  }

  // The bid and ask labels: a key in the line's colour, then the name and price in primary ink.
  function drawAxisLabels(scene) {
    const b = scene.box;
    const keys = [["bid", scene.bid, []], ["ask", scene.ask, [6, 4]]];
    for (const [name, mark, dash] of keys) {
      line(b.right + 10, mark.labelY, b.right + 24, mark.labelY, COLOR[name], 2, dash);
      text(`${name} ${mark.text}`, b.right + 30, mark.labelY, COLOR.primary, { font: MONO_BOLD });
    }
  }

  function drawCrosshair(scene, index) {
    const b = scene.box;
    const c = scene.candles[index];
    line(c.x, b.top, c.x, b.bottom, COLOR.muted, 1, [3, 3]);
    if (pointer.y >= b.top && pointer.y <= b.bottom) {
      line(b.left, pointer.y, b.right, pointer.y, COLOR.muted, 1, [3, 3]);
      // the bid and ask labels already carry prices: no crosshair tag on top of them
      const onLabel = [scene.bid.labelY, scene.ask.labelY].some((y) => Math.abs(y - pointer.y) < M.LABEL_CLEARANCE_PX);
      if (!onLabel) {
        const value = fmt(M.priceAt(scene, pointer.y));
        ctx.font = MONO;
        const width = ctx.measureText(value).width + 8;
        ctx.fillStyle = COLOR.surface;
        ctx.fillRect(b.right + 4, pointer.y - 9, width, 18);
        text(value, b.right + 8, pointer.y, COLOR.secondary);
      }
    }
  }

  // The tooltip for the hovered candle: labels in muted ink, values in primary ink (built with textContent).
  function showTip(c, width, height) {
    const rows = [
      ["time", M.utcHm(c.t) + (c.forming ? "  (forming)" : "")],
      ["open", fmt(c.o)],
      ["high", fmt(c.h)],
      ["low", fmt(c.l)],
      ["close", fmt(c.c)],
      ["volume", String(c.v)],
    ];
    tip.textContent = "";
    for (const [name, value] of rows) {
      const row = document.createElement("div");
      row.className = "row";
      const key = document.createElement("span");
      key.textContent = name;
      const val = document.createElement("span");
      val.textContent = value;
      row.append(key, val);
      tip.append(row);
    }
    tip.hidden = false;
    const w = tip.offsetWidth;
    const h = tip.offsetHeight;
    const left = c.x + 16 + w > width ? c.x - 16 - w : c.x + 16;
    const top = Math.min(Math.max(pointer.y - h / 2, 6), height - h - 6);
    tip.style.left = `${Math.max(6, left)}px`;
    tip.style.top = `${top}px`;
  }

  // ---- header and tables -------------------------------------------------

  function showStatus(status, note) {
    const s = STATUS[status] || STATUS.waiting;
    const icon = $("pill-icon");
    icon.textContent = s.icon;
    icon.style.color = s.color;
    $("pill-word").textContent = status;
    $("pill-note").textContent = note ? `  ${note}` : "";
  }

  function showHeader() {
    const s = state;
    const q = s.quote;
    const f = s.forming;
    const last = s.bars.length ? s.bars[s.bars.length - 1] : null;
    document.title = s.symbol ? `${s.symbol} ${s.timeframe} ${s.status} - MT5 chart` : "MT5 chart";
    $("symbol").textContent = s.symbol ? `${s.symbol}  ${s.timeframe}` : "MT5 chart";
    $("bid").textContent = q ? fmt(q.bid) : "-";
    $("ask").textContent = q ? fmt(q.ask) : "-";
    $("spread").textContent = q ? `${q.spread_points} pts` : "-";
    $("forming-line").textContent = f
      ? `forming bar   ${M.utcHm(f.t)}   O ${fmt(f.o)}   H ${fmt(f.h)}   L ${fmt(f.l)}   C ${fmt(f.c)}   V ${f.v}`
      : "forming bar: -";
    $("closed-line").textContent = last
      ? `last closed   ${M.utcHm(last.t)}   O ${fmt(last.o)}   H ${fmt(last.h)}   L ${fmt(last.l)}   C ${fmt(last.c)}   V ${last.v}`
      : "last closed bar: none yet";
    $("feed-line").textContent = q
      ? `newest tick #${s.newest_seq}   publishes ${s.publishes}   feeder to bridge ${M.formatMs(s.feeder_to_bridge_ms)}   bridge to page ${M.formatMs(s.bridgeToPageMs)}   times are broker server time`
      : "";
  }

  function cells(row, values) {
    for (const value of values) {
      const td = document.createElement("td");
      td.textContent = value;
      row.append(td);
    }
    return row;
  }

  function emptyRow(body, columns, message) {
    const tr = document.createElement("tr");
    const td = document.createElement("td");
    td.colSpan = columns;
    td.className = "empty";
    td.textContent = message;
    tr.append(td);
    body.append(tr);
  }

  function fillTicks() {
    const body = $("ticks-body");
    body.textContent = "";
    const rows = state.ticks.slice().reverse();            // newest first
    if (!rows.length) return emptyRow(body, 5, "no ticks yet");
    rows.forEach((t, i) => {
      const tr = cells(document.createElement("tr"),
        [String(t.seq), M.utcClock(t.msc), fmt(t.bid), fmt(t.ask), String(t.vol)]);
      if (i === 0) tr.className = "newest";
      body.append(tr);
    });
  }

  function fillBars() {
    const bars = state.bars;
    const last = bars.length ? bars[bars.length - 1] : null;
    const key = `${state.digits}|${bars.length}|${last ? `${last.t}:${last.c}` : ""}`;
    if (key === barsKey) return;
    barsKey = key;
    const body = $("bars-body");
    body.textContent = "";
    if (!bars.length) return emptyRow(body, 6, "no closed bars yet");
    bars.slice().reverse().forEach((b) => {
      body.append(cells(document.createElement("tr"),
        [M.utcHm(b.t), fmt(b.o), fmt(b.h), fmt(b.l), fmt(b.c), String(b.v)]));
    });
  }

  // ---- the feed ----------------------------------------------------------

  function onMessage(event) {
    state = JSON.parse(event.data);
    state.bridgeToPageMs = Date.now() - state.sent_ms;     // the bridge and this page share this PC's clock
    showStatus(state.status, state.note);
    showHeader();
    fillTicks();
    fillBars();
    queuePaint();
  }

  function onError() {
    showStatus("offline", "bridge not reachable, retrying");
  }

  showStatus("waiting", "connecting to the bridge");
  const source = new EventSource("/api/stream");
  source.onmessage = onMessage;
  source.onerror = onError;

  new ResizeObserver(queuePaint).observe(wrap);
  canvas.addEventListener("pointermove", (e) => {
    const r = canvas.getBoundingClientRect();
    pointer = { x: e.clientX - r.left, y: e.clientY - r.top };
    queuePaint();
  });
  canvas.addEventListener("pointerleave", () => {
    pointer = null;
    queuePaint();
  });
  queuePaint();
})();
