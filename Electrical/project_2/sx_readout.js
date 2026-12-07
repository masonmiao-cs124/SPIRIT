// The big number for one sensor plus a bar showing where it sits in its range.
// Repaints 10x a second, which is about as fast as a person can read a changing number.

const STATE_TEXT = { ok: 'Nominal', warn: 'Warning', alarm: 'Alarm', latched: 'Check', stale: 'No data' };

export default {
  template: `
    <div class="ro" :class="['is-' + state, { 'ro-lg': big }]" @click="$emit('open')" title="Open details">
      <div class="ro-head"><span class="ro-tag">{{ tag }}</span></div>
      <div class="ro-sub">
        <span class="ro-desc">{{ desc }}</span>
        <span class="ro-state"><i></i>{{ stateText }}</span>
      </div>
      <div class="ro-val"><span class="ro-num">{{ text }}</span><span class="ro-unit">{{ units }}</span></div>
      <div class="ro-bar">
        <span v-for="z in zones" :key="z.key" :class="z.cls" :style="{ left: z.a + '%', width: (z.b - z.a) + '%' }"></span>
        <b v-if="pos !== null" :style="{ left: pos + '%' }"></b>
      </div>
    </div>`,
  props: {
    sid: String,
    tag: String,
    desc: { type: String, default: '' },
    units: { type: String, default: '' },
    decimals: { type: Number, default: 1 },
    range: { type: Array, default: () => [0, 1] },
    warn: { type: Array, default: () => [null, null] },
    alarm: { type: Array, default: () => [null, null] },
    big: { type: Boolean, default: false },
  },
  data() {
    return { text: '—', state: 'ok', pos: null };
  },
  computed: {
    stateText() {
      return STATE_TEXT[this.state] || this.state;
    },
    // warn and alarm bands on the bar, as percentages
    zones() {
      const [lo, hi] = this.range;
      const pct = (v) => Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
      const [wl, wh] = this.warn || [null, null];
      const [al, ah] = this.alarm || [null, null];
      const out = [];
      if (wh !== null) out.push({ key: 'wh', cls: 'w', a: pct(wh), b: ah !== null ? pct(ah) : 100 });
      if (ah !== null) out.push({ key: 'ah', cls: 'a', a: pct(ah), b: 100 });
      if (wl !== null) out.push({ key: 'wl', cls: 'w', a: al !== null ? pct(al) : 0, b: pct(wl) });
      if (al !== null) out.push({ key: 'al', cls: 'a', a: 0, b: pct(al) });
      return out;
    },
  },
  mounted() {
    this.tick();
    this.timer = setInterval(() => this.tick(), 100);
  },
  unmounted() {
    clearInterval(this.timer);
  },
  methods: {
    tick() {
      const bus = window.SpiritBus;
      const ch = bus.channels[this.sid];
      const state = bus.states[this.sid] || (ch ? 'ok' : 'stale');
      if (state !== this.state) this.state = state;
      const v = ch ? ch.mean(0.1) : null;
      let text = v === null ? '—' : v.toFixed(this.decimals);
      if (/^-0\.?0*$/.test(text)) text = text.slice(1);
      if (text !== this.text) this.text = text;
      const [lo, hi] = this.range;
      this.pos = v === null ? null : Math.max(0, Math.min(100, ((v - lo) / (hi - lo)) * 100));
    },
  },
};
