// What is Zarya's own in the sky: the colours of the dark dawn, where her sun stands, the sparks in the air.

// the same nine triples as src/sky/palettes.js
export const DAWN_DARK = [.99, .66, .44, .80, .42, .46, .33, .24, .50, .07, .09, .25, .30, .21, .42, .07, .07, .19, .22, .18, .38, .86, .52, .52, .99, .64, .42]

// The sun stands behind her head, whatever the window: from her box in pixels to the shader's units (window heights, y up).
export function sunBehind(box, H, swell = 0) {
  return [(box.left + box.width / 2) / H, 1 - (box.top + box.height * .27) / H, box.width * .39 * (1 + swell * .09) / H]
}

export function makeSparks(count = 90, random = Math.random) {
  return Array.from({ length: count }, (_, i) => ({ x: random(), y: random(), z: random(), s: random() * 6.3, star: i % 7 === 0 }))
}

function star(c, x, y, r) {
  c.beginPath()
  c.moveTo(x, y - r)
  c.quadraticCurveTo(x, y, x + r, y)
  c.quadraticCurveTo(x, y, x, y + r)
  c.quadraticCurveTo(x, y, x - r, y)
  c.quadraticCurveTo(x, y, x, y - r)
  c.fill()
}

// a falling star every so often, only in the dark dawn: → null or { x, y, k } in shares of the window
const EVERY = 11
export function fallingStar(time) {
  const n = Math.floor(time / EVERY)
  const k = (time - n * EVERY) / 1.1
  if (k >= 1) return null
  const r = (n * 137 % 100) / 100
  return { x: .32 + r * .6, y: .05 + (n * 61 % 100) / 100 * .14, k }
}

// Light dawn: golden dust rises from the water. Dark dawn: stars come out above, the dust turns into embers.
export function drawSparks(c, sparks, { W, H, time, eve, sun }) {
  c.clearRect(0, 0, W, H)
  const sx = sun[0] * H
  const sy = (1 - sun[1]) * H
  c.fillStyle = '#fff'
  if (eve > .02) {
    for (const f of sparks) {
      const x = f.x * W
      const y = f.y * H * .5
      if (Math.hypot(x - sx, y - sy) < sun[2] * H * 1.25) continue
      const blink = .55 + .45 * Math.sin(time * (.7 + f.z * 1.6) + f.s * 9)
      c.globalAlpha = eve * blink * (.3 + f.z * .7) * (1 - y / (H * .55))
      if (f.star) star(c, x, y, 4 + f.z * 7)
      else { c.beginPath(); c.arc(x, y, .5 + f.z * .9, 0, 7); c.fill() }
    }
    const fall = fallingStar(time)
    if (fall) {
      const x = (fall.x - fall.k * .16) * W
      const y = (fall.y + fall.k * .13) * H
      const tail = c.createLinearGradient(x, y, x + W * .075, y - H * .061)
      tail.addColorStop(0, 'rgba(255,240,220,.95)')
      tail.addColorStop(1, 'rgba(255,240,220,0)')
      c.globalAlpha = eve * Math.sin(Math.PI * fall.k)
      c.strokeStyle = tail
      c.lineWidth = 1.8
      c.lineCap = 'round'
      c.beginPath()
      c.moveTo(x, y)
      c.lineTo(x + W * .075, y - H * .061)
      c.stroke()
    }
  }
  const warm = `255,${Math.round(236 - 40 * eve)},${Math.round(178 - 40 * eve)}`
  for (const f of sparks) {
    if (f.z < .35) continue
    const way = (f.y + time * (.009 + f.z * .014)) % 1          // 0 at the water, 1 where it goes out
    const x = f.x * W + Math.sin(time * .5 + f.s) * 16 * f.z
    const y = H * (1.02 - way * .86)
    const r = (f.star ? 3.2 : 1.1) + f.z * (f.star ? 3.6 : 1.5)
    c.globalAlpha = Math.sin(Math.PI * way) * (.35 + .5 * f.z) * (.6 + .4 * Math.sin(time * 1.7 + f.s * 5))
    c.fillStyle = `rgb(${warm})`
    if (f.star) star(c, x, y, r * 1.5)
    else {
      const g = c.createRadialGradient(x, y, 0, x, y, r * 2.6)
      g.addColorStop(0, `rgba(${warm},1)`)
      g.addColorStop(.35, `rgba(${warm},.55)`)
      g.addColorStop(1, `rgba(${warm},0)`)
      c.fillStyle = g
      c.beginPath()
      c.arc(x, y, r * 2.6, 0, 7)
      c.fill()
    }
  }
  c.globalAlpha = 1
}
