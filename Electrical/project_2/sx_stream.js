// Time window and pause controls, plus the door Python pushes data through.
// Python calls ingest() / setFilter() with run_method; everything else stays in the tab.

export default {
  template: `
    <div class="tb">
      <div class="seg" ref="seg" title="Time window (keys 1 to 4)">
        <i class="seg-pill" ref="pill"></i>
        <button v-for="w in windows" :key="w" :class="{ on: w === win }" @click="setWindow(w)">{{ w }}s</button>
      </div>
      <button class="btn" :class="{ 'is-held': paused }" @click="toggle"
              title="Freeze the plots (Space). Data keeps recording.">{{ paused ? 'Resume' : 'Pause' }}</button>
      <span class="clock" :class="{ 'is-held': paused }">{{ clock }}</span>
    </div>`,
  data() {
    return { paused: false, win: 10, clock: '--:--:--', windows: [5, 10, 30, 60] };
  },
  mounted() {
    this.bus = window.SpiritBus;
    this.win = this.bus.window;
    this.sync = () => {
      this.paused = this.bus.paused;
      if (this.win !== this.bus.window) {
        this.win = this.bus.window;
        this.$emit('window', this.win);
        this.$nextTick(() => this.movePill(true));
      }
    };
    this.bus.listeners.add(this.sync);
    this.timer = setInterval(() => {
      const d = new Date(this.bus.now() * 1000);
      const p = (x) => String(x).padStart(2, '0');
      this.clock = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    }, 250);
    // the pill has to wait for the fonts, they change how wide the buttons are
    this.resizer = new ResizeObserver(() => this.movePill(false));
    this.resizer.observe(this.$refs.seg);
    document.fonts.ready.then(() => this.movePill(false));
  },
  unmounted() {
    this.bus.listeners.delete(this.sync);
    this.resizer.disconnect();
    clearInterval(this.timer);
  },
  methods: {
    // slide the highlight under the active button, with a little squash so it feels like a bubble
    movePill(animate) {
      const pill = this.$refs.pill;
      const btn = this.$refs.seg.querySelectorAll('button')[this.windows.indexOf(this.win)];
      if (!pill || !btn) return;
      pill.style.translate = `${btn.offsetLeft}px 0`;
      pill.style.width = `${btn.offsetWidth}px`;
      if (animate) {
        pill.classList.remove('pop');
        void pill.offsetWidth;
        pill.classList.add('pop');
      }
    },
    ingest(msg) {
      this.bus.ingest(msg);
    },
    setFilter(sid, rate, stages) {
      this.bus.setFilter(sid, rate, stages);
    },
    toggle() {
      this.bus.togglePause();
    },
    setWindow(w) {
      this.bus.setWindow(w);
    },
  },
};
