// Shared data store and draw loop for the sensor screen. Loaded once per tab as a plain script.
//
// Python pushes new samples ~30 times a second through the stream element (sx_stream.js).
// Every trace and readout reads from here, so a sensor's data only crosses the socket once
// no matter how many places show it. One requestAnimationFrame loop draws every trace.
(function () {
  const KEEP_S = 65;              // a little more than the longest window
  const WINDOWS = [5, 10, 30, 60];

  function decode(b64) {
    const bin = atob(b64);
    const bytes = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
    return new Float32Array(bytes.buffer);
  }

  // first index i in [0, n) with arr[i] >= x
  function lowerBound(arr, n, x) {
    let lo = 0, hi = n;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (arr[mid] < x) lo = mid + 1; else hi = mid;
    }
    return lo;
  }

  // Samples live in a flat array twice the size we need. When it fills up we slide the
  // newest half to the front, so data is always contiguous and drawing never wraps.
  class Channel {
    constructor(rate) {
      this.rate = rate;
      this.cap = Math.ceil(rate * KEEP_S) + 64;
      this.t = new Float64Array(this.cap * 2);
      this.v = new Float32Array(this.cap * 2);
      this.f = null;        // filtered copy, same indexing as v
      this.n = 0;
      this.stages = [];
      this.shift = 0;       // FIR delay in seconds, the trace gets drawn this much earlier
      this.hp = false;      // high pass removes DC, so raw and filtered can't share an axis
      this.version = 0;     // bumps on filter change so traces re-fit their y axis
    }

    get lastT() { return this.n ? this.t[this.n - 1] : -Infinity; }

    push(t0, dt, vals) {
      // backfill can overlap what we already have, skip the repeats
      let skip = 0;
      const last = this.lastT;
      while (skip < vals.length && t0 + skip * dt <= last + dt * 0.5) skip++;
      let m = vals.length - skip;
      if (m <= 0) return;
      if (m > this.cap) { skip += m - this.cap; m = this.cap; }
      if (this.n + m > this.t.length) this.compact(m);
      const n = this.n;
      for (let i = 0; i < m; i++) {
        this.t[n + i] = t0 + (skip + i) * dt;
        this.v[n + i] = vals[skip + i];
      }
      this.n += m;
      if (this.f) this.runFilter(n);
    }

    compact(incoming) {
      const keep = Math.max(0, Math.min(this.n, this.cap, this.t.length - incoming));
      const from = this.n - keep;
      this.t.copyWithin(0, from, this.n);
      this.v.copyWithin(0, from, this.n);
      if (this.f) this.f.copyWithin(0, from, this.n);
      this.n = keep;
    }

    setFilter(stages) {
      this.stages = stages.map((s) => s.kind === 'sos'
        ? { kind: 'sos', sos: s.sos, z: s.sos.map(() => [0, 0]) }
        : { kind: 'fir', taps: Float64Array.from(s.taps), hist: new Float64Array(s.taps.length), pos: 0 });
      this.shift = stages.reduce((sum, s) => sum + (s.delay || 0), 0);
      this.hp = stages.some((s) => s.kind === 'sos' && !s.dc);
      this.version++;
      if (!this.stages.length) { this.f = null; return; }
      this.f = new Float32Array(this.t.length);
      this.settle(this.n ? this.v[0] : 0);
      this.runFilter(0);
    }

    // Start every stage as if it had been fed the first sample forever. Without this the
    // trace swoops up from zero every time a filter is switched on.
    settle(x) {
      for (const st of this.stages) {
        if (st.kind === 'sos') {
          for (let k = 0; k < st.sos.length; k++) {
            const [b0, b1, b2, , a1, a2] = st.sos[k];
            const y = x * (b0 + b1 + b2) / (1 + a1 + a2);
            const z2 = b2 * x - a2 * y;
            st.z[k][0] = b1 * x - a1 * y + z2;
            st.z[k][1] = z2;
            x = y;
          }
        } else {
          st.hist.fill(x);
          st.pos = 0;
          let gain = 0;
          for (let k = 0; k < st.taps.length; k++) gain += st.taps[k];
          x *= gain;
        }
      }
    }

    runFilter(from) {
      const v = this.v, f = this.f, stages = this.stages, n = this.n;
      for (let i = from; i < n; i++) {
        let x = v[i];
        for (let s = 0; s < stages.length; s++) {
          const st = stages[s];
          if (st.kind === 'sos') {
            // biquads, transposed direct form II
            for (let k = 0; k < st.sos.length; k++) {
              const c = st.sos[k], z = st.z[k];
              const y = c[0] * x + z[0];
              z[0] = c[1] * x - c[4] * y + z[1];
              z[1] = c[2] * x - c[5] * y;
              x = y;
            }
          } else {
            const h = st.hist, taps = st.taps, len = taps.length;
            st.pos = st.pos + 1 === len ? 0 : st.pos + 1;
            h[st.pos] = x;
            let acc = 0, j = st.pos;
            for (let k = 0; k < len; k++) {
              acc += taps[k] * h[j];
              j = j === 0 ? len - 1 : j - 1;
            }
            x = acc;
          }
        }
        f[i] = x;
      }
    }

    // mean of the raw data over the last `seconds`, what the big readout shows
    mean(seconds) {
      if (!this.n) return null;
      const i0 = lowerBound(this.t, this.n, this.lastT - seconds);
      let sum = 0;
      for (let i = i0; i < this.n; i++) sum += this.v[i];
      return sum / (this.n - i0);
    }
  }

  const bus = {
    channels: {},
    states: {},
    latest: {},         // every sensor's latest value, ~5x a second, for chips and the P&ID
    events: [],
    views: new Set(),
    listeners: new Set(),
    window: 10,
    viewWindow: 10,     // what the plots actually draw, eases toward window so switching zooms smoothly
    paused: false,
    pausedAt: 0,
    hoverX: null,       // 0..1 across the plot width, shared so every trace lines up
    offset: null,       // server clock minus browser clock
    delay: 0.06,        // draw this far behind "now" so the leading edge is always filled
    lag: 0,
    fps: 0,
    lowerBound,
    WINDOWS,

    channel(sid, rate) {
      return this.channels[sid] || (this.channels[sid] = new Channel(rate));
    },

    ingest(msg) {
      const clientNow = performance.now() / 1000;
      const sample = msg.t - clientNow;
      // the smallest network delay gives the best clock estimate; decay slowly to follow drift
      this.offset = this.offset === null ? sample : Math.max(sample, this.offset - 0.0005);

      let lag = 0;
      for (const sid in msg.ch) {
        for (const [t0, dt, b64] of msg.ch[sid]) {
          const vals = decode(b64);
          const ch = this.channel(sid, 1 / dt);
          ch.push(t0, dt, vals);
          // only the fast channels set the draw delay, a 10 Hz thermocouple is always "late"
          if (ch.rate >= 50) lag = Math.max(lag, msg.t - ch.lastT);
        }
      }
      if (lag) {
        this.lag = Math.max(lag, this.lag * 0.97);
        this.delay = Math.min(0.5, Math.max(0.03, this.lag + 0.012));
      }
      if (msg.st) Object.assign(this.states, msg.st);
      if (msg.lv) Object.assign(this.latest, msg.lv);
      if (msg.ev) {
        this.events.push(...msg.ev);
        const cutoff = msg.t - KEEP_S;
        while (this.events.length && (this.events.length > 300 || this.events[0].t < cutoff)) this.events.shift();
      }
    },

    setFilter(sid, rate, stages) {
      this.channel(sid, rate).setFilter(stages);
    },

    now() {
      if (this.paused) return this.pausedAt;
      return performance.now() / 1000 + (this.offset || 0) - this.delay;
    },

    setWindow(w) {
      this.window = w;
      this.notify();
    },

    togglePause() {
      if (!this.paused) this.pausedAt = this.now();
      this.paused = !this.paused;
      this.notify();
    },

    notify() {
      this.listeners.forEach((fn) => fn());
    },
  };

  let frames = 0, fpsStart = performance.now(), lastTs = performance.now();
  const calm = window.matchMedia && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  function frame(ts) {
    frames++;
    const dt = Math.min(0.1, (ts - lastTs) / 1000);
    lastTs = ts;
    const gap = bus.window - bus.viewWindow;
    bus.viewWindow = calm || Math.abs(gap) < 0.01 ? bus.window : bus.viewWindow + gap * Math.min(1, dt * 11);
    if (ts - fpsStart > 500) {
      bus.fps = (frames * 1000) / (ts - fpsStart);
      frames = 0;
      fpsStart = ts;
    }
    const now = bus.now();
    bus.views.forEach((v) => { if (v.visible) v.draw(now); });
    requestAnimationFrame(frame);
  }
  requestAnimationFrame(frame);

  // space = pause, 1-4 = window size
  window.addEventListener('keydown', (e) => {
    if (e.target.closest && e.target.closest('input, textarea, [contenteditable]')) return;
    if (e.code === 'Space') {
      e.preventDefault();
      bus.togglePause();
    }
    const i = ['Digit1', 'Digit2', 'Digit3', 'Digit4'].indexOf(e.code);
    if (i >= 0) bus.setWindow(WINDOWS[i]);
  });

  // ---- hover highlight: point at a sensor anywhere (chip, plot, P&ID bubble, reading)
  // and every other place it shows up lights up too. Elements opt in with data-sid.

  bus.hoverSid = null;
  bus.hoverListeners = new Set();
  bus.setHover = function (sid) {
    if (sid === this.hoverSid) return;
    if (this.hoverSid) {
      document.querySelectorAll(`[data-sid="${this.hoverSid}"]`).forEach((el) => el.classList.remove('sx-hl'));
    }
    this.hoverSid = sid;
    if (sid) document.querySelectorAll(`[data-sid="${sid}"]`).forEach((el) => el.classList.add('sx-hl'));
    this.hoverListeners.forEach((fn) => fn(sid));
  };
  document.addEventListener('mouseover', (e) => {
    const el = e.target.closest && e.target.closest('[data-sid]');
    bus.setHover(el ? el.dataset.sid : null);
  });

  // ---- view settings: what's shown, how wide the side panel is. Saved per browser.

  const VIEW = {
    systems: true, pid: true, log: true, controls: true,
    limits: true, markers: true, compact: false,
  };
  const store = {
    get(key) { try { return JSON.parse(localStorage.getItem(key)); } catch (e) { return null; } },
    set(key, v) { try { localStorage.setItem(key, JSON.stringify(v)); } catch (e) { /* private window */ } },
  };
  Object.assign(VIEW, store.get('spirit.view') || {});
  bus.view = VIEW;

  // each setting that's on becomes a class on <html>, the css hides whatever is off
  function applyView() {
    for (const k in VIEW) document.documentElement.classList.toggle('sx-v-' + k, !!VIEW[k]);
  }
  applyView();

  window.SpiritView = {
    toggle(k) {
      VIEW[k] = !VIEW[k];
      store.set('spirit.view', VIEW);
      applyView();
    },
  };

  // side panel width, dragged from the handle on its left edge
  const savedWidth = store.get('spirit.pidw');
  if (savedWidth) document.documentElement.style.setProperty('--pid-w', savedWidth + 'px');

  document.addEventListener('pointerdown', (e) => {
    const handle = e.target.closest && e.target.closest('.sx-resize');
    if (!handle) return;
    e.preventDefault();
    const root = document.documentElement;
    root.classList.add('sx-resizing');
    const move = (ev) => {
      const w = Math.round(Math.min(window.innerWidth * 0.62, Math.max(320, window.innerWidth - ev.clientX)));
      root.style.setProperty('--pid-w', w + 'px');
      store.set('spirit.pidw', w);
    };
    const up = () => {
      root.classList.remove('sx-resizing');
      window.removeEventListener('pointermove', move);
      window.removeEventListener('pointerup', up);
    };
    window.addEventListener('pointermove', move);
    window.addEventListener('pointerup', up);
  });
  document.addEventListener('dblclick', (e) => {
    if (!(e.target.closest && e.target.closest('.sx-resize'))) return;
    document.documentElement.style.removeProperty('--pid-w');
    store.set('spirit.pidw', null);
  });

  window.SpiritBus = bus;
})();
