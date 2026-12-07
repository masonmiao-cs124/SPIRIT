// Time window and pause controls, plus the door Python pushes data through.
// Python calls ingest() / setFilter() with run_method; everything else stays in the tab.

export default {
  template: `
    <div class="tb">
      <div class="seg" title="Time window (keys 1 to 4)">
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
    this.sync = () => {
      this.paused = this.bus.paused;
      if (this.win !== this.bus.window) {
        this.win = this.bus.window;
        this.$emit('window', this.win);
      }
    };
    this.bus.listeners.add(this.sync);
    this.timer = setInterval(() => {
      const d = new Date(this.bus.now() * 1000);
      const p = (x) => String(x).padStart(2, '0');
      this.clock = `${p(d.getHours())}:${p(d.getMinutes())}:${p(d.getSeconds())}`;
    }, 250);
  },
  unmounted() {
    this.bus.listeners.delete(this.sync);
    clearInterval(this.timer);
  },
  methods: {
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
