// The sea in front of the page. A strip of the sky's own frame is laid over the cards with a moving water line on top,
// so a card goes under the water instead of fading out: seen through it near the line, gone deeper down.
// Nothing is computed per card and the page is not masked, so frosted glass keeps the real sky behind it.
const LINE = .86 // the water line inside the strip that starts at the shore: a little nearer than the far shore
const DEEP = .5 // by this share of the way to the bottom edge nothing is seen through

export const waveAt = (x, t) => Math.sin(x * .011 + t * .55) * 3.2 + Math.sin(x * .027 - t * .8) * 1.7 + Math.sin(x * .006 + t * .23) * 2.6

export function drawWater(ctx, sky, { width, water, time }) {
  const { canvas } = ctx
  const k = sky.height / (water.full || 1)
  const w = sky.width
  const h = Math.max(1, Math.round(water.strip * k))
  if (canvas.width !== w || canvas.height !== h) { canvas.width = w; canvas.height = h }
  const s = w / width
  const top = h * (1 - LINE)
  ctx.globalCompositeOperation = 'copy'
  ctx.drawImage(sky, 0, sky.height - h, w, h, 0, 0, w, h)

  // under the line the water thickens with depth; above it there is none
  const end = top + (h - top) * DEEP
  const g = ctx.createLinearGradient(0, top - 7 * s, 0, end)
  g.addColorStop(0, 'rgba(0,0,0,.5)')
  g.addColorStop(.35, 'rgba(0,0,0,.76)')
  g.addColorStop(1, '#000')
  const line = () => {
    ctx.beginPath()
    for (let x = 0; x <= width + 12; x += 12) ctx.lineTo(x * s, top + waveAt(x, time) * s)
  }
  ctx.globalCompositeOperation = 'destination-in'
  line()
  ctx.lineTo(w + 12 * s, h)
  ctx.lineTo(0, h)
  ctx.closePath()
  ctx.fillStyle = g
  ctx.fill()

  // the light on the edge of the water
  ctx.globalCompositeOperation = 'source-over'
  line()
  ctx.strokeStyle = 'rgba(255,255,255,.32)'
  ctx.lineWidth = 1.2 * s
  ctx.stroke()
}
