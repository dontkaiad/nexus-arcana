// Puts a background canvas under every `.glass` that is on screen, wherever it scrolls (page, sheet,
// full-screen window): the colours are computed from viewport coordinates. Cards off screen have no canvas.
import { gridSize, paintGlass } from './compute.js'
import { drawPrecip, fitCanvas } from '../sky/precip.js'

const OWN = new Set(['glass-bg', 'glass-fx'])
const isOwn = (node) => OWN.has(node.className)

export function createGlass(onChange) {
  const known = new WeakSet()
  const visible = new Set()

  const strip = (el) => {
    el._glassBg?.remove()
    el._glassFx?.remove()
    el._glassBg = el._glassFx = null
  }

  const seen = new IntersectionObserver((entries) => {
    for (const e of entries) {
      if (e.isIntersecting && e.target.isConnected) visible.add(e.target)
      else { visible.delete(e.target); strip(e.target) }
    }
    onChange()
  }, { rootMargin: '80px 0px' })

  const scan = () => {
    for (const el of document.querySelectorAll('.glass')) {
      if (!known.has(el)) { known.add(el); seen.observe(el) }
    }
  }

  const mutations = new MutationObserver((list) => {
    const ours = list.every((m) => m.type === 'childList' && [...m.addedNodes, ...m.removedNodes].every(isOwn))
    if (ours) return
    scan()
    onChange()
  })
  mutations.observe(document.body, { childList: true, subtree: true, characterData: true })
  scan()

  const canvasOf = (el, key, className) => {
    let c = el[key]
    if (!c || c.parentNode !== el) {
      c = el[key] = document.createElement('canvas')
      c.className = className
      c.setAttribute('aria-hidden', 'true')
      el.append(c)
    }
    return c
  }

  return {
    paint(frame, tint) {
      for (const el of visible) {
        const rect = el.getBoundingClientRect()
        if (!rect.width || !rect.height) continue
        const c = canvasOf(el, '_glassBg', 'glass-bg')
        const [w, h] = gridSize(rect)
        if (c.width !== w || c.height !== h || !c._data) {
          c.width = w
          c.height = h
          c._ctx = c.getContext('2d')
          c._data = c._ctx?.createImageData(w, h)
        }
        if (!c._data) continue
        // a layer over text takes more of the card's tone
        paintGlass(c._data.data, w, h, rect, frame, el.dataset.dense === undefined ? tint : { ...tint, ga: Math.max(tint.ga, .8), gb: Math.max(tint.gb, .74) })
        c._ctx.putImageData(c._data, 0, 0)
      }
    },
    precip(flakes, state, k) {
      const on = state.snow > .02 || state.rain > .02
      for (const el of visible) {
        if (!on) { el._glassFx?.remove(); el._glassFx = null; continue }
        const rect = el.getBoundingClientRect()
        if (rect.bottom < 0 || rect.top > state.H) continue
        const x = canvasOf(el, '_glassFx', 'glass-fx').getContext('2d')
        if (!x) continue
        fitCanvas(x, rect.width, rect.height)
        drawPrecip(x, flakes, state, rect.left, rect.top, rect.width, rect.height, k)
      }
    },
    destroy() {
      mutations.disconnect()
      seen.disconnect()
      for (const el of document.querySelectorAll('.glass')) strip(el)
      visible.clear()
    },
  }
}
