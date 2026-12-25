// The living sky of Zarya's site: the renderer and the shader of the Mini App (src/sky), with the sun standing behind her.
// Built apart, as one file (vite.booking.config.js), because the site itself has no build. Without it, or without WebGL, the
// page keeps its still pictures of the same sky.
import { DAY } from '../sky/palettes.js'
import { MAX_PIXELS, restMs } from '../sky/pace.js'
import { createRenderer } from '../sky/renderer.js'
import { inOutCubic } from '../sky/orbit.js'
import { wake as wakeZarya } from './alive.js'
import { DAWN_DARK, drawSparks, makeSparks, sunBehind } from './scene.js'

const CHANGE = 1600
const AWAY = [-9, -9, .1]                       // the moon of the shader is not in this sky

function start(root) {
  const canvas = document.createElement('canvas')
  const fx = document.createElement('canvas')
  canvas.className = 'live-sky'
  fx.className = 'live-sky'
  for (const c of [canvas, fx]) c.setAttribute('aria-hidden', 'true')
  document.getElementById('night').after(canvas, fx)

  const calm = window.matchMedia('(prefers-reduced-motion: reduce)').matches
  const body = root.querySelector('.body')
  const pen = fx.getContext('2d')
  const sparks = makeSparks(window.innerWidth > 900 ? 150 : 80)
  const light = DAY[0]
  const colours = new Float32Array(light)
  const none = new Float32Array(27)
  let W = 1, H = 1, quality = 1, late = 0, timer = 0, frame = 0
  let eve = root.classList.contains('pm') ? 1 : 0
  let turn = null
  const renderer = createRenderer(canvas, () => wake())

  const size = () => {
    const box = canvas.getBoundingClientRect()
    W = Math.max(1, box.width)
    H = Math.max(1, box.height)
    const k = Math.min(window.devicePixelRatio || 1, 1.35, Math.sqrt(MAX_PIXELS / (W * H))) * quality
    canvas.width = Math.max(1, W * k | 0)
    canvas.height = Math.max(1, H * k | 0)
    const f = Math.min(window.devicePixelRatio || 1, 2)
    fx.width = W * f | 0
    fx.height = H * f | 0
    pen?.setTransform(f, 0, 0, f, 0, 0)
    wake()
  }

  const wake = () => {
    if (document.hidden || frame) return
    clearTimeout(timer)
    frame = requestAnimationFrame(draw)
  }

  function draw(t) {
    frame = 0
    if (document.hidden) return
    let swell = 0
    if (turn) {
      const k = calm ? 1 : Math.min(1, Math.max(0, t - turn.at) / CHANGE)
      eve = turn.from + (turn.to - turn.from) * inOutCubic(k)
      swell = Math.sin(Math.PI * k)
      if (k >= 1) turn = null
    }
    for (let i = 0; i < 27; i++) colours[i] = light[i] + (DAWN_DARK[i] - light[i]) * eve
    canvas.style.opacity = fx.style.opacity = renderer.ready ? 1 : 0
    if (renderer.ready) {
      const time = calm ? 20 : (t / 1000) % 4000
      const box = body.getBoundingClientRect()
      const top = canvas.getBoundingClientRect().top
      const sun = sunBehind({ left: box.left, top: box.top - top, width: box.width, height: box.height }, H, swell)
      const began = performance.now()
      renderer.draw({ time, p: 0, orbit: { s: sun, m: AWAY }, weather: [0, 0, 0, 0], day: colours, night: none })
      if (pen) drawSparks(pen, sparks, { W, H, time, eve, sun })
      // a weak graphics card: the sky coarsens itself, once and again, and never gets in the way of the page
      if (performance.now() - began > 24 && ++late > 8 && quality > .5) { quality *= .75; late = 0; size() }
    }
    if (turn) wake()
    else timer = setTimeout(wake, restMs({ width: W, falling: false, calm }) - 8)
  }

  new MutationObserver(() => {
    const to = root.classList.contains('pm') ? 1 : 0
    if (to === (turn ? turn.to : eve)) return
    turn = { from: eve, to, at: performance.now() }
    wake()
  }).observe(root, { attributes: true, attributeFilter: ['class'] })
  window.addEventListener('resize', size)
  document.addEventListener('visibilitychange', () => {
    if (!document.hidden) return wake()
    clearTimeout(timer)
    cancelAnimationFrame(frame)
    frame = 0
  })
  size()
}

const root = document.getElementById('root')
if (root) {
  start(root)
  wakeZarya(root)
}
