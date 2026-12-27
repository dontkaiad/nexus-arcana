// The drawing of the moon the sky makes once, kept for whoever draws a moon of its own (moonFace.jsx). Plain: the booking site has no React.
export const MAP = 512
let map = null                          // the sky draws its moon once; until then the disc is plain
const waiting = new Set()
export const setMoonMap = (pixels) => { map = pixels; waiting.forEach((f) => f()) }
export const watch = (f) => { waiting.add(f); return () => waiting.delete(f) }

// how much light falls on a point of the disc, 0..1; `turn`: 0 a new moon, .25 the first quarter (its right side), .5 a full one
export function lightAt(u, v, turn, rough = 0) {
  const z = Math.sqrt(Math.max(0, 1 - u * u - v * v))
  const a = turn * 2 * Math.PI
  const d = u * Math.sin(a) - z * Math.cos(a) + rough
  const k = Math.min(1, Math.max(0, (d + .04) / .3))
  return k * k * (3 - 2 * k)
}
export const moonMap = () => map
