// Small live number for the sensor chips. Python sends every sensor's latest value 5x a second.

export default {
  template: `<span class="lv">{{ text }}</span>`,
  props: {
    sid: String,
    decimals: { type: Number, default: 1 },
  },
  data() {
    return { text: '—' };
  },
  mounted() {
    this.timer = setInterval(() => {
      const v = window.SpiritBus.latest[this.sid];
      let text = v === undefined || v === null ? '—' : v.toFixed(this.decimals);
      if (/^-0\.?0*$/.test(text)) text = text.slice(1);
      if (text !== this.text) this.text = text;
    }, 200);
  },
  unmounted() {
    clearInterval(this.timer);
  },
};
