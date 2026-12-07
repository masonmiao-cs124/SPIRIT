// Simplified P&ID for the side panel. Same layout as the fluids P&ID: fuel on the left,
// GN2 actuation in the middle, oxidizer on the right, engine at the bottom. Filters,
// venturis and actuator boxes are left out to keep it readable at panel size.
//
// Lines take the colour of their system: green nominal (muted so problems stand out),
// yellow warning, red alarm. Feed and press lines animate while propellant flows.
// Click a line or tank to pick that system, click anywhere else to let go of it,
// click a sensor bubble to plot it (or unplot it if it's already up).
//
// Sensors are placed by the first part of their P&ID tag (PT9-OX-PROP -> PT9). If fluids
// moves things around, POS below is the only place to change.

const PIPES = {
  fu_prs: ['M220,212 V58 H72 V150'],
  ox_prs: ['M500,212 V58 H648 V150'],
  gn2_act: ['M360,196 V118 H290 V387', 'M360,118 H430 V387'],
  fu_prop: ['M72,280 V395 H336'],
  ox_prop: ['M648,280 V395 H384'],
};

const TANKS = [
  { sys: 'fu_prop', x: 46, y: 150, w: 52, h: 130, text: 'FUEL', tag: 'T5' },
  { sys: 'ox_prop', x: 622, y: 150, w: 52, h: 130, text: 'OX', tag: 'T4' },
  { sys: 'fu_prs', x: 202, y: 212, w: 36, h: 80, text: 'GN2', tag: 'T2' },
  { sys: 'gn2_act', x: 342, y: 196, w: 36, h: 80, text: 'GN2', tag: 'T3' },
  { sys: 'ox_prs', x: 482, y: 212, w: 36, h: 80, text: 'GN2', tag: 'T1' },
];

// [type, x, y, rotation, tag]
const VALVES = [
  ['pr', 220, 150, 90, 'PR2'], ['sv', 160, 58, 0, 'SV2'], ['cv', 112, 58, 180, 'CV2'],
  ['pr', 500, 150, 90, 'PR1'], ['sv', 560, 58, 0, 'SV1'], ['cv', 608, 58, 0, 'CV1'],
  ['pr', 360, 158, 90, 'PR4'],
  ['gv', 112, 395, 0, 'GV2'], ['bv', 290, 395, 0, 'BV4'],
  ['gv', 608, 395, 0, 'GV1'], ['bv', 430, 395, 0, 'BV3'],
];

const SYMBOLS = {
  sv: 'M-7,-5 L7,5 L7,-5 L-7,5 Z',
  bv: 'M-7,-5 L7,5 L7,-5 L-7,5 Z',
  gv: 'M-7,-5 L7,5 L7,-5 L-7,5 Z',
  pr: 'M-7,-5 L7,5 L7,-5 L-7,5 Z M0,0 V-10 M-4,-10 H4',
  cv: 'M-7,0 H-3 M-3,5 L3,-5 M3,0 H7 M3,-5 V5',
};

// bubble centre, where its stub meets the pipe (null = sits on the pipe), label side
const POS = {
  PT3: [188, 186, 220, 186, 'l'], PT4: [188, 110, 220, 110, 'l'],
  PT1: [532, 186, 500, 186, 'r'], PT2: [532, 110, 500, 110, 'r'],
  PT5: [392, 184, 360, 184, 'r'], PT6: [392, 136, 360, 136, 'r'],
  PT8: [30, 112, 72, 112, 't'], PT7: [690, 112, 648, 112, 't'],
  TC4: [22, 186, 46, 186, 'b'], TC3: [22, 250, 46, 250, 'b'],
  TC2: [698, 186, 674, 186, 'b'], TC1: [698, 250, 674, 250, 'b'],
  FM2: [190, 395, null, null, 't'], FM1: [530, 395, null, null, 't'],
  PT10: [140, 434, 140, 395, 'b'], TC6: [226, 434, 226, 395, 'b'], PT12: [258, 434, 258, 395, 'b'],
  PT9: [580, 434, 580, 395, 'b'], TC5: [494, 434, 494, 395, 'b'], PT11: [462, 434, 462, 395, 'b'],
  PT13: [360, 396, null, null, 't'], TC7: [408, 446, 389, 446, 'b'], LC1: [360, 482, 360, 456, 'r'],
};

const CAPTIONS = [
  ['fu_prs', 146, 46, 'middle', 'FUEL PRESS'], ['ox_prs', 574, 46, 'middle', 'OX PRESS'],
  ['gn2_act', 360, 106, 'middle', 'ACTUATION'], ['fu_prop', 84, 346, 'start', 'FUEL FEED'],
  ['ox_prop', 636, 346, 'end', 'OX FEED'], ['engine', 322, 476, 'end', 'ENGINE'],
];

const RANK = { ok: 0, stale: 1, latched: 2, warn: 3, alarm: 4 };
const COLOR = { ok: '#8cc79f', stale: 'rgba(236,232,223,0.35)', latched: '#e2bd6b', warn: '#e2bd6b', alarm: '#e27a66' };

export default {
  template: `
    <div class="pid" @click="$emit('select', null)">
      <svg viewBox="0 0 720 500" class="pid-svg">
        <text v-for="c in captions" :key="c[4]" class="pid-cap" :class="look(c[0])"
              :x="c[1]" :y="c[2]" :text-anchor="c[3]">{{ c[4] }}</text>

        <g v-for="(paths, sys) in pipes" :key="sys" class="pid-sys" :class="look(sys)" @click.stop="$emit('select', sys)">
          <title>{{ systems[sys] }}</title>
          <path v-for="d in paths" :d="d" class="pid-hit"/>
          <path v-for="d in paths" :d="d" class="pid-pipe" :style="{ stroke: sysColor(sys) }"/>
          <template v-if="flowing[sys]">
            <path v-for="d in paths" :d="d" class="pid-flow"/>
          </template>
        </g>

        <g v-for="t in tanks" :key="t.tag" class="pid-tank" :class="look(t.sys)" @click.stop="$emit('select', t.sys)">
          <title>{{ t.tag }} · {{ systems[t.sys] }}</title>
          <rect :x="t.x" :y="t.y" :width="t.w" :height="t.h" :rx="t.w / 2" :style="{ stroke: sysColor(t.sys) }"/>
          <text :x="t.x + t.w / 2" :y="t.y + t.h / 2 + 4" text-anchor="middle">{{ t.text }}</text>
        </g>

        <g class="pid-engine" :class="look('engine')" @click.stop="$emit('select', 'engine')">
          <title>Engine</title>
          <rect x="336" y="368" width="48" height="54" rx="4" :style="{ stroke: sysColor('engine') }"/>
          <path d="M342,422 L378,422 L390,454 L330,454 Z" :style="{ stroke: sysColor('engine') }"/>
        </g>

        <g v-for="v in valves" :key="v[4]" class="pid-valve" :class="'pid-' + v[0]"
           :transform="'translate(' + v[1] + ',' + v[2] + ') rotate(' + v[3] + ')'">
          <title>{{ v[4] }}</title>
          <path :d="symbols[v[0]]"/>
          <circle v-if="v[0] === 'bv'" r="2.4"/>
          <circle v-if="v[0] === 'gv'" r="2.8" class="solid"/>
        </g>

        <g v-for="s in placed" :key="s.sid" class="pid-sensor"
           :class="[look(s.system), { plotted: plotted.includes(s.sid), 'is-hover': hover === s.sid }]"
           :data-sid="s.sid" @click.stop="$emit('sensor', s.sid)">
          <title>{{ s.tag }} · {{ s.label }} · click to {{ plotted.includes(s.sid) ? 'remove the plot' : 'plot' }}</title>
          <line v-if="s.ax !== null" :x1="s.ax" :y1="s.ay" :x2="s.x" :y2="s.y" class="pid-stub"/>
          <circle v-if="hover === s.sid" :cx="s.x" :cy="s.y" r="15" class="pid-halo"/>
          <circle :cx="s.x" :cy="s.y" r="9.5" class="pid-dot" :style="{ stroke: stateColor(s.sid) }"/>
          <text :x="s.x" :y="s.y + 3.5" text-anchor="middle" class="pid-letter">{{ s.letter }}</text>
          <text :x="s.lx" :y="s.ly" :text-anchor="s.anchor" class="pid-tag">{{ s.short }}</text>
        </g>
      </svg>
      <div class="pid-legend">
        <span><i class="ok"></i>Nominal</span>
        <span><i class="warn"></i>Potential failure</span>
        <span><i class="bad"></i>Failure</span>
        <span><i class="flow"></i>Flowing</span>
      </div>
    </div>`,
  props: {
    sensors: { type: Array, default: () => [] },
    systems: { type: Object, default: () => ({}) },
    selected: { type: String, default: null },
    plotted: { type: Array, default: () => [] },
  },
  data() {
    return {
      pipes: PIPES, tanks: TANKS, valves: VALVES, symbols: SYMBOLS, captions: CAPTIONS,
      states: {}, latest: {}, hover: null,
    };
  },
  computed: {
    placed() {
      const out = [];
      for (const s of this.sensors) {
        const short = s.tag.split('-')[0];
        const p = POS[short];
        if (!p) continue;
        const [x, y, ax, ay, side] = p;
        const lab = { l: [x - 14, y + 4, 'end'], r: [x + 14, y + 4, 'start'], t: [x, y - 15, 'middle'], b: [x, y + 24, 'middle'] }[side];
        out.push({ ...s, short, x, y, ax, ay, lx: lab[0], ly: lab[1], anchor: lab[2], letter: short[0] });
      }
      return out;
    },
    bySystem() {
      const m = {};
      for (const s of this.sensors) (m[s.system] = m[s.system] || []).push(s.sid);
      return m;
    },
    flowing() {
      // feed lines run while the flow meters read something; press lines refill the tanks at the same time
      const fm = (tag) => {
        const s = this.sensors.find((x) => x.tag.startsWith(tag + '-'));
        return s ? (this.latest[s.sid] || 0) > 0.5 : false;
      };
      const act = this.sensors.find((x) => x.tag.startsWith('PT6-'));
      const ox = fm('FM1'), fu = fm('FM2');
      return { ox_prop: ox, ox_prs: ox, fu_prop: fu, fu_prs: fu, gn2_act: act ? (this.latest[act.sid] || 999) < 114 : false };
    },
  },
  mounted() {
    this.onHover = (sid) => { this.hover = sid; };
    window.SpiritBus.hoverListeners.add(this.onHover);
    this.timer = setInterval(() => {
      const bus = window.SpiritBus;
      this.states = { ...bus.states };
      this.latest = { ...bus.latest };
    }, 250);
  },
  unmounted() {
    window.SpiritBus.hoverListeners.delete(this.onHover);
    clearInterval(this.timer);
  },
  methods: {
    sysState(sys) {
      let worst = 'ok';
      for (const sid of this.bySystem[sys] || []) {
        const st = this.states[sid] || 'ok';
        if (RANK[st] > RANK[worst]) worst = st;
      }
      return worst;
    },
    sysColor(sys) {
      return COLOR[this.sysState(sys)];
    },
    stateColor(sid) {
      return COLOR[this.states[sid] || 'ok'];
    },
    // dimmed when another system is picked, brighter when this one is or when it has a problem
    look(sys) {
      const cls = ['is-' + this.sysState(sys)];
      if (this.selected) cls.push(this.selected === sys ? 'is-sel' : 'is-dim');
      return cls;
    },
  },
};
