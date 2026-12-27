'use strict';
// Runs the original CatCursor JS on Node/V8 and streams Canvas 2D commands
// as one compact JSON array per frame to the Python/QPainter host.
const fs = require('fs');
const path = require('path');
const readline = require('readline');
const vm = require('vm');

const DIR = __dirname;
// Polygons ("p" commands) are by far the most expensive thing to rebuild on the
// Qt side (~2 ms/frame of Python point building), yet most of them repeat
// verbatim from frame to frame (rigid fur stamps drawn under a translate).
// Payloads are deduplicated by a 32-bit hash of their 0.1-px integer coords:
//   * first time a payload is seen:  ['p', close, id, ...coords] (odd length)
//   * afterwards:                    ['p', close, id]
// The id table is a bounded LRU (POLY_SLOT_MAX slots); an evicted id is reused
// by the next new payload (sent inline again).  To keep the hit path cheap in
// V8, the LRU order is refreshed lazily (at most once per POLY_REFRESH_MS per
// slot), which still keeps recurring shapes younger than one-shot ones.
const POLY_SLOT_MAX = 8192;
const POLY_MAX_COORDS = 192;          // 96 points; longer polygons just skip the cache
const POLY_REFRESH_MS = 250;
const polySlots = new Map();          // hash -> slot id (LRU order, oldest first)
const polyPool = new Int32Array(POLY_SLOT_MAX * POLY_MAX_COORDS);  // slot -> 0.1-px ints
const polyLen = new Uint16Array(POLY_SLOT_MAX);   // stored coord count per slot (0 = empty)
const polyUsed = new Float64Array(POLY_SLOT_MAX); // slot id -> last refresh time (ms)
let nextPolyId = 0;
let cmds = [];
const r = v => Math.round(v * 10) / 10;

function makeCanvas() {
  const st = {
    fillStyle: '#000', strokeStyle: '#000', globalAlpha: 1,
    lineWidth: 1, lineCap: 'butt', lineJoin: 'miter', miterLimit: 10
  };
  const stack = [];
  let poly = [];
  function flushPoly(close) {
    const n = poly.length;
    if (n >= 4) {
      const cf = close ? 1 : 0;
      // FNV-1a over the 0.1-px integer coordinates (cheaper than building a key string)
      let h = 2166136261;
      for (let i = 0; i < n; i++) h = Math.imul(h ^ Math.round(poly[i] * 10), 16777619);
      let id = polySlots.get(h);
      if (id !== undefined) {
        let ok = polyLen[id] === n;
        if (ok) {
          const base = id * POLY_MAX_COORDS;
          for (let i = 0; i < n; i++) {
            if (polyPool[base + i] !== Math.round(poly[i] * 10)) { ok = false; break; }
          }
        }
        if (ok) {
          if (currentNow - polyUsed[id] > POLY_REFRESH_MS) {
            polyUsed[id] = currentNow;
            polySlots.delete(h);
            polySlots.set(h, id);
          }
          cmds.push(['p', cf, id]);
          poly = [];
          return;
        }
        // hash collision with a different payload: send inline, leave the cache alone
        cmds.push(['p', cf, ...poly]);
        poly = [];
        return;
      }
      if (n > POLY_MAX_COORDS) {
        cmds.push(['p', cf, ...poly]);
        poly = [];
        return;
      }
      if (nextPolyId < POLY_SLOT_MAX) {
        id = nextPolyId++;
      } else {
        const oldestH = polySlots.keys().next().value;
        id = polySlots.get(oldestH);
        polySlots.delete(oldestH);
      }
      const base = id * POLY_MAX_COORDS;
      for (let i = 0; i < n; i++) polyPool[base + i] = Math.round(poly[i] * 10);
      polyLen[id] = n;
      polyUsed[id] = currentNow;
      polySlots.set(h, id);
      cmds.push(['p', cf, id, ...poly]);
    } else if (n === 2) {
      cmds.push(['m', poly[0], poly[1]]);
    }
    poly = [];
  }
  const c = {
    save() { flushPoly(0); stack.push(Object.assign({}, st)); cmds.push(['S']); },
    restore() { flushPoly(0); Object.assign(st, stack.pop() || st); cmds.push(['R']); },
    beginPath() { flushPoly(0); cmds.push(['B']); },
    closePath() { flushPoly(1); },
    moveTo(x, y) { flushPoly(0); poly = [r(x), r(y)]; },
    lineTo(x, y) { poly.push(r(x), r(y)); },
    quadraticCurveTo(a, b, x, y) {
      flushPoly(0);
      // merge runs of consecutive quads into one command: ['q', a,b,x,y, a,b,x,y, ...]
      const last = cmds.length ? cmds[cmds.length - 1] : null;
      if (last !== null && last[0] === 'q') {
        last.push(r(a), r(b), r(x), r(y));
      } else {
        cmds.push(['q', r(a), r(b), r(x), r(y)]);
      }
    },
    bezierCurveTo(a, b, c2, d, x, y) {
      flushPoly(0); cmds.push(['b', r(a), r(b), r(c2), r(d), r(x), r(y)]);
    },
    arc(x, y, rad, a0, a1, ccw) {
      flushPoly(0); cmds.push(['a', r(x), r(y), r(rad), r(a0), r(a1), !!ccw]);
    },
    ellipse(x, y, rx, ry, rot, a0, a1, ccw) {
      flushPoly(0);
      cmds.push(['e', r(x), r(y), r(rx), r(ry), r(rot), r(a0), r(a1), !!ccw]);
    },
    rect(x, y, w, h) { flushPoly(0); cmds.push(['g', r(x), r(y), r(w), r(h)]); },
    translate(x, y) { flushPoly(0); cmds.push(['t', r(x), r(y)]); },
    rotate(a) { flushPoly(0); cmds.push(['r', r(a)]); },
    scale(x, y) { flushPoly(0); cmds.push(['z', r(x), r(y)]); },
    transform(a, b, c, d, e, f) { flushPoly(0); cmds.push(['x', r(a), r(b), r(c), r(d), r(e), r(f)]); },
    setTransform(a, b, c, d, e, f) { flushPoly(0); cmds.push(['X', r(a), r(b), r(c), r(d), r(e), r(f)]); },
    resetTransform() { flushPoly(0); cmds.push(['Y']); },
    fill(rule) { flushPoly(0); cmds.push(['f', st.fillStyle, st.globalAlpha, rule || 'nonzero']); },
    stroke() {
      flushPoly(0);
      cmds.push(['k', st.strokeStyle, st.globalAlpha, st.lineWidth, st.lineCap, st.lineJoin]);
    },
    clip(rule) { flushPoly(0); cmds.push(['P', rule || 'nonzero']); },
    clearRect() {},
    fillRect(x, y, w, h) { this.beginPath(); this.rect(x, y, w, h); this.fill(); },
    strokeRect(x, y, w, h) { this.beginPath(); this.rect(x, y, w, h); this.stroke(); },
    setLineDash() {}
  };
  for (const k of Object.keys(st)) {
    Object.defineProperty(c, k, { get: () => st[k], set: v => { st[k] = v; } });
  }
  return c;
}

const ctx = makeCanvas();
const brush = makeCanvas();
global.__nativeCtx = 'ctx';
global.__nativeBrush = 'brush';
global.__createCanvas = which => (which === 'brush' ? brush : ctx);

let currentNow = 0;
global.performance = { now: () => currentNow };
global.innerWidth = 1920;
global.innerHeight = 1080;
global.devicePixelRatio = 1;
global.window = global;
global.console = { log() {}, warn() {}, error: (...a) => process.stderr.write(a.join(' ') + '\n') };
global.webkit = { messageHandlers: { status: { postMessage: m => process.stdout.write('STATUS ' + m + '\n') } } };

for (const file of ['cat.js', 'coats.js', 'yarn.js', 'smooth.js', 'driver.js']) {
  vm.runInThisContext(fs.readFileSync(path.join(DIR, file), 'utf8'), { filename: file });
}

const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity });
rl.on('line', line => {
  const parts = line.split(' ');
  const op = parts[0];
  try {
    if (op === 'v') {
      global.innerWidth = +parts[1];
      global.innerHeight = +parts[2];
    } else if (op === 'b') {
      if (typeof cat !== 'undefined' && cat) cat.setBounds(+parts[1], +parts[2]);
    } else if (op === 'i') {
      input(+parts[1], +parts[2], parts[3], +parts[4],
            parts[5] === '-' ? '' : (parts[5] || ''), +(parts[6] || 0), +(parts[7] || 0));
    } else if (op === 'p') {
      window.setSmoothPreset(parts[1]);
    } else if (op === 'nap') {
      startNap(+parts[1], +parts[2]);
    } else if (op === 'napend') {
      endNap();
    } else if (op === 'napgrab') {
      napGrab();
    } else if (op === 'naprelease') {
      napRelease();
    } else if (op === 'napmove') {
      napMove(+parts[1], +parts[2]);
    } else if (op === 'stop') {
      stopCat();
    } else if (op === 's') {
      const info = vm.runInThisContext(`(function () {
        const c = (typeof cat !== 'undefined') ? cat : null;
        const p = window.__lastPose;
        return JSON.stringify({
          gait: c ? c._.gait : null,
          state: p && p.state ? p.state : (c ? c._.state : null),
          speed: c ? +c._.speed.toFixed(1) : null,
          pose: p && p.pose ? p.pose.name : null,
          rootYaw: p && p.pose ? +p.pose.root.yaw.toFixed(3) : null,
          ritual: (typeof window !== 'undefined' && window.__ritual) ? window.__ritual : null,
          nap: (typeof window !== 'undefined' && window.__nap) ? window.__nap : null,
          yarnRun: (typeof window !== 'undefined' && window.__yarnRun) ? window.__yarnRun : null,
          x: p ? +p.x.toFixed(1) : null,
          y: p ? +p.y.toFixed(1) : null,
          held: (typeof held !== 'undefined') ? held : null,
          yarn: (typeof yarn !== 'undefined') ? !!yarn : null,
          grip: p && p.grip ? +(+p.grip.g).toFixed(2) : null,
          action: window.__lastAction || null,
          hotspot: p && p.hotspot ? [+p.hotspot.x.toFixed(1), +p.hotspot.y.toFixed(1)] : null,
          yarnPos: (typeof yarn !== 'undefined' && yarn)
            ? { x: +yarn.b.x.toFixed(1), z: +yarn.b.z.toFixed(1),
                tail: yarn.b.tail.map(t => [+t.x.toFixed(1), +t.z.toFixed(1)]) }
            : null
        });
      })()`);
      process.stdout.write('STATE ' + info + '\n');
    } else if (op === 'bench') {
      // dev diagnostic: how long tick() + JSON.stringify() take inside V8
      const N = +(parts[1] || 100);
      let tTick = 0n, tStr = 0n, bytes = 0;
      for (let k = 0; k < N; k++) {
        currentNow += 7;
        cmds = [];
        const a = process.hrtime.bigint();
        tick(currentNow);
        const b = process.hrtime.bigint();
        const s = JSON.stringify(cmds);
        const c = process.hrtime.bigint();
        tTick += b - a; tStr += c - b; bytes = s.length;
      }
      process.stdout.write('BENCH ' + JSON.stringify({
        tickMs: +(Number(tTick) / N / 1e6).toFixed(2),
        stringifyMs: +(Number(tStr) / N / 1e6).toFixed(2),
        cmds: cmds.length, bytes
      }) + '\n');
    } else if (op === 'trace') {
      process.stdout.write('TRACE ' + JSON.stringify(window.stopTrace()) + '\n');
      return;
    } else if (op === 't') {
      currentNow = +parts[1];
      cmds = [];
      tick(currentNow);
      const pos = typeof window.__lastPos !== 'undefined' ? window.__lastPos : [0, 0];
      const yr = window.__yarnRect;
      process.stdout.write('FRAME ' + pos[0].toFixed(1) + ' ' + pos[1].toFixed(1) +
        ' ' + (yr ? yr.join(',') : '-') + ' ' + JSON.stringify(cmds) + '\n');
      return;
    }
    process.stdout.write('OK\n');
  } catch (err) {
    process.stdout.write('ERR ' + String(err && err.stack || err).replace(/\n/g, ' | ') + '\n');
  }
});
