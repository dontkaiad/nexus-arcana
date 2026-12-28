// Both twins on the page: one of them by day, the other by night, both for the time the sun and the moon change hands.
// Lives outside React, as the sky does (sky/engine.js): the sky asks here where the sun and the moon are.
import { createBody } from './body.js'
import { createPainter } from './gl.js'
import { layout, onDrawing, onPage, WIDE } from './layout.js'
import { flight, poses, SLEEPY } from './pass.js'
import { nexus } from './rigNexus.js'
import { arcana } from './rigArcana.js'

const files = import.meta.glob('./art/*/*.webp', { eager: true, query: '?url', import: 'default' })
const rigs = { nexus, arcana }
for (const [path, url] of Object.entries(files)) {
  const [, name, file] = /art\/(\w+)\/(\w+)\.webp$/.exec(path)
  ;(rigs[name].urls ||= {})[file] = url
}
// first what stands still, then the poses of the passing, then the rest while nobody waits
const FIRST = { nexus: ['parts', 'base', 'cloud', 'drape', 'hands'], arcana: ['parts', 'base', 'cloud', 'd_base'] }
const PASSING = { nexus: ['wind', 'throw', 'yawn', 'wave', 'waveA', 'catch', 'reach', 'grab', 'hug'], arcana: ['catch', 'grab', 'release', 'yawn', 'd_yawn', 'wave', 'd_wave', 'hug'] }
const ease = (x) => x * x * (3 - 2 * x)
// how far the drawing with its light goes sideways. One size for every pose: a canvas that changes its size stops the picture
const REACH = { nexus: [-300, 1480], arcana: [-560, 1130] }
const SHARP = [1.5, 1.25, 1]          // pixels per css pixel; a step down when the frames are slow

export function createStage(canvases, { night, onReady, onLand, onLeave, onSleepy, onGone, onPlace }) {
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const small = window.innerWidth < WIDE
  let page = { width: 0, height: 0, visible: true, safeTop: 0 }
  let current = night ? 'arcana' : 'nexus'
  let p = night ? 1 : 0, toNight = !night, travelling = false, caught = false, scrolled = 0
  let frameId = 0, last = 0, dead = false, returning = 0, yawned = false, water = 0
  let sharp = 0, slow = 0, placed = ''
  const twins = {}

  const twin = (name) => {
    if (twins[name]) return twins[name]
    const rig = rigs[name]
    const painter = createPainter(canvases[name], rig, { small })
    if (!painter) return null
    const t = { name, rig, painter, body: createBody(rig, painter, { calm }), ready: false, here: 0, wanted: false, grip: 0, at: null, shown: null, canvas: canvases[name] }
    t.body.state.night = name === 'arcana' ? 1 : 0
    canvases[name].addEventListener('webglcontextlost', (e) => { e.preventDefault(); t.ready = false; canvases[name].style.opacity = 0 })
    canvases[name].addEventListener('webglcontextrestored', () => { if (painter.restart()) prepare(t) })
    twins[name] = t
    return t
  }
  const loadAll = (t, names) => Promise.all(names.map((n) => t.painter.load(n, t.rig.urls[n])))
  const prepare = (t) => loadAll(t, FIRST[t.name]).then(() => { t.ready = true })

  const place = (t) => {
    const to = layout({ ...page, name: t.name })
    if (!t.at || t.at.wide !== to.wide || calm) t.at = to
    else for (const k in to) t.at[k] = typeof to[k] === 'number' ? t.at[k] + (to[k] - t.at[k]) * .16 : to[k]
    const { at, rig, canvas } = t
    const [from, till] = REACH[t.name].map((x) => onPage(rig, to, x, 0)[0])
    const left = Math.max(0, Math.floor(from)), right = Math.min(page.width, Math.ceil(till))
    const box = [left, 0, right - left, Math.round(at.bottom)]
    if (box.join() !== t.box) {
      t.box = box.join()
      Object.assign(canvas.style, { left: `${left}px`, width: `${box[2]}px`, height: `${box[3]}px` })
    }
    const density = Math.min(window.devicePixelRatio || 1, SHARP[sharp])
    t.painter.clear(Math.max(1, box[2] * density | 0), Math.max(1, box[3] * density | 0))
    // drawing → page → canvas → clip space
    const k = rig.scale * at.unit
    const slide = (1 - ease(t.here)) * (t.name === 'nexus' ? -1 : 1) * at.column * 1.15
    t.slide = slide
    const x0 = at.x0 + rig.dx * at.unit + slide - left
    const y0 = at.y0 + rig.dy * at.unit
    return [2 * k / box[2], 2 * k / box[3], 2 * x0 / box[2] - 1, 2 * y0 / box[3] - 1]
  }
  // where the ball in this twin's hands is on the page: [x, y, radius]
  const hand = (t, pose) => {
    const s = t.body.state
    const [bx, by] = pose ? [t.rig.poses[pose][0] + (t.rig.shift[pose] || 0), t.rig.poses[pose][1] - (t.rig.rise[pose] || 0)] : [s.x, s.y]
    const at = t.at || layout({ ...page, name: t.name })
    const [x, y] = onPage(t.rig, at, bx, by)
    return [x + (pose ? 0 : t.slide || 0), y, s.r * t.rig.scale * at.unit]
  }

  // on the phone a section has a low header: the twin looks in only to say something
  const seen = (t) => t.ready && page.visible !== false
  const paint = (t, dt) => {
    const s = t.body.state
    const show = t.wanted && seen(t)
    t.here = calm ? (show ? 1 : 0) : Math.min(1, Math.max(0, t.here + (show ? dt / .5 : -dt / .45)))
    const opacity = t.here > 0 && t.ready ? Math.max(0, 1 - scrolled / 110) : 0
    if (opacity !== t.opacity) { t.opacity = opacity; t.canvas.style.opacity = opacity }
    if (!opacity) return
    s.night = t.name === 'arcana' ? .35 + .65 * p : p
    t.body.step(dt)
    const view = place(t)
    t.body.draw(view)
  }

  const frame = (now) => {
    frameId = 0
    if (dead || document.hidden) return
    // what moves goes with the screen, what only breathes 30 times a second
    const busy = !calm && (travelling || !!twins[current]?.body.busy() || (twins[current]?.wanted && twins[current].here < 1))
    const pause = calm ? 200 : busy ? 0 : small ? 45 : 30
    if (now - last < pause) { frameId = requestAnimationFrame(frame); return }
    if (busy && now - last < 200) {
      slow = now - last > 24 ? slow + 1 : Math.max(0, slow - .5)
      if (slow > 12 && sharp < SHARP.length - 1) { sharp++; slow = 0 }
    }
    const dt = Math.min(.05, (now - last) / 1000)
    last = now
    const t = twins[current]
    if (t) {
      const held = t.ready && t.wanted && page.visible !== false && !travelling
      t.grip = calm ? (held ? 1 : 0) : Math.min(1, Math.max(0, t.grip + (held ? dt / .7 : -dt / .5)))
      if (!travelling) t.body.state.hold = t.grip >= 1
    }
    for (const x of Object.values(twins)) paint(x, dt)
    if (t?.at) {                                             // the bubble and the button are moved only when he has moved
      const key = [t.name, t.at.x0, t.at.y0, t.at.unit].map((v) => (typeof v === 'number' ? v.toFixed(1) : v)).join() + (t.opacity > .5)
      if (key !== placed) { placed = key; onPlace?.(t.name, t.at, t.rig, t.opacity) }
    }
    if (returning && (returning -= dt) <= 0) { returning = 0; if (!travelling) { t.body.setPose('base', .16) } }
    frameId = requestAnimationFrame(frame)
  }
  const wake = () => { if (!frameId && !dead) { last = performance.now(); frameId = requestAnimationFrame(frame) } }
  document.addEventListener('visibilitychange', wake)

  const other = (name) => (name === 'nexus' ? 'arcana' : 'nexus')
  const direct = (name, { pose, face, hold, here }) => {
    const t = twins[name]
    if (!t) return
    if (t.wanted && !here) onGone?.(name)               // what he was saying goes with him
    t.wanted = here && t.ready
    const s = t.body.state
    if (face && s.face !== face && s.nextFace !== face) t.body.setFace(face)
    if (pose && s.pose !== pose) {
      t.body.setPose(pose, .08)          // a catch and a release are quick
      if (hold) t.body.snap()
    }
    if (hold && !s.hold) t.body.snap()
    s.hold = hold
  }
  const land = () => {
    travelling = false
    if (twins.arcana) twins.arcana.body.state.flying = null
    current = p > .5 ? 'arcana' : 'nexus'
    const t = twins[current], away = twins[other(current)]
    if (away) { away.wanted = false; away.grip = 0 }
    if (!t) return
    t.wanted = true
    if (!t.ready) return
    t.grip = 1
    t.body.state.hold = true
    if (caught) { t.body.setPose('hug', .1); t.body.snap(); returning = .55 } else t.body.setPose('base')
    onLand(current, caught)
    caught = false
  }

  const api = {
    // the sky asks on each of its frames; `o` is where the sun and the moon would hang by themselves (units of the screen's height)
    carry(progress, o) {
      const before = p
      p = progress
      const H = page.height || window.innerHeight
      let t = twins[current]
      const unit = ([x, y, r]) => [x / H, 1 - y / H, r / H]
      if (p > .001 && p < .999) {
        const both = twins.nexus?.ready && twins.arcana?.ready
        if (!both) { if (t) t.wanted = false; travelling = true; return o }
        if (!travelling) { travelling = true; caught = false; yawned = false; toNight = before < .5; returning = 0
          water = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--water')) || H * .15
          onLeave(toNight ? 'nexus' : 'arcana') }
        if (!yawned && (toNight ? p > SLEEPY : p < 1 - SLEEPY)) { yawned = true; onSleepy(toNight ? 'nexus' : 'arcana') }
        const cast = poses(p, toNight)
        direct('nexus', cast.nexus)
        direct('arcana', cast.arcana)
        caught = toNight ? cast.arcana.hold : cast.nexus.hold
        const n = hand(twins.nexus, toNight ? (cast.nexus.hold ? null : 'throw') : cast.nexus.hold ? null : 'reach')
        const a = hand(twins.arcana, toNight ? (cast.arcana.hold ? null : 'grab') : cast.arcana.hold ? null : 'release')
        const way = flight(p, toNight, { nexus: n, arcana: a, back: hand(twins.nexus, 'wind') }, [page.width / 2, H - water * .55, n[2] * .62, H * .2])
        // near her the moon is the one she will hold, not the darker one of the sky
        const at = twins.arcana.at
        const alpha = cast.arcana.hold || !at ? 0 : Math.min(1, Math.max(0, (way.risen - .38) / .3))
        if (alpha) {
          const [x, y] = onDrawing(rigs.arcana, at, way.moon[0] - (twins.arcana.slide || 0), way.moon[1])
          twins.arcana.body.state.flying = { x, y, r: way.moon[2] / at.unit / rigs.arcana.scale, alpha }
        } else twins.arcana.body.state.flying = null
        return { s: unit(way.sun), m: unit(way.moon), held: true }
      }
      // whoever caught it holds it from this very frame; «back» of the browser changes the side at once, with no flight at all
      if (travelling || current !== (p > .5 ? 'arcana' : 'nexus')) {
        if (!travelling) onGone?.(current)
        land()
        t = twins[current]
      }
      if (!t?.ready || !t.at) return o
      const g = ease(t.grip)
      if (!g) return o
      const at = unit(hand(t))
      const free = current === 'nexus' ? o.s : o.m
      const now = free.map((v, i) => v + (at[i] - v) * g)
      return { ...o, [current === 'nexus' ? 's' : 'm']: now, held: true, bare: !t.body.state.hold }
    },
    ready: () => !!twins[current]?.ready,
    both: () => !!(twins.nexus?.ready && twins.arcana?.ready),
    setPage(next) {
      page = { ...page, ...next }
      wake()
    },
    scroll(y) { if (!page.width || page.width >= WIDE) return; scrolled = Math.max(0, y); wake() },
    // the bubble has another size
    replace() { placed = ''; const t = twins[current]; if (t?.at) onPlace?.(t.name, t.at, t.rig, t.opacity) },
    // a moment of the current twin
    act({ pose, face, then, do: what }, seconds = 6) {
      const t = twins[current]
      if (!t?.ready || travelling) return false
      if (what === 'toss' || what === 'juggle') t.body.toss(what === 'juggle' ? 2 : 1, what === 'juggle' ? 110 : 80)
      else t.body.setPose(pose || 'base')
      t.body.setFace(face || 'calm', then)
      t.body.state.crownTo = what === 'crown' && current === 'nexus' ? 1 : 0
      returning = seconds
      return true
    },
    face(face, then) { twins[current]?.body.setFace(face, then) },
    count(name, n, lit = 0) { const t = twins[name]; if (!t) return; t.body.setCount(n); t.body.setLit(lit) },
    idle(late) {
      const t = twins[current]
      if (!t?.ready || travelling || t.body.state.pose !== 'base') return
      if (late && Math.random() < .5) { t.body.setPose('yawn'); returning = 3.5; return }
      if (current === 'arcana' && Math.random() < .6) { t.body.setPose('half'); returning = 6.5 } else t.body.toss()
    },
    destroy() {
      dead = true
      cancelAnimationFrame(frameId)
      document.removeEventListener('visibilitychange', wake)
      Object.values(twins).forEach((t) => t.painter.destroy())
    },
  }

  const main = twin(current)
  if (main) {
    main.wanted = true
    prepare(main).then(async () => {
      if (dead) return
      wake()
      onReady(current)
      const second = twin(other(current))
      if (!second) return
      await prepare(second)
      await Promise.all([loadAll(main, PASSING[main.name]), loadAll(second, PASSING[second.name])])
      if (dead) return
      onReady(second.name)
      // the phone fetches the other poses when they are asked for
      if (!small) for (const t of [main, second]) for (const n of Object.keys(t.rig.files)) if (!dead) await t.painter.load(n, t.rig.urls[n]).catch(() => {})
    }).catch(() => {})
  }
  return api
}
