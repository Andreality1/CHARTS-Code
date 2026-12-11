/* chart_math.js - the chart's arithmetic, with no DOM, so tests.html can check it.
   The price scale, the candle geometry, the label spacing and the scene that chart.js paints.
   Prices are plain numbers. Bar times are seconds since 1970 and tick times milliseconds; both are
   shown as UTC, which is the broker's server clock. */
(function (root) {
  "use strict";

  const LAYOUT = { padLeft: 8, padTop: 12, priceAxisW: 128, timeAxisH: 26 };
  const VISIBLE_BARS = 120;        // the chart draws the newest this many closed bars; the feed holds more
  const MIN_SPAN_POINTS = 10;      // the price scale is never narrower than this many points
  const PRICE_LINES = 5;           // horizontal grid lines
  const LABEL_GAP_PX = 14;         // the bid and ask labels are pushed apart to at least this
  const LABEL_CLEARANCE_PX = 16;   // a grid label this close to a bid or ask label is left out
  const TIME_LABEL_PX = 84;        // about one time label per this many pixels
  const FLAT_BODY_PX = 1;          // a flat bar still gets a 1-pixel body

  // The price scale: every price inside it, with a margin, and never narrower than minSpan.
  function priceRange(prices, minSpan) {
    let lo = Infinity;
    let hi = -Infinity;
    for (const p of prices) {
      if (p < lo) lo = p;
      if (p > hi) hi = p;
    }
    if (hi - lo < minSpan) {
      const mid = (lo + hi) / 2;
      lo = mid - minSpan / 2;
      hi = mid + minSpan / 2;
    }
    const margin = (hi - lo) * 0.06;
    return { lo: lo - margin, hi: hi + margin };
  }

  // Screen y of a price: hi sits on the top edge of the box, lo on the bottom edge.
  function yOf(price, lo, hi, box) {
    return box.bottom - ((price - lo) * (box.bottom - box.top)) / (hi - lo);
  }

  // The price at a screen y: the inverse of yOf, for a scene's scale.
  function priceAt(scene, y) {
    const { box, lo, hi } = scene;
    return lo + ((box.bottom - y) * (hi - lo)) / (box.bottom - box.top);
  }

  // Two label positions, pushed apart to at least `gap` pixels when they would overlap. Their order is kept.
  function apart(yA, yB, gap) {
    if (Math.abs(yA - yB) >= gap) return [yA, yB];
    const mid = (yA + yB) / 2;
    return yA <= yB ? [mid - gap / 2, mid + gap / 2] : [mid + gap / 2, mid - gap / 2];
  }

  // One candle per bar, spaced evenly from left to right. The last bar is the newest.
  function candles(bars, lo, hi, box) {
    if (!bars.length) return [];
    const slot = (box.right - box.left) / bars.length;
    const half = Math.max(0.5, slot * 0.35);
    return bars.map((b, i) => {
      const top = yOf(Math.max(b.o, b.c), lo, hi, box);
      let bottom = yOf(Math.min(b.o, b.c), lo, hi, box);
      if (bottom - top < FLAT_BODY_PX) bottom = top + FLAT_BODY_PX;
      return {
        x: box.left + slot * (i + 0.5),
        half,
        bodyTop: top,
        bodyBottom: bottom,
        wickTop: yOf(b.h, lo, hi, box),
        wickBottom: yOf(b.l, lo, hi, box),
        up: b.c >= b.o,
      };
    });
  }

  const two = (n) => String(n).padStart(2, "0");

  function formatPrice(value, digits) {
    return Number(value).toFixed(Math.max(0, digits | 0));
  }

  function utcHm(seconds) {
    const d = new Date(seconds * 1000);
    return `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}`;
  }

  function utcClock(msc) {
    const d = new Date(msc);
    const ms = String(d.getUTCMilliseconds()).padStart(3, "0");
    return `${two(d.getUTCHours())}:${two(d.getUTCMinutes())}:${two(d.getUTCSeconds())}.${ms}`;
  }

  function formatMs(value) {
    return value === null || value === undefined ? "-" : `${Number(value).toFixed(2)} ms`;
  }

  // Everything the chart paints, computed from one message from the bridge. `kind` is "waiting" (no feed
  // data yet), "no-bars" (the feed holds no bars yet) or "chart". The newest VISIBLE_BARS closed bars are
  // drawn; the message keeps every bar the feed holds, and the tables show them all.
  function buildScene(state, width, height) {
    const box = {
      left: LAYOUT.padLeft,
      top: LAYOUT.padTop,
      right: width - LAYOUT.priceAxisW,
      bottom: height - LAYOUT.timeAxisH,
    };
    const scene = {
      kind: "waiting", box, lo: 0, hi: 1, slot: 0,
      gridLines: [], candles: [], timeLabels: [], bid: null, ask: null,
    };
    const q = state.quote;
    if (!q) return scene;
    const closed = (state.bars || []).slice(-VISIBLE_BARS);
    const hasForming = Boolean(state.forming) && state.forming.t > 0;
    const bars = hasForming ? closed.concat([state.forming]) : closed;
    if (!bars.length) {
      scene.kind = "no-bars";
      return scene;
    }
    const digits = state.digits;
    const prices = [q.bid, q.ask];
    for (const b of bars) prices.push(b.l, b.h);
    const { lo, hi } = priceRange(prices, Math.max(MIN_SPAN_POINTS * state.point, 1e-9));
    const slot = (box.right - box.left) / bars.length;
    const step = Math.max(1, Math.ceil(TIME_LABEL_PX / slot));

    scene.kind = "chart";
    scene.lo = lo;
    scene.hi = hi;
    scene.slot = slot;
    scene.candles = candles(bars, lo, hi, box).map((geo, i) => ({
      ...geo,
      forming: hasForming && i === bars.length - 1,
      t: bars[i].t,
      o: bars[i].o,
      h: bars[i].h,
      l: bars[i].l,
      c: bars[i].c,
      v: bars[i].v,
    }));
    scene.timeLabels = scene.candles
      .filter((_, i) => i % step === 0)
      .map((c) => ({ x: c.x, text: utcHm(c.t) }));

    const yBid = yOf(q.bid, lo, hi, box);
    const yAsk = yOf(q.ask, lo, hi, box);
    const [labelAsk, labelBid] = apart(yAsk, yBid, LABEL_GAP_PX);
    scene.bid = { y: yBid, labelY: labelBid, price: q.bid, text: formatPrice(q.bid, digits) };
    scene.ask = { y: yAsk, labelY: labelAsk, price: q.ask, text: formatPrice(q.ask, digits) };

    for (let i = 0; i <= PRICE_LINES; i++) {
      const price = lo + ((hi - lo) * i) / PRICE_LINES;
      const y = yOf(price, lo, hi, box);
      const clear = Math.abs(y - labelBid) >= LABEL_CLEARANCE_PX && Math.abs(y - labelAsk) >= LABEL_CLEARANCE_PX;
      scene.gridLines.push({ y, text: formatPrice(price, digits), showLabel: clear });
    }
    return scene;
  }

  // The candle under screen x, or -1 when x is outside the candles.
  function indexAt(scene, x) {
    if (!scene || scene.kind !== "chart" || scene.candles.length === 0) return -1;
    const { box } = scene;
    if (x < box.left || x > box.right) return -1;
    return Math.min(scene.candles.length - 1, Math.floor((x - box.left) / scene.slot));
  }

  root.ChartMath = {
    LAYOUT, VISIBLE_BARS, MIN_SPAN_POINTS, PRICE_LINES, LABEL_GAP_PX, LABEL_CLEARANCE_PX, TIME_LABEL_PX,
    priceRange, yOf, priceAt, apart, candles, formatPrice, utcHm, utcClock, formatMs, buildScene, indexAt,
  };
})(window);
