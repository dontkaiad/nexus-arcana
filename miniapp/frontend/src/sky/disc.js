// At rest a sharp disc lies over the sky: however much the phone coarsens the sky, the sun and the moon stay crisp.
const SIZE = 384

export function paintDisc(canvas, night, colors, moon, hasMoon) {
  const x = canvas.getContext('2d')
  if (!x) return
  const image = x.createImageData(SIZE, SIZE)
  const A = image.data
  const D = colors
  const mix = (a, b, t) => a + (b - a) * t
  let i = 0
  for (let y = 0; y < SIZE; y++) {
    for (let X = 0; X < SIZE; X++, i += 4) {
      const u = (X + .5) / SIZE * 2 - 1
      const v = 1 - (y + .5) / SIZE * 2
      const l = Math.hypot(u, v)
      const alpha = Math.min(1, Math.max(0, (1 - l) * SIZE / 2.6))
      if (!alpha) continue
      if (night && hasMoon) {
        const j = ((((v * .49 + .5) * 512) | 0) * 512 + (((u * .49 + .5) * 512) | 0)) * 4
        const lit = moon[j + 3] / 255
        for (let q = 0; q < 3; q++) A[i + q] = Math.min(255, mix(moon[j + q] / 255 * 1.5 * D[24 + q] * 1.12, D[6 + q] * 1.3, .2 * (1 - lit) + .1) * 255)
      } else {
        const z = Math.pow(Math.sqrt(Math.max(0, 1 - l * l)), .7)
        const edge = night ? [.8, .82, .9] : [1, .86, .62]
        const core = [1, .97, .84]
        for (let q = 0; q < 3; q++) A[i + q] = Math.min(255, mix(D[24 + q] * edge[q], mix(D[24 + q], core[q], night ? .2 : .72), z) * .995 * 255)
      }
      A[i + 3] = alpha * 255
    }
  }
  x.putImageData(image, 0, 0)
}
