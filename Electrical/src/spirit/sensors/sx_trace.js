// One scrolling trace. Redrawn every animation frame straight from window.SpiritBus,
// so Python never sends anything per frame.

const C = {
  grid: 'rgba(96,136,204,0.09)',
  label: 'rgba(236,232,223,0.38)',
  line: '#ECE8DF',
  ghost: 'rgba(147,178,226,0.4)',
  blue: '#93B2E2',
  blueDark: '#253D61',
  warn: '#E2BD6B',
  alarm: '#E27A66',
  panel: '#0B0C0E',
  stale: 'rgba(236,232,223,0.3)',
};
const STATE_COLOR = { ok: C.line, latched: C.warn, warn: C.warn, alarm: C.alarm, stale: C.stale };
const FONT = '9.5px "Martian Mono", ui-monospace, Menlo, Consolas, monospace';

// grid spacing in seconds for a given window
function timeStep(win) {
  if (win <= 5) return 0.5;
  if (win <= 10) return 1;
  if (win <= 30) return 5;
  return 10;
}

// ~3 round numbers between lo and hi
function niceTicks(lo, hi, count) {
  const raw = (hi - lo) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const norm = raw / mag;
  const step = (norm < 1.5 ? 1 : norm < 3 ? 2 : norm < 7 ? 5 : 10) * mag;
  const out = [];
  for (let v = Math.ceil(lo / step) * step; v <= hi; v += step) out.push(v);
  return { ticks: out, step };
}

function clock(t, withTenths) {
  const d = new Date(t * 1000);
  const p = (x) => String(x).padStart(2, '0');
  const s = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
  return withTenths ? `${s}.${Math.floor(d.getMilliseconds() / 100)}` : s;
}

class TraceView {
  constructor(el, canvas, props) {
    this.el = el;
    this.canvas = canvas;
    this.ctx = canvas.getContext('2d');
    this.props = props;
    this.bus = window.SpiritBus;
    this.visible = true;
    this.w = 0;
    this.h = 0;
    this.dpr = 1;
    this.yLo = null;
    this.yHi = null;
    this.fitVersion = -1;
  }

  resize() {
    const r = this.el.getBoundingClientRect();
    this.dpr = window.devicePixelRatio || 1;
    this.w = r.width;
    this.h = r.height;
    this.canvas.width = Math.round(r.width * this.dpr);
    this.canvas.height = Math.round(r.height * this.dpr);
  }

  // Builds the trace as one Path2D. When there are more samples than pixels, each device
  // pixel column becomes a min/max bar so spikes never vanish when zoomed out.
  path(t, v, i0, i1, shift, t0, kx, yOf, maxGap) {
    const p = new Path2D();
    const dpr = this.dpr;
    const dense = (i1 - i0) > this.w * dpr * 1.5;
    let started = false, prev = -Infinity;

    if (!dense) {
      for (let i = i0; i < i1; i++) {
        const ti = t[i] - shift;
        const x = (ti - t0) * kx, y = yOf(v[i]);
        if (started && ti - prev <= maxGap) p.lineTo(x, y); else p.moveTo(x, y);
        started = true;
        prev = ti;
      }
      return p;
    }

    let col = null, first = 0, mn = 0, mx = 0, last = 0, joined = false;
    const flush = () => {
      const x = (col + 0.5) / dpr;
      if (joined && started) p.lineTo(x, yOf(first)); else p.moveTo(x, yOf(first));
      p.lineTo(x, yOf(mn));
      p.lineTo(x, yOf(mx));
      p.lineTo(x, yOf(last));
      started = true;
    };
    for (let i = i0; i < i1; i++) {
      const ti = t[i] - shift;
      const c = Math.floor((ti - t0) * kx * dpr);
      const y = v[i];
      const gap = ti - prev > maxGap;
      if (c !== col || gap) {
        if (col !== null) flush();
        col = c; first = mn = mx = last = y; joined = !gap;
      } else {
        if (y < mn) mn = y;
        if (y > mx) mx = y;
        last = y;
      }
      prev = ti;
    }
    if (col !== null) flush();
    return p;
  }

  draw(now) {
    const { ctx, w: W, h: H, bus } = this;
    if (!W || !H) return;
    const P = this.props;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, W, H);
    ctx.font = FONT;

    const win = bus.viewWindow, t0 = now - win, t1 = now;
    const kx = W / win;
    const top = 10, bottom = H - (P.axis ? 22 : 10);

    // vertical grid on absolute time, so it scrolls with the data
    const step = timeStep(win);
    ctx.strokeStyle = C.grid;
    ctx.lineWidth = 1;
    ctx.beginPath();
    for (let t = Math.ceil(t0 / step) * step; t <= t1; t += step) {
      const x = Math.round((t - t0) * kx) + 0.5;
      ctx.moveTo(x, 0);
      ctx.lineTo(x, H);
    }
    ctx.stroke();
    if (P.axis) {
      ctx.fillStyle = C.label;
      ctx.textAlign = 'center';
      // space the clock labels so they never touch, ~90 px apart at least
      const major = [1, 2, 5, 10, 15, 30, 60].find((m) => m >= step && m * kx >= 90) || 60;
      for (let t = Math.ceil(t0 / major) * major; t <= t1; t += major) {
        const x = (t - t0) * kx;
        if (x > 30 && x < W - 30) ctx.fillText(clock(t, false), x, H - 7);
      }
    }

    if (bus.view.markers) this.drawEvents(t0, t1, kx);

    const ch = bus.channels[P.sid];
    if (!ch || !ch.n) {
      ctx.fillStyle = C.stale;
      ctx.textAlign = 'center';
      ctx.fillText('waiting for data', W / 2, H / 2 + 3);
      return;
    }

    const filtered = !!ch.f;
    const series = filtered ? ch.f : ch.v;
    const shift = filtered ? ch.shift : 0;
    const i0 = Math.max(0, bus.lowerBound(ch.t, ch.n, t0 + shift) - 1);
    const i1 = ch.n;

    // y range: fit the visible data, grow instantly, shrink slowly so the axis doesn't twitch
    let lo = Infinity, hi = -Infinity;
    for (let i = i0; i < i1; i++) {
      const y = series[i];
      if (y < lo) lo = y;
      if (y > hi) hi = y;
    }
    const span = (P.range[1] - P.range[0]) || 1;
    // don't zoom in so far that sensor noise fills the whole row
    const minSpan = span * (ch.hp ? 0.004 : 0.03);
    if (hi - lo < minSpan) {
      const mid = (hi + lo) / 2;
      lo = mid - minSpan / 2;
      hi = mid + minSpan / 2;
    }
    const pad = (hi - lo) * 0.16;
    lo -= pad;
    hi += pad;
    if (this.yLo === null || this.fitVersion !== ch.version) {
      this.yLo = lo; this.yHi = hi; this.fitVersion = ch.version;
    } else if (!bus.paused) {
      this.yLo = lo < this.yLo ? lo : this.yLo + (lo - this.yLo) * 0.06;
      this.yHi = hi > this.yHi ? hi : this.yHi + (hi - this.yHi) * 0.06;
    }
    const yLo = this.yLo, yHi = this.yHi;
    const yOf = (v) => bottom - ((v - yLo) / (yHi - yLo)) * (bottom - top);

    // horizontal grid + y labels on the right
    const { ticks, step: yStep } = niceTicks(yLo, yHi, 3);
    const dec = Math.max(0, Math.min(3, -Math.floor(Math.log10(yStep))));
    ctx.strokeStyle = C.grid;
    ctx.beginPath();
    for (const v of ticks) {
      const y = Math.round(yOf(v)) + 0.5;
      ctx.moveTo(0, y);
      ctx.lineTo(W, y);
    }
    ctx.stroke();
    ctx.fillStyle = C.label;
    ctx.textAlign = 'right';
    for (const v of ticks) {
      const y = yOf(v);
      if (y > top + 6 && y < bottom - 2) ctx.fillText(v.toFixed(dec), W - 8, y - 4);
    }

    const warn = P.warn || [null, null], alarm = P.alarm || [null, null];
    if (!ch.hp && bus.view.limits) this.drawLimits(warn, alarm, yLo, yHi, yOf);

    const maxGap = 5 / ch.rate;
    if (filtered && !ch.hp) {
      ctx.strokeStyle = C.ghost;
      ctx.lineWidth = 1;
      ctx.stroke(this.path(ch.t, ch.v, i0, i1, 0, t0, kx, yOf, maxGap));
    }

    const trace = this.path(ch.t, series, i0, i1, shift, t0, kx, yOf, maxGap);
    ctx.lineJoin = 'round';
    ctx.strokeStyle = C.line;
    ctx.lineWidth = 1.35;
    ctx.stroke(trace);

    // anything past a warning limit gets redrawn yellow, past an alarm limit red
    if (!ch.hp) {
      ctx.lineWidth = 1.6;
      const band = (color, limit, above) => {
        if (limit === null || limit === undefined) return;
        if (above ? limit >= yHi : limit <= yLo) return;
        ctx.save();
        ctx.beginPath();
        if (above) ctx.rect(0, 0, W, yOf(limit)); else ctx.rect(0, yOf(limit), W, H);
        ctx.clip();
        ctx.strokeStyle = color;
        ctx.stroke(trace);
        ctx.restore();
      };
      band(C.warn, warn[1], true);
      band(C.warn, warn[0], false);
      band(C.alarm, alarm[1], true);
      band(C.alarm, alarm[0], false);
    }

    // leading edge
    const iLast = i1 - 1;
    const lastT = ch.t[iLast] - shift;
    const xLast = (lastT - t0) * kx, yLast = yOf(series[iLast]);
    const state = bus.states[P.sid] || 'ok';
    const stale = !bus.paused && now - ch.lastT > Math.max(0.75, 6 / ch.rate);
    if (stale) {
      // dotted hold line out to now, like a scope that lost its input
      ctx.strokeStyle = C.stale;
      ctx.setLineDash([2, 4]);
      ctx.beginPath();
      ctx.moveTo(xLast, yLast);
      ctx.lineTo(W, yLast);
      ctx.stroke();
      ctx.setLineDash([]);
    } else if (xLast <= W + 2) {
      ctx.fillStyle = STATE_COLOR[state] || C.line;
      ctx.beginPath();
      ctx.arc(xLast, yLast, 2.4, 0, Math.PI * 2);
      ctx.fill();
    }

    if (P.labels && bus.view.markers) this.drawEventLabels(t0, t1, kx);
    if (bus.hoverX !== null) this.drawCursor(ch, series, shift, t0, kx, yOf, top, bottom, P);
  }

  drawLimits(warn, alarm, yLo, yHi, yOf) {
    const { ctx, w: W } = this;
    const lines = [
      [warn[0], 'WARN', C.warn], [warn[1], 'WARN', C.warn],
      [alarm[0], 'ALARM', C.alarm], [alarm[1], 'ALARM', C.alarm],
    ];
    ctx.setLineDash([4, 4]);
    ctx.lineWidth = 1;
    ctx.textAlign = 'left';
    const shown = lines.filter(([v]) => v !== null && v !== undefined && v >= yLo && v <= yHi);
    ctx.globalAlpha = 0.7;
    for (const [v, , color] of shown) {
      const y = Math.round(yOf(v)) + 0.5;
      ctx.strokeStyle = color;
      ctx.beginPath();
      ctx.moveTo(0, y);
      ctx.lineTo(W, y);
      ctx.stroke();
    }
    // labels after all the lines so no line runs through a label
    const placed = [];   // [y, right edge] of labels already drawn, so close limits don't overprint
    for (const [v, name, color] of shown) {
      const y = Math.round(yOf(v)) + 0.5;
      const text = `${name} ${v}`;
      let x = 8;
      for (const [py, right] of placed) if (Math.abs(py - y) < 12) x = Math.max(x, right + 14);
      ctx.globalAlpha = 1;
      ctx.fillStyle = C.panel;
      ctx.fillRect(x - 3, y - 14, ctx.measureText(text).width + 6, 12);
      ctx.fillStyle = color;
      ctx.fillText(text, x, y - 4);
      placed.push([y, x + ctx.measureText(text).width]);
    }
    ctx.globalAlpha = 1;
    ctx.setLineDash([]);
  }

  // Limit crossings from any sensor show up on every trace, so you can see what else
  // was going on at that moment.
  drawEvents(t0, t1, kx) {
    const { ctx, h: H } = this;
    ctx.lineWidth = 1;
    ctx.setLineDash([3, 3]);
    for (const ev of this.bus.events) {
      if (ev.t < t0 || ev.t > t1 || ev.level === 'ok') continue;
      const x = Math.round((ev.t - t0) * kx) + 0.5;
      ctx.strokeStyle = ev.level === 'alarm' ? C.alarm : C.warn;
      ctx.globalAlpha = 0.75;
      ctx.beginPath();
      ctx.moveTo(x, 0);
      ctx.lineTo(x, H);
      ctx.stroke();
    }
    ctx.globalAlpha = 1;
    ctx.setLineDash([]);
  }

  // Labels only go on the top trace. Events that land close together share one label,
  // and it names the worst of them (a warn on the way up to an alarm shouldn't win).
  drawEventLabels(t0, t1, kx) {
    const ctx = this.ctx;
    const groups = [];
    for (const ev of this.bus.events) {
      if (ev.t < t0 || ev.t > t1 || ev.level === 'ok') continue;
      const x = Math.round((ev.t - t0) * kx) + 0.5;
      const rank = ev.level === 'alarm' ? 2 : 1;
      const last = groups[groups.length - 1];
      if (last && x - last.x < 110) {
        if (rank > last.rank) Object.assign(last, { rank, ev });
        continue;
      }
      groups.push({ x, rank, ev });
    }
    ctx.textAlign = 'left';
    for (const { x, ev } of groups) {
      const text = `${ev.tag} ${ev.level.toUpperCase()}`;
      const w = ctx.measureText(text).width + 8;
      const lx = Math.min(x + 4, this.w - w - 2);
      ctx.fillStyle = C.panel;
      ctx.fillRect(lx, 4, w, 14);
      ctx.fillStyle = ev.level === 'alarm' ? C.alarm : C.warn;
      ctx.fillText(text, lx + 4, 15);
    }
  }

  drawCursor(ch, series, shift, t0, kx, yOf, top, bottom, P) {
    const { ctx, w: W, h: H, bus } = this;
    const x = bus.hoverX * W;
    const t = t0 + x / kx;
    ctx.strokeStyle = C.blue;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(Math.round(x) + 0.5, 0);
    ctx.lineTo(Math.round(x) + 0.5, H);
    ctx.stroke();

    let i = bus.lowerBound(ch.t, ch.n, t + shift);
    if (i >= ch.n) i = ch.n - 1;
    if (i > 0 && Math.abs(ch.t[i - 1] - shift - t) < Math.abs(ch.t[i] - shift - t)) i--;
    if (Math.abs(ch.t[i] - shift - t) > 2 / ch.rate + 0.05) return;
    const v = series[i];
    const y = yOf(v);

    ctx.strokeStyle = C.blue;
    ctx.fillStyle = C.panel;
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(x, y, 3.5, 0, Math.PI * 2);
    ctx.fill();
    ctx.stroke();

    const text = `${v.toFixed(P.decimals)} ${P.units}`;
    const tw = ctx.measureText(text).width + 12;
    const bx = x + 8 + tw > W ? x - 8 - tw : x + 8;
    const by = Math.min(Math.max(top, y - 22), bottom - 16);
    ctx.fillStyle = C.blueDark;
    ctx.fillRect(bx, by, tw, 16);
    ctx.fillStyle = '#E3ECF9';
    ctx.textAlign = 'left';
    ctx.fillText(text, bx + 6, by + 11.5);

    if (P.axis) {
      const ts = clock(ch.t[i] - shift, true);
      const w2 = ctx.measureText(ts).width + 12;
      const cx = Math.min(Math.max(x - w2 / 2, 0), W - w2);
      ctx.fillStyle = C.blueDark;
      ctx.fillRect(cx, H - 18, w2, 16);
      ctx.fillStyle = '#E3ECF9';
      ctx.fillText(ts, cx + 6, H - 6.5);
    }
  }
}

export default {
  template: `<div class="sx-trace" @mousemove="move" @mouseleave="leave" @dblclick="$emit('open')"><canvas ref="canvas"></canvas></div>`,
  props: {
    sid: String,
    units: { type: String, default: '' },
    decimals: { type: Number, default: 1 },
    range: { type: Array, default: () => [0, 1] },
    warn: { type: Array, default: () => [null, null] },
    alarm: { type: Array, default: () => [null, null] },
    labels: { type: Boolean, default: false },
    axis: { type: Boolean, default: false },
  },
  mounted() {
    const view = new TraceView(this.$el, this.$refs.canvas, this.$props);
    this.view = view;
    this.resizer = new ResizeObserver(() => view.resize());
    this.resizer.observe(this.$el);
    // skip drawing rows that are scrolled out of view
    this.watcher = new IntersectionObserver(([e]) => { view.visible = e.isIntersecting; });
    this.watcher.observe(this.$el);
    view.resize();
    window.SpiritBus.views.add(view);
  },
  unmounted() {
    window.SpiritBus.views.delete(this.view);
    this.resizer.disconnect();
    this.watcher.disconnect();
  },
  methods: {
    move(e) {
      const r = this.$el.getBoundingClientRect();
      window.SpiritBus.hoverX = Math.min(1, Math.max(0, (e.clientX - r.left) / r.width));
    },
    leave() {
      window.SpiritBus.hoverX = null;
    },
  },
};
