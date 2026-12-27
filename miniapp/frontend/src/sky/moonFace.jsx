// The moon as it is on a day: the same drawing that hangs in the sky (sky/renderer.js), lit from the side of its phase.
import { useEffect, useRef, useSyncExternalStore } from 'react'

const MAP = 512
let map = null                          // the sky draws its moon once; until then the disc is plain
const waiting = new Set()
export const setMoonMap = (pixels) => { map = pixels; waiting.forEach((f) => f()) }
const watch = (f) => { waiting.add(f); return () => waiting.delete(f) }

// how much light falls on a point of the disc, 0..1; `turn`: 0 a new moon, .25 the first quarter (its right side), .5 a full one
export function lightAt(u, v, turn, rough = 0) {
  const z = Math.sqrt(Math.max(0, 1 - u * u - v * v))
  const a = turn * 2 * Math.PI
  const d = u * Math.sin(a) - z * Math.cos(a) + rough
  const k = Math.min(1, Math.max(0, (d + .04) / .3))
  return k * k * (3 - 2 * k)
}

function paint(canvas, turn) {
  const n = canvas.width
  const x = canvas.getContext('2d')
  if (!x) return
  const image = x.createImageData(n, n)
  const A = image.data
  for (let y = 0, i = 0; y < n; y++) {
    for (let X = 0; X < n; X++, i += 4) {
      const u = (X + .5) / n * 2 - 1, v = 1 - (y + .5) / n * 2
      const alpha = Math.min(1, Math.max(0, (1 - Math.hypot(u, v)) * n / 2.4))
      if (!alpha) continue
      const j = map ? ((((v * .49 + .5) * MAP) | 0) * MAP + (((u * .49 + .5) * MAP) | 0)) * 4 : -1
      const [r, g, b] = j < 0 ? [170, 170, 185] : [map[j], map[j + 1], map[j + 2]]
      const lit = lightAt(u, v, turn, j < 0 ? 0 : (g / 255 - .5) * .22)
      const k = .13 + 1.12 * lit                          // the dark side is seen a little, as with the naked eye
      A[i] = Math.min(255, r * k * (.72 + .28 * lit) + 6)
      A[i + 1] = Math.min(255, g * k * (.8 + .2 * lit) + 9)
      A[i + 2] = Math.min(255, b * k * 1.06 + 22 * (1 - lit))
      A[i + 3] = alpha * 255
    }
  }
  x.putImageData(image, 0, 0)
}

export function MoonFace({ turn, size, className = '' }) {
  const ref = useRef(null)
  const drawn = useSyncExternalStore(watch, () => map)
  const pixels = Math.round(size * Math.min(2, window.devicePixelRatio || 1))
  useEffect(() => { paint(ref.current, turn) }, [turn, pixels, drawn])
  return <canvas ref={ref} width={pixels} height={pixels} className={`moon-face ${className}`} style={{ width: size, height: size }} aria-hidden="true" />
}
