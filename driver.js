'use strict';
// DOM-free driver for the original CatCursor cat.js / yarn.js artwork.
// Mirrors Resources/desktop.js, with the canvas bridge supplying ctx / brush.
const canvas = { width: 300, height: 300 };
const ctx = __createCanvas(__nativeCtx);
const brush = __createCanvas(__nativeBrush);
const ratio = 1;
let cat, last, lastMove, reported;
let frameCount = 0, started = 0, worst = 0;
let yarn, held = false, released, gripTime, grabbed;
const sin = Math.sin(CatRig.ELEVATION), cos = Math.cos(CatRig.ELEVATION);

// Yarn chase: once the ball is thrown it rolls anywhere on the desktop, so the
// cat leaves the pointer and runs after it. When the ball finishes fading out
// (900 ms after release), a lure walks back to the live pointer at the same
// steady pace used by the nap walk, so the cat returns smoothly without
// tripping the controller's >150 px pointer-jump dash.
const YARN_GONE_MS = 900;
const yarnRun = {
    active: false, phase: 'off',
    lx: 0, ly: 0,       // lure currently fed to the controller
    px: 0, py: 0,       // latest real pointer position
    tx: 0, ty: 0        // current lure target (diagnostics)
};

// Idle ritual layered on top of the original cat: once the pointer stops and
// the cat has sat down, it hooks the red dot with the right paw (twice),
// rests seated for about four seconds, glances up at the player twice, then
// lies down and sleeps. Paw / head accents are applied to the freshly
// produced pose so the original state machine still owns sit -> lieDown ->
// sleep and all of its blending.
const RITUAL = {
    settleMs: 380,      // let the sit-down blend finish before the hook
    hookMs: 1150,       // right paw: extend -> curl-hook x2 -> settle back
    restMs: 2400,       // seated after the hook ...
    lookMs: 1650        // ... plus two glances at the player = 4.0 s to lieDown
};
const RITUAL_BASE_SIT_AFTER = CatController.TUNE.sitAfter;
const RITUAL_BASE_SLEEP_AFTER = CatController.TUNE.sleepAfter;
// After the ritual we want the cat to re-seat promptly if woken.
const RITUAL_REST_SIT_AFTER = 0.06;

const clamp = (v, a, b) => (v < a ? a : v > b ? b : v);
const ss = t => { t = clamp(t, 0, 1); return t * t * (3 - 2 * t); };
const lerp = (a, b, t) => a + (b - a) * t;
const wrapAngle = a => Math.atan2(Math.sin(a), Math.cos(a));

function envPulse(u, a0, a1, b0, b1) {
    if (u <= a0 || u >= b1) return 0;
    if (u < a1) return ss((u - a0) / (a1 - a0));
    if (u <= b0) return 1;
    return 1 - ss((u - b0) / (b1 - b0));
}

let ritualPhase = 0, ritualT = 0, ritualSide = null;
let lookTheta = 0, faceYaw = 0, gazeK = 0, hookU = 0, lookU = 0, awayK = 0;

// Game mode "nap": the pointer belongs to the game, so the host stops feeding
// it. The cat runs to a resting spot on its own, sits, lies down and sleeps
// there. Pressing on the sleeping cat lets the player drag it: the drawn cat is
// shifted by an offset (the controller itself keeps sleeping in place).
const NAP = {
    stopPx: 60,
    // The original controller dashes at up to 9000 px/s whenever the pointer
    // "jumps" more than jumpPx (150 px) after a pause (wA.jumpPx -> kq()).
    // Entering nap after alt-tabbing back into a game did exactly that: the
    // target snapped from the old pointer spot to the distant nap spot, so
    // the cat blinked to the right side of the screen.  Instead we move a
    // lure point toward the spot at a steady screen speed and feed that to
    // the controller every tick; the cat follows it in its normal run gait.
    lureSpeed: 620,
    lureStepMax: 40     // px per tick window (safety: always below jumpPx)
};
const nap = {
    active: false, phase: 'off', tx: 0, ty: 0, ox: 0, oy: 0,
    dragging: false, st: '', lx: 0, ly: 0,
    // wake phase: the lure only uses the real pointer once input() reports it
    armed: false,
    // visual drag offset decayed while the cat travels (see tick)
    off0x: 0, off0y: 0, offT: 0, offR: 0
};
let napBase = { x: 0, y: 0 };

function startNap(x, y) {
    if (held) releaseYarn(performance.now());
    cancelYarnRun();
    resetRitual();
    window.__ritual = null;
    if (nap.active) {
        // Re-entering nap while the cat is still running over or waking up:
        // retarget the existing lure instead of re-seeding it from a stale
        // pointer (that would look like a > jumpPx pointer jump to the
        // controller and trigger its dash).
        nap.phase = 'run';
        nap.tx = x;
        nap.ty = y;
        nap.dragging = false;
        nap.armed = false;
        return;
    }
    let spawned = false;
    if (!cat) {
        cat = CatController.create({ x, y, scale: 0.78 });
        cat.setBounds(innerWidth, innerHeight);
        last = performance.now() - 16;
        spawned = true;
    }
    nap.active = true;
    nap.phase = 'run';
    nap.armed = false;
    nap.tx = x;
    nap.ty = y;
    nap.ox = nap.oy = 0;
    nap.dragging = false;
    nap.off0x = nap.off0y = 0;
    nap.offT = nap.offR = 0;
    // Start the lure where the cat last saw the pointer (lastMove), not at
    // the distant spot: a first pointerMove straight to the spot would be a
    // >150 px jump and still trigger the original dash.  Clamp the same way
    // the controller clamps pointer input so the first step is <= lureStepMax.
    if (!spawned && lastMove) {
        nap.lx = clamp(lastMove.x, 0, innerWidth);
        nap.ly = clamp(lastMove.y, 0, innerHeight);
    } else if (!spawned && window.__lastPose) {
        nap.lx = clamp(window.__lastPose.x, 0, innerWidth);
        nap.ly = clamp(window.__lastPose.y, 0, innerHeight);
    } else {
        nap.lx = x;
        nap.ly = y;
    }
}

function endNap() {
    if (!nap.active || nap.phase === 'wake') return;
    // Leaving game mode: keep the cat alive at the spot where it is drawn and
    // let it run to the real pointer through the same lure used to reach the
    // nap spot. Destroying the cat here made the first desktop input spawn a
    // fresh one right at the pointer (the instant jump on switching back to
    // the desktop); a direct pointerMove would trip the controller's >jumpPx
    // dash just the same.  The real pointer arrives via input() and arms the
    // handoff; until then the lure parks at its current point.
    nap.phase = 'wake';
    nap.dragging = false;
    nap.armed = false;
    nap.tx = nap.lx;
    nap.ty = nap.ly;
    // A dragged sleeper is drawn at anchor + offset.  Dissolve that visual
    // offset while the cat travels so it starts exactly where the player left
    // it and arrives with zero offset (at the pointer).
    const od = Math.hypot(nap.ox, nap.oy);
    nap.off0x = nap.ox;
    nap.off0y = nap.oy;
    nap.offT = nap.offR = od > 0.5 ? Math.max(0.35, od / NAP.lureSpeed) : 0;
    if (!nap.offT) nap.ox = nap.oy = 0;
}

function finishWake() {
    nap.active = false;
    nap.phase = 'off';
    nap.dragging = false;
    nap.armed = false;
    nap.ox = nap.oy = 0;
    nap.off0x = nap.off0y = 0;
    nap.offT = nap.offR = 0;
    // The real pointer is where the lure just arrived: from here on the
    // desktop input feeds the pointer directly again (small, fresh steps).
    lastMove = { x: nap.tx, y: nap.ty };
    window.__nap = null;
}

function napStay() {
    if (nap.phase === 'stay') return;
    nap.phase = 'stay';
    // Tell the host the cat has arrived: it can drop from the full frame rate
    // used while running back to the 30 fps nap cadence.
    webkit.messageHandlers.status.postMessage('napstay');
}

function napGrab() {
    if (!nap.active || nap.dragging) return;
    nap.dragging = true;
    napStay();
    // Halt the cat only if it is still up and about; a cat that is already
    // sitting or asleep must not be poked (a tiny pointer nudge wakes sleepers).
    if (cat && (nap.st === 'walk' || nap.st === 'run' || nap.st === 'idle')) {
        cat.pointerMove(napBase.x, napBase.y, performance.now());
    }
}

function napRelease() {
    nap.dragging = false;
}

function napMove(dx, dy) {
    if (!nap.active || !isFinite(dx) || !isFinite(dy)) return;
    nap.ox += dx;
    nap.oy += dy;
}

function resetRitual() {
    CatController.TUNE.sitAfter = RITUAL_BASE_SIT_AFTER;
    CatController.TUNE.sleepAfter = RITUAL_BASE_SLEEP_AFTER;
    ritualPhase = 0;
    ritualSide = null;
    lookTheta = 0;
    gazeK = hookU = lookU = awayK = 0;
    // faceYaw is left to decay smoothly in tick()
}

// Right / left paw hooking the red dot. The paw is lifted off the ground,
// extended toward the dot, curled inward twice like a beckoning hook, and then
// settled back to its seat position.
const HOOK_KEYS = [      // u, reach, lift, pullBack, curl
    [0.00, 0.00, 0.0, 0.0, 0.00],
    [0.14, 1.00, 4.0, 0.0, 0.25],
    [0.30, 0.78, 8.0, 7.0, 1.00],
    [0.44, 1.00, 3.2, 0.0, 0.25],
    [0.60, 0.78, 8.0, 7.0, 1.00],
    [0.74, 1.00, 2.0, 0.0, 0.15],
    [0.88, 0.00, 0.0, 0.0, 0.00],
    [1.00, 0.00, 0.0, 0.0, 0.00]
];

function applyHook(p, u, side) {
    const name = side === 'right' ? 'legFR' : 'legFL';
    const base = p.pose[name];
    const s = p.scale || 1;
    const yaw = p.pose.root.yaw - faceYaw;           // true heading (no look turn)
    const rx = (lastMove.x - p.x) / s;               // screen offset to red dot
    const rz = ((lastMove.y - p.y) / s) / sin;       // ground-plane forward offset
    const localX = rx * Math.cos(yaw) - rz * Math.sin(yaw);
    const localZ = rx * Math.sin(yaw) + rz * Math.cos(yaw);
    // Same gentle reach as the previous build, nudged up a touch: the paw
    // leaves its seat and stretches toward the red dot, body stays put.
    const hx = clamp(localX, -13, 13);
    const hz = clamp(localZ, base.z + 8, base.z + 28);
    let i = 0;
    while (i < HOOK_KEYS.length - 2 && u > HOOK_KEYS[i + 1][0]) i++;
    const k0 = HOOK_KEYS[i], k1 = HOOK_KEYS[i + 1];
    const t = ss((u - k0[0]) / (k1[0] - k0[0]));
    const reach = lerp(k0[1], k1[1], t), lift = lerp(k0[2], k1[2], t);
    const back = lerp(k0[3], k1[3], t), curl = lerp(k0[4], k1[4], t);
    base.x = lerp(base.x, hx, reach);
    base.z = lerp(base.z, hz, reach) - back;
    base.y = lift;
    base.curl = curl;
    return base;
}

// Two glances at the player (in front of the screen) before lying down.
function applyLook(p, g1, g2, away) {
    const hd = p.pose.head, ey = p.pose.eyes;
    const gaze = Math.max(g1, g2);
    const turn = ss(lookU / 0.16);
    const hy = clamp(-lookTheta, -1.05, 1.05);
    hd.yaw = lerp(hd.yaw, hy, turn);
    hd.pitch += -0.1225 * gaze + 0.09 * away;
    hd.roll += 0.05 * g1 - 0.05 * g2;
    ey.lookY = clamp(ey.lookY + 0.12 * gaze - 0.45 * away, -1, 1);
    ey.lookX = clamp(ey.lookX * (1 - Math.max(gaze, away)), -1, 1);
    p.pose.earL.pitch -= 0.06 * gaze;
    p.pose.earR.pitch -= 0.06 * gaze;
}

function runIdleRitual(now, p, dt) {
    const st = p.state, T = CatController.TUNE;
    const sitting = st === 'sit' && !!lastMove && !held;
    if (ritualPhase === 0) {
        if (sitting) {
            ritualPhase = 1; ritualT = now;
            T.sleepAfter = 60;              // hold off sleep while the ritual plays
        }
    } else if (ritualPhase >= 1 && ritualPhase <= 6) {
        if (!sitting) { resetRitual(); return; }   // pointer / click woke the cat
        T.sleepAfter = 60;
        T.sitAfter = RITUAL_BASE_SIT_AFTER;
        const el = now - ritualT;
        if (ritualPhase === 1) {
            if (el >= RITUAL.settleMs) { ritualPhase = 2; ritualT = now; ritualSide = 'right'; }
        } else if (ritualPhase === 2) {
            if (el >= RITUAL.hookMs) { ritualPhase = 5; ritualT = now; ritualSide = null; }
        } else if (ritualPhase === 5) {
            if (el >= RITUAL.restMs) {
                ritualPhase = 6; ritualT = now;
                lookTheta = wrapAngle(p.pose.root.yaw - faceYaw);
            }
        } else if (ritualPhase === 6) {
            if (el >= RITUAL.lookMs) {
                ritualPhase = 7; ritualT = now;
                T.sitAfter = RITUAL_REST_SIT_AFTER;
                T.sleepAfter = 0.001;              // controller starts lieDown next tick
                faceYaw = 0;                       // release look overlay: official lieDown/sleep pose
            }
        }
    } else if (ritualPhase === 7) {
        if (st !== 'lieDown' && st !== 'sleep') resetRitual();   // woken up again
    }

    // --- pose accents for this frame ---
    let faceTarget = 0, g1 = 0, g2 = 0, away = 0, legNow = null;
    hookU = 0; lookU = 0;
    if (ritualPhase === 2) {
        hookU = clamp((now - ritualT) / RITUAL.hookMs, 0, 1);
        legNow = applyHook(p, hookU, ritualSide);
    }
    if (ritualPhase === 6) {
        const u = clamp((now - ritualT) / RITUAL.lookMs, 0, 1);
        lookU = u;
        g1 = envPulse(u, 0.04, 0.22, 0.42, 0.56);
        g2 = envPulse(u, 0.58, 0.74, 0.88, 0.98);
        away = envPulse(u, 0.40, 0.54, 0.62, 0.76);
        applyLook(p, g1, g2, away);
    }
    gazeK = Math.max(g1, g2);
    awayK = away;
    faceYaw += (faceTarget - faceYaw) * (1 - Math.exp(-dt / 0.075));
    if (faceTarget === 0 && Math.abs(faceYaw) < 1e-4) faceYaw = 0;
    p.pose.root.yaw += faceYaw;

    window.__ritual = {
        phase: ritualPhase, paw: ritualSide, u: +hookU.toFixed(3),
        lookU: +lookU.toFixed(3),
        gaze: +gazeK.toFixed(3), away: +awayK.toFixed(3),
        face: +faceYaw.toFixed(3), theta: +lookTheta.toFixed(3),
        leg: legNow ? [+legNow.x.toFixed(1), +legNow.y.toFixed(1),
                      +legNow.z.toFixed(1), +legNow.curl.toFixed(2)] : null
    };
}

function tick(now) {
    if (!started) started = now;
    if (now > started + 500) {
        frameCount++;
        worst = Math.max(worst, now - last);
        if (now > started + 3500) {
            webkit.messageHandlers.status.postMessage(
                "fps " + (1000 * frameCount / (now - started - 500)).toFixed(1) +
                " worstMs " + worst.toFixed(1));
            started = frameCount = worst = 0;
        }
    }
    const dt = Math.min(.05, Math.max(.001, (now - last) / 1000));
    last = now;
    if (!cat) {
        // Safety net: a tick must never run without a cat (e.g. a request raced
        // with a worker restart / pause-resume). Spawn one in the middle.
        cat = CatController.create({ x: innerWidth / 2, y: innerHeight / 2, scale: 1 });
        lastMove = null;
    }
    const p = cat.update(dt, now);
    if (nap.active) {
        nap.st = p.state;
        napBase.x = p.x;
        napBase.y = p.y;
        const moving = (nap.phase === 'run' || nap.phase === 'wake') && !nap.dragging;
        if (moving) {
            if (nap.offR > 0) {
                nap.offR = Math.max(0, nap.offR - dt);
                const k = nap.offR / nap.offT;
                nap.ox = nap.off0x * k;
                nap.oy = nap.off0y * k;
            }
            // Walk the lure toward the target at a steady pace, capped per tick
            // so an unusually long frame (dt is capped at 50 ms anyway) can
            // never turn into a pointer jump.  The cat chases the lure with
            // its normal follow logic, which shows the run gait all the way.
            // Speed is dt-based, so every frame-rate preset covers the same
            // distance in the same time; higher rates just refine the steps.
            const dx = nap.tx - nap.lx, dy = nap.ty - nap.ly;
            const ld = Math.hypot(dx, dy);
            if (ld > 0.01) {
                const step = Math.min(ld, NAP.lureSpeed * dt, NAP.lureStepMax);
                nap.lx += dx / ld * step;
                nap.ly += dy / ld * step;
            }
            if (nap.phase === 'run') {
                // Once close to the real spot, stop feeding the pointer so the
                // official stop timer can sit -> lieDown -> sleep on its own.
                if (Math.hypot(p.x - nap.tx, p.y - nap.ty) > NAP.stopPx) {
                    cat.pointerMove(nap.lx, nap.ly, now);
                } else {
                    napStay();
                }
            } else {
                // wake: keep feeding the lure every tick (it parks once it has
                // reached the pointer) so the controller's pointer clock stays
                // fresh; hand back to desktop input once the lure has caught
                // the real pointer and any drag offset has dissolved.  From
                // then on the controller already owns the right pointer target
                // and keeps chasing it on its own, like normal desktop use.
                cat.pointerMove(nap.lx, nap.ly, now);
                if (nap.armed && ld <= 0.01 && nap.offR <= 0) finishWake();
            }
        }
        p.x += nap.ox;
        p.y += nap.oy;
        window.__nap = nap.active ? {
            active: true, phase: nap.phase, dragging: nap.dragging,
            ox: +nap.ox.toFixed(1), oy: +nap.oy.toFixed(1),
            tx: nap.tx, ty: nap.ty,
            lx: +nap.lx.toFixed(1), ly: +nap.ly.toFixed(1)
        } : null;
    } else {
        if (yarnRun.active) runYarnChase(now, p, dt);
        if (!yarnRun.active) runIdleRitual(now, p, dt);
        else window.__ritual = null;
        window.__nap = null;
    }
    window.__yarnRun = yarnRun.active ? {
        active: true, phase: yarnRun.phase,
        lx: +yarnRun.lx.toFixed(1), ly: +yarnRun.ly.toFixed(1),
        px: +yarnRun.px.toFixed(1), py: +yarnRun.py.toFixed(1),
        tx: +yarnRun.tx.toFixed(1), ty: +yarnRun.ty.toFixed(1)
    } : null;
    window.__lastPos = [p.x, p.y];
    window.__lastPose = p;
    ctx.save();
    CatRig.draw(ctx, p.pose, { x: p.x, y: p.y, scale: p.scale, view: [0, 0, innerWidth, innerHeight] });
    ctx.restore();
    drawYarn(p, dt, now);
    // Screen rectangle of the yarn layer this frame (the official app gives the
    // ball its own canvas that travels with it; the host needs the same box so
    // it can clear / clip / commit the ball independently of the cat).
    window.__yarnRect = yarnRect();
    if (!reported) {
        reported = true;
        webkit.messageHandlers.status.postMessage('drawn');
    }
}

function input(x, y, coat, scale, action, dx, dy) {
    if (nap.active) {
        // The pointer belongs to the game while napping.  Waking up after the
        // game releases it is the one exception: the desktop input only tells
        // the lure where the real pointer is; the cat still runs there at
        // lureSpeed instead of being handed the distant pointer in one go.
        if (nap.phase === 'wake' && isFinite(x) && isFinite(y)) {
            nap.tx = clamp(x, 0, innerWidth);
            nap.ty = clamp(y, 0, innerHeight);
            nap.armed = true;
        }
        return;
    }
    const now = performance.now();
    window.__lastAction = { type: action || 'move', x: x, y: y, dx: dx, dy: dy };
    CatRig.coat = coat;
    if (!cat) {
        cat = CatController.create({ x, y, scale });
        cat.setBounds(innerWidth, innerHeight);
        last = now - 16;
    }
    cat.setScale(scale);
    if (yarnRun.active) {
        // The ball has left the paw: the cat is chasing it (or running back),
        // so pointer motion only updates where "home" is for the return trip.
        if (isFinite(x) && isFinite(y)) {
            yarnRun.px = clamp(x, 0, innerWidth);
            yarnRun.py = clamp(y, 0, innerHeight);
        }
        if (action === 'scroll') cat.scroll(dx, dy, now);
        else if (action && action !== 'drag' && action !== 'drop') cat.press(action, x, y, now);
        return;
    }
    if (!lastMove || x !== lastMove.x || y !== lastMove.y) {
        cat.pointerMove(x, y, now);
        lastMove = { x, y };
    }
    if (action === 'drag' && !held) beginYarn(x, y, scale);
    if (action === 'drop' && held) releaseYarn(now, x, y);
    if (action === 'drag' || action === 'drop') return;
    if (action === 'scroll') cat.scroll(dx, dy, now);
    else if (action) cat.press(action, x, y, now);
}

function stopCat() {
    held = false;
    faceYaw = 0;
    nap.active = false;
    nap.phase = 'off';
    nap.dragging = false;
    nap.armed = false;
    nap.ox = nap.oy = 0;
    nap.off0x = nap.off0y = 0;
    nap.offT = nap.offR = 0;
    nap.lx = nap.ly = 0;
    window.__nap = null;
    cancelYarnRun();
    resetRitual();
    window.__ritual = null;
    yarn = cat = lastMove = null;
    reported = false;
}

function beginYarn(x, y, scale) {
    cancelYarnRun();
    yarn = createYarn();
    yarn.bounds(0, innerWidth, 0, innerHeight, scale, true);
    const b = yarn.b;
    b.x = x;
    b.z = (y + b.r * cos) / sin;
    for (const [i, t] of b.tail.entries()) {
        t.x = x + i * b.r * .2;
        t.z = b.z + Math.sin(i * .62) * b.r * .42;
    }
    held = true;
    gripTime = 0;
    grabbed = cat.grab({ height: b.r * 1.45 / scale, dy: b.r * cos });
}

function releaseYarn(now, px, py) {
    cat.drop();
    held = false;
    released = now;
    const b = yarn.b;
    const speed = Math.hypot(b.vx, b.vz);
    const factor = speed < 60 ? 0 : Math.min(1, 1100 / speed);
    b.vx *= factor;
    b.vz *= factor;
    if (!nap.active) {
        const sx = isFinite(px) ? px : (lastMove ? lastMove.x : b.x);
        const sy = isFinite(py) ? py : (lastMove ? lastMove.y : b.z * sin);
        yarnRun.active = true;
        yarnRun.phase = 'chase';
        yarnRun.lx = yarnRun.px = yarnRun.tx = clamp(sx, 0, innerWidth);
        yarnRun.ly = yarnRun.py = yarnRun.ty = clamp(sy, 0, innerHeight);
    }
}

function cancelYarnRun() {
    yarnRun.active = false;
    yarnRun.phase = 'off';
    window.__yarnRun = null;
}

function beginYarnReturn() {
    if (!yarnRun.active || yarnRun.phase === 'return') return;
    yarnRun.phase = 'return';
}

function finishYarnRun() {
    yarnRun.active = false;
    yarnRun.phase = 'off';
    // The controller's pointer target is now the real pointer; resume normal
    // desktop pointer input from the exact spot the lure just reached.
    lastMove = { x: yarnRun.px, y: yarnRun.py };
    window.__yarnRun = null;
}

function runYarnChase(now, p, dt) {
    if (!yarnRun.active) return;
    if (yarnRun.phase === 'chase') {
        if (!yarn) {
            beginYarnReturn();               // faded out on the previous tick
        } else {
            const b = yarn.b;
            const tx = clamp(b.x, 0, innerWidth);
            const ty = clamp(b.z * sin, 0, innerHeight);   // ball's ground shadow
            yarnRun.tx = tx; yarnRun.ty = ty;
            let dx = tx - yarnRun.lx, dy = ty - yarnRun.ly;
            const d = Math.hypot(dx, dy);
            // Ball speed is bounded and dt <= 50 ms; the cap only guards
            // against an unexpected coordinate jump (> jumpPx).
            if (d > 90) { dx *= 90 / d; dy *= 90 / d; }
            yarnRun.lx += dx; yarnRun.ly += dy;
            cat.pointerMove(yarnRun.lx, yarnRun.ly, now);
            return;
        }
    }
    const tx = clamp(yarnRun.px, 0, innerWidth);
    const ty = clamp(yarnRun.py, 0, innerHeight);
    yarnRun.tx = tx; yarnRun.ty = ty;
    const dx = tx - yarnRun.lx, dy = ty - yarnRun.ly;
    const d = Math.hypot(dx, dy);
    if (d > 0.01) {
        const step = Math.min(d, NAP.lureSpeed * dt, NAP.lureStepMax);
        yarnRun.lx += dx / d * step;
        yarnRun.ly += dy / d * step;
        cat.pointerMove(yarnRun.lx, yarnRun.ly, now);
        if (step >= d) finishYarnRun();
    } else {
        yarnRun.lx = tx; yarnRun.ly = ty;
        cat.pointerMove(tx, ty, now);
        finishYarnRun();
    }
}

function yarnRect() {
    // Conservative screen-space bounding box of everything yarn.draw() paints:
    // the ball (centre + radius + outline/thread strokes), its ground shadow
    // ellipse and the thread tail, plus a few pixels of anti-aliasing slack.
    if (!yarn) return null;
    const b = yarn.b, r = b.r, m = r + 12;
    const by = b.z * sin - (b.y + r) * cos;                 // ball centre (screen y)
    let x0 = b.x - m, x1 = b.x + m, y0 = by - m, y1 = by + m;
    const sx = b.x + r * .5 + b.y * .34;                    // shadow centre
    const sy = b.z * sin + r * .1 + b.y * .08;
    const srx = r * 1.22 + 6, sry = r * 1.22 * sin + 6;
    x0 = Math.min(x0, sx - srx); x1 = Math.max(x1, sx + srx);
    y0 = Math.min(y0, sy - sry); y1 = Math.max(y1, sy + sry);
    for (const t of b.tail) {
        const ty = t.z * sin - 1.5;
        x0 = Math.min(x0, t.x - 12); x1 = Math.max(x1, t.x + 12);
        y0 = Math.min(y0, ty - 12); y1 = Math.max(y1, ty + 12);
    }
    return [Math.floor(x0), Math.floor(y0), Math.ceil(x1), Math.ceil(y1)];
}

function drawYarn(p, dt, now) {
    if (!yarn) return;
    const b = yarn.b;
    if (held) {
        if (!grabbed) grabbed = cat.grab({ height: b.r * 1.45 / p.scale, dy: b.r * cos });
        gripTime += dt;
        const g = p.grip?.g || 0, angle = p.pose.root.yaw;
        const x = p.hotspot.x, y = p.hotspot.y + b.r * cos;
        const tx = x + g * ((p.grip?.x || 0) + Math.sin(angle) * b.r * .85 - x);
        const ty = y + g * ((p.grip?.y || 0) + Math.cos(angle) * b.r * .85 * sin - y);
        const blend = Math.max(1 - Math.exp(-dt / .035), Math.min(1, gripTime / .3));
        yarn.carry(b.x + (tx - b.x) * blend, b.z + (ty / sin - b.z) * blend, dt);
    } else if (now - released >= YARN_GONE_MS) {
        yarn = null;
        beginYarnReturn();
        return;
    }
    yarn.step(dt, held);
    brush.save();
    // Official desktop.js fades the ball layer out over its last 500 ms.
    brush.globalAlpha = held ? 1 : Math.max(0, Math.min(1, (YARN_GONE_MS - now + released) / 500));
    yarn.draw(brush);
    brush.restore();
}
