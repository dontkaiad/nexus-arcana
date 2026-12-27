// The state of the sky lives here, outside React: an animation frame never renders the app.
// React is told only when the transition passes its middle (`onNight`).
import { shoreAt } from './shore.js'
import { palette } from '../tokens.js'
import { pace } from '../twins/pass.js'
import { paintDisc } from './disc.js'
import { inOutCubic, orbit, smooth } from './orbit.js'
import { MAX_PIXELS, restMs } from './pace.js'
import { DAY, NIGHT } from './palettes.js'
import { drawPrecip, fitCanvas, makeFlakes } from './precip.js'
import { createRenderer } from './renderer.js'
import { drawWater } from './water.js'
import { weatherVector } from './weather.js'

const TRANSITION = 1900
const HAND_TO_HAND = 5200        // the twins throw and catch (twins/pass.js)

export function createSky({ sky, fx, sea, disc, orb }, { night, scene, content, header, onNight, carrier }) {
  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  let current = scene
  let isNight = night
  let p = night ? 1 : 0
  const cD = new Float32Array(DAY[current.dayPhase])
  const cN = new Float32Array(NIGHT[current.nightPhase])
  const cW = weatherVector(current.weather)
  const flakes = makeFlakes()
  const fxc = fx.getContext('2d')
  const seac = sea.getContext('2d')
  const water = { full: 1, strip: 1 }

  let width = 0, height = 0, quality = 1, slow = 0, fast = 0
  let dirty = true, last = 0, scrolledAt = 0, easing = false, precipOn = false, wasCovered = false
  let anim = null, drag = null, discKey = '', frameId = 0, timer = 0, suppressClick = false

  // something changed: draw on the next frame, not when the rest timer fires
  const touch = () => { dirty = true; wake() }
  const renderer = createRenderer(sky, () => { discKey = ''; fallbackKey = ''; touch() })
  // a window over the sky appears or goes: the sun and the moon move out of its way on the next frame
  const screens = new MutationObserver(touch)
  screens.observe(document.body, { childList: true })

  // measured on the canvas that draws the sea, not in `vh`: inside Telegram on Android the two differ
  const shore = () => {
    const box = sky.getBoundingClientRect()
    water.full = box.height
    water.strip = shoreAt(box.width, box.height) * box.height
    document.documentElement.style.setProperty('--shore', `${Math.round(box.bottom - water.strip)}px`)
    document.documentElement.style.setProperty('--water', `${Math.round(water.strip)}px`)
  }

  const size = () => {
    width = window.innerWidth
    height = window.innerHeight
    const k = Math.min(window.devicePixelRatio || 1, 1.35, Math.sqrt(MAX_PIXELS / (width * height))) * quality
    sky.width = Math.max(1, width * k | 0)
    sky.height = Math.max(1, height * k | 0)
    shore()
    touch()
  }

  // colours and weather drift towards the scene instead of jumping
  const ease = () => {
    let most = 0
    const step = (now, target) => {
      for (let i = 0; i < now.length; i++) {
        const d = target[i] - now[i]
        now[i] += calm ? d : d * .07
        most = Math.max(most, Math.abs(d))
      }
    }
    step(cD, DAY[current.dayPhase])
    step(cN, NIGHT[current.nightPhase])
    step(cW, weatherVector(current.weather))
    return most > .004
  }

  // without WebGL: a still gradient of the same colours on the page itself. The canvas is hidden:
  // a canvas whose context is lost is painted white and would cover it.
  let fallbackKey = ''
  const fallback = () => {
    const row = p < .5 ? cD : cN
    const rgb = (i) => `rgb(${[0, 1, 2].map((n) => Math.round(row[i * 3 + n] * 255)).join(',')})`
    const key = [0, 1, 2, 3].map(rgb).join()
    if (key === fallbackKey) return
    fallbackKey = key
    sky.style.visibility = sea.style.visibility = 'hidden'
    document.body.style.background = `linear-gradient(to top, ${rgb(0)} 0%, ${rgb(1)} 22%, ${rgb(2)} 58%, ${rgb(3)} 100%) fixed`
  }

  const sink = () => {
    // with the twins on the page the cards do not travel: the old ones dissolve where they stand, the new ones are there
    // before the sun or the moon is caught
    const still = !!carrier?.current?.both()
    document.documentElement.classList.toggle('passing', still && p > .02 && p < .98)
    const k = still ? smooth(.03, .16, Math.min(p, 1 - p)) : smooth(.015, .2, Math.min(p, 1 - p))
    // only while moving: a transform would capture `position: fixed` children of the screen
    if (content.current) {
      content.current.style.transform = k && !still ? `translateY(${k * height * .95}px)` : ''
      content.current.style.opacity = k && still ? String(1 - k) : ''
      content.current.style.pointerEvents = k > .5 ? 'none' : ''
    }
    if (header.current) header.current.style.opacity = k ? String(1 - k) : ''
  }

  const place = (o) => {
    sink()
    const [x, y, r] = p < .5 ? o.s : o.m
    const d = Math.max(44, r * height * 2.3)
    if (!drag) {
      orb.style.left = `${x * height}px`
      orb.style.top = `${(1 - y) * height}px`
      orb.style.width = orb.style.height = `${d}px`
    }
  }

  const restDisc = (o) => {
    const moon = p >= .5
    const key = `${moon}|${current.dayPhase}${current.nightPhase}|${renderer.ready}`
    if (key !== discKey) { discKey = key; paintDisc(disc, moon, moon ? cN : cD, renderer.moon, renderer.ready) }
    const [x, y, r] = moon ? o.m : o.s
    const d = `${r * height * 2}px`
    Object.assign(disc.style, { left: `${x * height}px`, top: `${(1 - y) * height}px`, width: d, height: d, opacity: String(1 - cW[0] * .6 - cW[3] * .35) })
  }

  const fall = (seconds) => {
    const on = cW[1] > .02 || cW[2] > .02
    if (!on && !precipOn) return
    precipOn = on
    const state = { snow: cW[1], rain: cW[2], time: calm ? 7 : seconds, W: width, H: height }
    if (fxc) {
      fitCanvas(fxc, width, height)
      drawPrecip(fxc, flakes, state, 0, 0, width, height, 1)
    }
  }

  const announce = () => {
    const next = p >= .5
    if (next === isNight) return
    isNight = next
    onNight(next)
  }

  // one loop: rAF while something moves, a timer at rest, nothing at all in a background tab
  const wake = () => {
    if (document.hidden || frameId) return
    clearTimeout(timer)
    frameId = requestAnimationFrame(frame)
  }
  const stop = () => {
    clearTimeout(timer)
    cancelAnimationFrame(frameId)
    frameId = 0
  }
  const next = () => {
    if (document.hidden) return
    if (anim || drag || easing || dirty) { wake(); return }
    // the frame is drawn on the screen's tick after the timer: asking a little early keeps the tick that was meant
    timer = setTimeout(wake, restMs({ width, falling: precipOn, calm }) - 8)
  }

  const frame = (t) => {
    frameId = 0
    if (document.hidden) return
    const busy = !!(anim || drag)
    // while the page scrolls the sky stands still, what falls from it does not
    if (!busy && !dirty && t - scrolledAt < 160) {
      fall(t / 1000)
      if (precipOn) frameId = requestAnimationFrame(frame)
      else timer = setTimeout(wake, 160)
      return
    }
    const dt = t - last
    last = t
    if (anim) {
      const k = Math.min(1, Math.max(0, t - anim.start) / anim.duration)
      p = anim.from + (anim.to - anim.from) * (anim.hands ? pace(k) : inOutCubic(k))
      if (k >= 1) {
        anim = null
        dirty = true
        // coarsened during the transition and fast again by its end: the sky gets its sharpness back
        if (quality < 1 && fast >= 20) { quality = 1; size() }
      }
    }
    const moving = ease()
    if (moving || easing) dirty = true
    easing = moving
    fall(t / 1000)
    // a full-screen window has its own header: the sun and the moon wait above the frame
    const covered = !!document.querySelector('.sky-window')
    if (covered !== wasCovered) { wasCovered = covered; dirty = true }
    let o = orbit(p, width, height)
    // the sun and the moon are in the hands of the twins, when the twins are here
    if (!covered && carrier?.current) o = carrier.current.carry(p, o)
    if (covered) { o.s = [o.s[0], o.s[1] + 3, o.s[2]]; o.m = [o.m[0], o.m[1] + 3, o.m[2]] }
    if (!o.held && (p < .001 || p > .999) && !anim && !drag && !moving) restDisc(o)
    else disc.style.opacity = '0'
    if (busy || dirty || o.held) place(o)
    dirty = false
    announce()
    if (!renderer.ready) { fallback(); next(); return }
    if (fallbackKey) { fallbackKey = ''; sky.style.visibility = sea.style.visibility = ''; document.body.style.background = '' }
    const time = calm ? 20 : (t / 1000) % 4000
    renderer.draw({ time, p, orbit: o, weather: cW, day: cD, night: cN })
    // in the same task as the draw: the WebGL buffer is readable only until the frame is shown
    if (seac) drawWater(seac, sky, { width, water, time })
    // the sky coarsens itself when frames are slow
    if (busy && dt > 0 && dt < 400) {
      if (dt > 21) {
        fast = 0
        if (++slow > 5 && quality > .55) { quality = Math.max(.52, quality * .78); slow = 0; size() }
      } else {
        fast++
        if (slow) slow -= .5
      }
    }
    next()
  }

  const animate = (to, { from = p, duration, delay = 0 } = {}) => {
    const hands = !!carrier?.current?.both()
    duration ??= hands ? HAND_TO_HAND * Math.max(.25, Math.abs(to - from)) : TRANSITION
    p = from
    anim = { from, to, hands, duration: calm ? 1 : duration, start: performance.now() + (calm ? 0 : delay) }
    touch()
  }

  // the sun and the moon: a press switches (a native button: keyboard and screen readers too), a drag pulls
  const swipes = (on) => {
    const app = window.Telegram?.WebApp
    try { on ? app?.enableVerticalSwipes?.() : app?.disableVerticalSwipes?.() } catch { /* старый клиент */ }
  }
  const down = (e) => {
    orb.setPointerCapture(e.pointerId)
    swipes(false)
    drag = { x: e.clientX, y: e.clientY, p, moved: 0 }
    suppressClick = false
    anim = null
    wake()
  }
  const move = (e) => {
    if (!drag) return
    drag.moved = Math.max(drag.moved, Math.abs(e.clientY - drag.y) + Math.abs(e.clientX - drag.x))
    if (drag.moved <= 6) return
    const k = (e.clientY - drag.y) / height
    p = Math.min(1, Math.max(0, drag.p < .5 ? drag.p + k * .95 : drag.p - k * .95))
  }
  const up = () => {
    if (!drag) return
    const d = drag
    drag = null
    swipes(true)
    if (d.moved <= 6) return
    suppressClick = true
    animate(d.p < .5 ? (p > .2 ? 1 : 0) : (p < .8 ? 0 : 1))
  }
  const click = () => {
    if (suppressClick) { suppressClick = false; return }
    animate(p < .5 ? 1 : 0)
  }

  const scroll = (e) => {
    const page = !!e.target.classList?.contains('app-scroll')
    if (page) {
      scrolledAt = performance.now()
      orb.style.pointerEvents = e.target.scrollTop > 60 ? 'none' : ''
    }
    // the sleeping loop wakes, so that the rain does not freeze under a moving page
    if (precipOn && !frameId) wake()
  }

  // the button lies over the scroller: a wheel on it still scrolls the page
  const wheel = (e) => document.querySelector('.app-scroll')?.scrollBy(0, e.deltaY)
  const resize = () => size()
  const visibility = () => { if (document.hidden) stop(); else touch() }
  const pointer = [['pointerdown', down], ['pointermove', move], ['pointerup', up], ['pointercancel', up], ['click', click], ['wheel', wheel]]
  pointer.forEach(([n, f]) => orb.addEventListener(n, f))
  document.addEventListener('scroll', scroll, { capture: true, passive: true })
  window.addEventListener('resize', resize)
  window.addEventListener('focus', wake)
  document.addEventListener('visibilitychange', visibility)
  size()
  document.fonts?.ready.then(touch)

  return {
    setScene(next) { current = next; discKey = ''; touch() },
    goTo(toNight) { animate(toNight ? 1 : 0) },
    jump(toNight) { anim = null; p = toNight ? 1 : 0; isNight = toNight; touch() },
    rise({ from, to, duration, delay }) { animate(to, { from, duration, delay }) },
    destroy() {
      stop()
      window.removeEventListener('focus', wake)
      document.removeEventListener('visibilitychange', visibility)
      pointer.forEach(([n, f]) => orb.removeEventListener(n, f))
      document.removeEventListener('scroll', scroll, { capture: true })
      window.removeEventListener('resize', resize)
      screens.disconnect()
      renderer.destroy()
    },
  }
}
