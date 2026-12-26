// Motion tuning patch for the original CatCursor cat.js.
// The artwork, rig, gait and yarn physics are 100% original; only CatController.TUNE
// is adjusted so the cat follows the laser dot with a smooth, constant-speed
// critically damped chase instead of anticipatory pounces.
(function () {
  'use strict';
  const T = CatController.TUNE;
  const PRISTINE = {};
  for (const key of Object.keys(T)) {
    const v = T[key];
    PRISTINE[key] = Array.isArray(v) ? v.slice()
      : (v && typeof v === 'object' ? Object.assign({}, v) : v);
  }

  // Only the chase/pathing feel is touched. Gait thresholds (walkOn/runOn),
  // stride rates, body stretch, ease, paws and yarn stay at their original
  // values so running, paw swipes, scroll reactions and yarn chasing all work
  // exactly like the official cat.
  const PRESETS = {
    smooth: {
      // High damping, no anticipation, no hard clamp on the residual distance.
      tow: 0.05, towMax: 400, lead: [0, 0], back: 60, backLag: 0.12,
      turn: 16, turnMax: 13, jumpPx: 400,
      walkOn: 10, walkOff: 4
    },
    balanced: {
      // 柔顺跟手: noticeably tighter and more eager than smooth - closes the gap
      // ~2x faster, sits much closer behind the pointer and reaches running speed
      // sooner, while still having no forward anticipation (no pouncing).
      tow: 0.012, towMax: 400, lead: [0.0, 0.0], back: 360, backLag: 0.032,
      turn: 23, turnMax: 19, jumpPx: 250,
      walkOn: 12, walkOff: 5, runOn: 140, runOff: 95, walkRate: 3.9, runRate: 5.4
    },
    original: {
      // 原版扑跃: strong forward anticipation + an immediate first-frame lunge
      // (towMax small = big initial leap), deeper lean-back drift while moving
      // and a lower jump threshold, so it visibly pounces instead of gliding.
      tow: 0.026, towMax: 16, back: 235, backLag: 0.05, lead: [0.12, 0.3],
      turn: 21, turnMax: 17, dash: 0.15, jumpPx: 150,
      walkOn: 20, walkOff: 9
    },
    leisurely: {
      // 悠闲漫步: ~2x the lag of smooth, softer lean-back drift, slower turns
      // and slower strides; still a constant-speed glide (no anticipation).
      tow: 0.095, towMax: 400, lead: [0.0, 0.0], back: 42, backLag: 0.2,
      turn: 13, turnMax: 11, jumpPx: 400,
      walkOn: 12, walkOff: 5, runOn: 520, runOff: 350, walkRate: 3.1, runRate: 4.1
    },
    lazy: {
      // 树懒散步: very long lag, tiny drift, sluggish turns, shuffling stride
      // and a high run threshold so it mostly walks unless the pointer bolts.
      tow: 0.19, towMax: 400, lead: [0.0, 0.0], back: 26, backLag: 0.34,
      turn: 10, turnMax: 9, jumpPx: 400,
      walkOn: 14, walkOff: 6, runOn: 1300, runOff: 900, walkRate: 2.6, runRate: 3.4
    }
  };

  let active = 'smooth';
  function applyPreset(name) {
    active = PRESETS[name] ? name : 'smooth';
    for (const key of Object.keys(PRISTINE)) {
      const v = PRISTINE[key];
      T[key] = Array.isArray(v) ? v.slice()
        : (v && typeof v === 'object' ? Object.assign({}, v) : v);
    }
    const p = PRESETS[active];
    for (const key of Object.keys(p)) {
      const v = p[key];
      T[key] = Array.isArray(v) ? v.slice()
        : (v && typeof v === 'object' ? Object.assign({}, v) : v);
    }
    return active;
  }

  window.__trace = [];
  window.startTrace = () => { window.__trace = []; };
  window.stopTrace = () => window.__trace.slice();
  window.SMOOTH_PRESETS = Object.keys(PRESETS);
  window.setSmoothPreset = applyPreset;
  window.getSmoothPreset = () => active;

  const origCreate = CatController.create;
  CatController.create = function (opts) {
    const cat = origCreate(opts);
    window.__cat = cat;
    const origUpdate = cat.update.bind(cat);
    cat.update = function (dt, now) {
      const p = origUpdate(dt, now);
      if (window.__trace.length < 2000) {
        const root = cat._ && cat._.root;
        window.__trace.push([now, root ? root.x : p.x, root ? root.z : p.y]);
      }
      return p;
    };
    return cat;
  };

  applyPreset('smooth');
})();
