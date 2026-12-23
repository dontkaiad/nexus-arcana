// Glass without backdrop-filter: the sky under a card is computed into a canvas of a few pixels
// and stretched; the card's tint is mixed in here too. Pure functions, ported from the reference.
import { DUSK } from '../sky/palettes.js'
import { orbit, smooth } from '../sky/orbit.js'

// what stays the same for all cards of one frame
export function prepare(sky) {
  const { p, day: D, night: N, weather, width, height } = sky
  const day = 1 - smooth(.04, .46, p)
  const nt = smooth(.5, .95, p)
  const dk = Math.max(0, 1 - day - nt)
  const lut = new Float32Array(65 * 3)
  const ramp = (a, t, n) => {
    const g = (i) => a[i * 3 + n]
    return t < .22 ? g(0) + (g(1) - g(0)) * t / .22
      : t < .58 ? g(1) + (g(2) - g(1)) * (t - .22) / .36
      : g(2) + (g(3) - g(2)) * (t - .58) / .42
  }
  for (let i = 0; i < 65; i++) {
    for (let n = 0; n < 3; n++) lut[i * 3 + n] = ramp(D, i / 64, n) * day + ramp(DUSK.sky, i / 64, n) * dk + ramp(N, i / 64, n) * nt
  }
  const mix = (row, dusk) => [0, 1, 2].map((n) => D[row * 3 + n] * day + dusk[n] * dk + N[row * 3 + n] * nt)
  const e = smooth(0, .45, p)
  return {
    o: orbit(p, width, height), lut, width, height, weather, night: N,
    near: mix(5, DUSK.near), water: mix(6, DUSK.water), cloud: mix(7, DUSK.cloud),
    sun: [0, 1, 2].map((n) => D[24 + n] * (1 - e) + DUSK.sun[n] * e),
    sunOn: 1 - smooth(.47, .56, p), moonGlow: smooth(.4, .8, p),
    saturation: nt > .5 ? 1.3 : 1.55,
    fog: [0, 1, 2].map((n) => (D[21 + n] * .45 + .76 * .55) * day + .55 * dk + (N[21 + n] * .4 + .4 * .6) * nt),
  }
}

export const gridSize = (rect) => [Math.max(4, Math.ceil(rect.width / 18)), Math.max(4, Math.ceil(rect.height / 14))]

// fills RGBA `out` (w×h) for a card at `rect` (viewport pixels). `tint`: { g, ga, gb, dim? }.
export function paintGlass(out, w, h, rect, f, tint) {
  const { o, lut, night: N, width: W, height: H } = f
  const cloudMix = f.weather[0] * .35
  const fogMix = f.weather[3] * .6
  const c = [0, 0, 0]
  let i = 0
  for (let y = 0; y < h; y++) {
    let Y = 1 - (rect.top + (y + .5) / h * rect.height) / H
    const wet = Y < .15
    const depth = wet ? (.15 - Y) / .15 : 0
    if (wet) Y = .15 + (.15 - Y) * 2.1
    const t = Math.min(1, Math.max(0, (Y - .15) / .85))
    const q = t * 64, a = q | 0, fr = q - a, A = a * 3, B = Math.min(64, a + 1) * 3
    const hills = 1 - smooth(0, .075, Y - .15)
    for (let x = 0; x < w; x++) {
      const X = (rect.left + (x + .5) / w * rect.width) / H
      const ds = Math.hypot(X - o.s[0], Y - o.s[1])
      const dm = Math.max(0, Math.hypot(X - o.m[0], Y - o.m[1]) - o.m[2])
      const gs = f.sunOn * Math.min(.96, Math.exp(-ds * 4.6) * .62 + Math.exp(-Math.max(ds - o.s[2], 0) * 16) * .55)
      const gm = f.moonGlow * (Math.exp(-dm * 9) * .4 + Math.exp(-dm * 2.4) * .13)
      for (let n = 0; n < 3; n++) {
        let v = lut[A + n] * (1 - fr) + lut[B + n] * fr
        v += (f.sun[n] - v) * gs
        v += N[24 + n] * N[24 + n] * gm
        v += (f.cloud[n] * .8 - v) * cloudMix * t
        v += (f.near[n] - v) * hills * .8
        if (wet) v += (f.water[n] - v) * (.3 + depth * .4)
        v += (f.fog[n] - v) * fogMix
        c[n] = v
      }
      const grey = (c[0] + c[1] + c[2]) / 3
      const alpha = tint.ga + (tint.gb - tint.ga) * ((x + .5) / w + (y + .5) / h) / 2
      for (let n = 0; n < 3; n++) {
        const sky = Math.max(0, Math.min(255, (grey + (c[n] - grey) * f.saturation) * 255 * (tint.dim ?? 1)))
        out[i++] = sky + (tint.g[n] - sky) * alpha
      }
      out[i++] = 255
    }
  }
}
