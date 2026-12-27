// One twin alive: which pose and face, breath, blinking, the hair, the sun or the moon in the hands, the knots or the charms.
// Knows nothing of the page: `step` moves the time, `draw` paints. The stage (stage.js) says where on the page it stands.
const ease = (x) => x * x * (3 - 2 * x)
const towards = (now, to, k) => now + (to - now) * Math.min(1, k)
const FIVE = [0, 1, 2, 3, 4]

export function createBody(rig, painter, { calm = false } = {}) {
  const alive = calm ? 0 : 1
  const [bx, by] = rig.poses.base
  const s = {
    t: 0, pose: 'base', from: 'base', mix: 1, mixTime: .26, face: 'calm', nextFace: null, thenFace: null,
    blink: -1, blinkIn: 2, head: 0, headTo: 0, headIn: 1, lean: 0, leanTo: 0, squash: 1, night: 0,
    x: bx, y: by, r: rig.ball.radius, spin: 0, spinSpeed: .25, hold: true,
    toss: [], hop: 0, lift: 0, dip: 0, levitate: 0, waved: 0, arm: [0, 0], crown: 0, crownTo: 0, queue: [], still: 1,
    flying: null, count: [0, 0, 0, 0, 0], shown: [0, 0, 0, 0, 0], lit: [0, 0, 0, 0, 0], light: [0, 0, 0, 0, 0],
    swing: [0, 0, 0, 0, 0], speed: [0, 0, 0, 0, 0], handX: null,
  }
  const turned = (pose) => rig.shift[pose] !== undefined
  const shift = (pose) => rig.shift[pose] || 0
  const rise = (pose) => rig.rise[pose] || 0
  const ready = (pose) => painter.has(pose)

  // a pose whose picture is not here yet waits for it; the newest wish wins
  let wish = 0
  const setPose = (pose, time = .28) => {
    const mine = ++wish
    if (pose === s.pose) return
    if (!ready(pose)) {
      painter.load(pose, rig.urls[pose]).then(() => { if (mine === wish) setPose(pose, time) }).catch(() => {})
      return
    }
    s.mixTime = calm || turned(pose) || turned(s.pose) ? .001 : time
    if (turned(pose) !== turned(s.pose) && alive) s.squash = .84
    s.from = s.pose
    s.pose = pose
    s.mix = 0
    s.toss = []
    s.hop = 0
    s.leanTo = rig.lean(pose)
    s.queue = pose === 'talk1' ? [['talk2', 1.7]] : s.queue
  }
  const setFace = (face, then) => {
    s.thenFace = then ? [then, 2.6] : null
    if (face === s.face && !s.nextFace) return
    s.nextFace = face
    s.blink = 0
  }
  // the hands take the sun at once, without the drift from where it was
  const snap = () => { s.x = rig.poses[s.pose][0] + shift(s.pose); s.y = rig.poses[s.pose][1] - rise(s.pose) }

  const wave = (dt) => {
    s.waved = s.pose === 'wave' ? s.waved + dt : 0
    const w = rig.wave
    const e = Math.min(1, s.waved / .33) * Math.max(0, Math.min(1, (w.time - s.waved) / .8)) * alive
    s.arm = [e * (w.arm[0] * Math.sin(s.waved * w.speed) + w.arm[1]), e * w.wrist * Math.sin(s.waved * w.speed - .72)]
  }
  const faces = (dt) => {
    s.blinkIn -= dt
    if (s.blinkIn < 0 && s.blink < 0) { s.blink = 0; s.blinkIn = Math.random() < .18 ? .32 : 2.6 + Math.random() * 3.4 }
    if (s.blink >= 0) {
      s.blink += dt / .21
      if (s.blink > .5 && s.nextFace) { s.face = s.nextFace; s.nextFace = null }
      if (s.blink >= 1) s.blink = -1
    }
    if (s.thenFace && (s.thenFace[1] -= dt) < 0) setFace(s.thenFace[0])
  }
  const ball = (dt) => {
    let [x, y] = rig.poses[s.pose]
    x += shift(s.pose)
    y -= rise(s.pose)
    s.dip = 0
    let lift = 0
    if (s.toss.length && s.mix >= 1 && alive) {          // a soft swing, the flight, a soft catch
      const h = s.toss[0]
      const up = .30, fly = 2 * Math.sqrt(h / 620), catching = .55
      const q = (s.hop += dt)
      const bump = (z) => (z <= 0 || z >= 1 ? 0 : Math.sin(z * Math.PI) ** 2)
      s.dip = 3.2 * bump(q / (up * 1.7)) + 3.6 * bump((q - up - fly + .05) / catching)
      lift = .55 * bump((q - up * .6) / (fly * .9))
      if (q >= up && q < up + fly) { const z = (q - up) / fly; y -= 4 * h * z * (1 - z); s.spinSpeed = 1.9 }
      s.x = x
      s.y = y + (q < up || q > up + fly ? s.dip : 0)
      if (q > up + fly + catching) { s.toss.shift(); s.hop = 0 }
    } else {
      if (s.levitate > 0) {                              // the moon rises over the palms by itself
        s.levitate += dt / 2.6
        if (s.levitate >= 1 || s.pose !== 'base' || !alive) s.levitate = 0
        else { lift = .7 * Math.sin(s.levitate * Math.PI); y -= 46 * Math.sin(s.levitate * Math.PI) ** 2 }
      }
      const float = turned(s.pose) ? 0 : Math.sin(s.t * 1.4) * alive * (s.pose === 'base' ? (rig.name === 'arcana' ? 3 : 0) : 9)
      const k = dt * (turned(s.pose) ? 22 : s.pose === 'base' ? 10 : 5)
      s.x = towards(s.x, x, calm ? 1 : k)
      s.y = towards(s.y, y + float, calm ? 1 : k)
      s.spinSpeed = towards(s.spinSpeed, .25, dt * 2)
    }
    if (s.pose === 'yawn') lift = 1.1 * alive            // a yawn fills the chest
    s.lift = towards(s.lift, lift, dt * (s.pose === 'yawn' ? 2 : 8))
    s.r = towards(s.r, rig.ball.at[s.pose] || rig.ball.radius, dt * 9)
    s.spin = (s.spin + s.spinSpeed * alive * dt) % 6.28318
  }
  const bracelet = (dt) => {
    s.shown = s.shown.map((v, i) => v + Math.sign(s.count[i] - v) * Math.min(Math.abs(s.count[i] - v), dt / .6))
    s.light = s.light.map((v, i) => towards(v, s.lit[i] && s.count[i] ? 1 : 0, dt * 3))
    if (!rig.wrists) return
    const wrist = (rig.wrists[s.pose] || rig.wrists[s.from] || rig.wrists.base)[2]
    const x = wrist[0] + shift(s.pose) + s.lean * 10 + 140 * s.arm[0]
    const pull = s.handX === null ? 0 : Math.max(-60, Math.min(60, x - s.handX))
    s.handX = x
    s.swing = s.swing.map((a, i) => {
      s.speed[i] += (-a * (46 + i * 5) - s.speed[i] * 2.6) * dt + alive * (Math.sin(s.t * (1.1 + i * .13) + i * 1.7) * .05 - pull * .045)
      s.speed[i] = Math.max(-7, Math.min(7, s.speed[i]))
      return a + s.speed[i] * dt
    })
  }

  const step = (dt) => {
    s.t += dt
    wave(dt)
    s.squash = towards(s.squash, 1, dt * 13)
    s.mix = Math.min(1, s.mix + dt / s.mixTime)
    faces(dt)
    s.headIn -= dt
    if (s.headIn < 0) { s.headIn = 3 + Math.random() * 4; s.headTo = (Math.random() - .5) * .08 }
    s.head = towards(s.head, s.headTo * alive, dt * 1.7)
    s.lean = towards(s.lean, alive ? s.leanTo : 0, dt * 7)
    s.still = towards(s.still, rig.stillHead.includes(s.pose) ? 0 : 1, dt * 8)
    s.crown = towards(s.crown, s.crownTo, dt * 9)
    if (s.queue.length && (s.queue[0][1] -= dt) <= 0) {
      const rest = s.queue.slice(1)
      setPose(s.queue[0][0], .22)
      s.queue = rest
    }
    ball(dt)
    bracelet(dt)
  }

  // ── painting ──
  const lay = (name, alpha = 1, { cut = 2, kind = 0, dx = 0, dy = 0, of = null } = {}) => {
    const box = rig.files[name] || rig.parts[name]?.[0]
    if (!box) return
    const side = of && turned(of)
    painter.set('prof', side ? 1 : 0)
    if (side && rig.skullAt) painter.set('hc', ...rig.skullAt[of])
    painter.set('hair', side && of !== 'turn' && !rig.skullAt ? 0 : alive * (rig.stillHead.includes(name) ? .35 : 1))
    painter.sprite(name, [box[0] + dx + (side ? shift(of) : 0), box[1] + dy - (side ? rise(of) : 0), box[2], box[3]], kind, alpha, cut)
  }
  const disc = (glow, at = s, alpha = 1) => {
    const R = at.r * 3.2
    painter.set('rot', glow ? 99 : s.spin)
    painter.quad([at.x - R, at.y - R, 2 * R, 2 * R], rig.ball.kind, alpha)
  }
  const wrist = (pose, alpha) => {
    if (alpha <= 0) return
    if (!rig.wrists) {                                   // the knots: an untied one slides down
      if (rig.parts[`k_${pose}0`]) FIVE.slice().reverse().forEach((i) => {
        const k = s.shown[i]
        if (k > 0) lay(`k_${pose}${i}`, Math.min(1, k * 2.2) * alpha, { dx: (1 - k) * 26, dy: (1 - k) ** 2 * 95, of: pose })
      })
      return
    }
    const places = rig.wrists[pose]
    if (!places) return
    const dx = shift(pose)
    if (pose === 'wave') painter.set('wv', ...(s.pose === 'wave' ? s.arm : [0, 0]))
    lay(`w_${pose}`, alpha, { of: pose })
    painter.set('prof', turned(pose) ? 1 : 0)
    painter.set('hair', 0)
    FIVE.forEach((i) => {
      const k = s.shown[i] * alpha
      if (k <= 0) return
      const name = `c_${rig.charms[i]}`
      const [, , w0, h0] = rig.parts[name][0]
      const h = 32 * (.6 + .4 * s.shown[i])
      const w = h * w0 / h0
      const low = i % 2 ? h / 4 : 0
      const [x, y] = places[i]
      const a = s.swing[i] + places[5]
      painter.set('piv', x + dx, y, -a)
      if (s.light[i] > .01) {
        const g = 27 + 3 * Math.sin(s.t * 2 + i)
        painter.set('fc', .55, .62, 1)
        painter.quad([x + dx + Math.sin(a) * (19 + low) - g, y + Math.cos(a) * (19 + low) - g, 2 * g, 2 * g], 5, s.light[i] * alpha * .5, 1)
      }
      if (low) painter.sprite('link', [-2.9, -1, 5.8, low + 4], 6, k, s.light[i])
      painter.sprite(name, [-w / 2, low - 1, w, h], 6, k, s.light[i])
    })
    const [kx, ky] = places[6]
    const [, , kw, kh] = rig.parts.knot[0]
    painter.set('piv', kx + dx, ky, -(s.swing[0] * .6 + places[5] * .35 - .12))
    painter.sprite('knot', [-46 * kw / kh * .52, -6.6, 46 * kw / kh, 46], 6, alpha, 0)
    painter.set('wv', 0, 0)
  }

  const draw = (view) => {
    const p = painter
    p.set('view', ...view)
    p.set('t', s.t)
    p.set('sq', s.squash)
    p.set('br', (Math.sin(s.t * rig.breath) * .5 + .5) * alive + s.lift)
    p.set('ang', s.head * s.still)
    p.set('push', s.lean)
    p.set('am', alive)
    p.set('dusk', s.night * rig.dusk)
    p.set('sun', (s.flying || s).x, (s.flying || s).y, s.hold ? .95 : s.flying ? .7 * s.flying.alpha : 0)
    p.set('lc', ...rig.light)
    p.set('fc', 1, 1, 1)
    p.set('wv', 0, 0)
    const changing = s.mix < 1 && s.from !== s.pose
    const inBase = s.pose === 'base' ? (changing ? ease(s.mix) : 1) : changing && s.from === 'base' ? 1 - ease(s.mix) : 0
    p.set('dip', s.dip * inBase)
    const now = changing ? Math.min(1, s.mix * 2) : 1            // the new one comes over the old, then the old goes
    const old = Math.min(1, 2 - s.mix * 2)
    const away = turned(s.pose)
    if (!away) lay('cloud', 1, { kind: 1 })
    const behind = s.pose === 'throw' || s.pose === 'release'    // it leaves from behind the palm, not over it
    if (s.hold && behind) { disc(false); disc(true) }
    if (s.flying) { disc(false, s.flying, s.flying.alpha); disc(true, s.flying, s.flying.alpha) }

    const arm = (pose, alpha) => {
      if (pose !== 'wave') return
      p.set('wv', ...(s.pose === 'wave' ? s.arm : [0, 0]))
      lay('waveA', alpha)
      p.set('wv', 0, 0)
    }
    const figure = (pose, alpha) => {
      lay(pose, alpha, { of: pose })
      if (rig.wrists && rig.drapes[pose]) lay(rig.drapes[pose], alpha, { kind: 1 })
      arm(pose, alpha)
    }
    if (changing) figure(s.from, old)
    figure(s.pose, now)

    const drawn = away || rig.drawnFace.includes(s.pose) || (changing && rig.wrists && rig.drawnFace.includes(s.from))
    const face = drawn ? {} : rig.faces[s.face] || {}
    for (const k of ['f', 'e', 'm']) if (face[k]) lay(`${k}_${face[k]}`)
    if (s.blink >= 0 && !away && !rig.noBlink.poses.includes(s.pose) && !rig.noBlink.faces.includes(s.face)) {
      const z = s.blink < .5 ? s.blink * 2 : 2 - s.blink * 2
      rig.lids(s.face).forEach((q) => lay(q, 1, { cut: z > .92 ? 2 : z * 1.02 }))
    }
    if (s.crown > .01 && !away && rig.parts.crown) lay('crown', s.crown)
    if (!rig.wrists) {
      if (changing && rig.drapes[s.from]) lay(rig.drapes[s.from], 1 - s.mix)
      if (rig.drapes[s.pose]) lay(rig.drapes[s.pose], changing ? s.mix : 1)
    }
    if (s.hold && !behind) {
      disc(false)
      if (rig.ball.kind === 4) disc(true)
    }
    if (inBase > 0 && s.hold) lay(rig.hands, inBase)
    if (s.pose !== 'base' && s.hold) lay(`${s.pose}H`, s.mix, { of: s.pose })
    if (s.hold && !behind && rig.ball.kind === 2) disc(true)
    if (changing) wrist(s.from, old)
    wrist(s.pose, now)
  }

  return {
    state: s, setPose, setFace, snap, step, draw,
    // something moves that the eye follows
    busy: () => s.mix < 1 || s.toss.length > 0 || s.levitate > 0 || (s.waved > 0 && s.waved < rig.wave.time) || Math.abs(s.crown - s.crownTo) > .02 || Math.abs(1 - s.squash) > .01,
    toss(times = 1, height = 95) {
      if (s.pose !== 'base') setPose('base')
      if (rig.name === 'arcana') s.levitate = 1e-3
      else { s.toss = Array(times).fill(height); s.hop = 0 }
    },
    // the first `n` places are taken; what hangs already keeps its place
    setCount(n) { s.count = FIVE.map((i) => (i < n ? 1 : 0)) },
    setLit(n) {
      s.lit = FIVE.map((i) => { if (i < n && !s.lit[i]) s.speed[i] += 5; return i < n ? 1 : 0 })
    },
  }
}
