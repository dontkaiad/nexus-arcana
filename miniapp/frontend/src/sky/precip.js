// Precipitation: the same particles are drawn over the sky and inside the cards, under the text.
export function makeFlakes(count = 120) {
  return Array.from({ length: count }, () => ({ x: Math.random(), y: Math.random(), z: Math.random(), s: Math.random() * 6.3 }))
}

// draws the part of the screen at (ox, oy, w, h); W×H is the whole screen, `k` dims it
export function drawPrecip(c, flakes, { snow, rain, time: t, W, H }, ox, oy, w, h, k) {
  if (snow > .02) {
    c.fillStyle = '#fff'
    for (const f of flakes) {
      const r = 1.2 + f.z * 3
      const x = ((f.x * W + Math.sin(t * .6 + f.s) * 18 * (.4 + f.z)) % W) - ox
      const y = ((f.y * (H + 40) + t * (26 + f.z * 62)) % (H + 40)) - 20 - oy
      if (x < -6 || y < -6 || x > w + 6 || y > h + 6) continue
      c.globalAlpha = snow * k * (.45 + f.z * .55)
      c.beginPath()
      c.arc(x, y, r, 0, 7)
      c.fill()
    }
  }
  if (rain > .02) {
    c.strokeStyle = '#eafcff'
    c.lineCap = 'round'
    for (const f of flakes) {
      const l = 12 + f.z * 20
      const span = H + 80
      const y = ((f.y * span + t * (520 + f.z * 420)) % span) - 40 - oy
      const x = f.x * (W + 60) - (y + oy) * .09 - ox
      if (x < -6 || y < -l || x > w + 6 || y > h + 6) continue
      c.globalAlpha = rain * k * (.25 + f.z * .4)
      c.lineWidth = .8 + f.z * .9
      c.beginPath()
      c.moveTo(x, y)
      c.lineTo(x - l * .09, y + l)
      c.stroke()
    }
  }
  c.globalAlpha = 1
}

export function fitCanvas(c, w, h) {
  w = Math.round(w)
  h = Math.round(h)
  if (c.canvas.width !== w || c.canvas.height !== h) { c.canvas.width = w; c.canvas.height = h }
  c.setTransform(1, 0, 0, 1, 0, 0)
  c.clearRect(0, 0, w, h)
}
