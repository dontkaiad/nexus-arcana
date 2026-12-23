// Where the sun and the moon are at transition progress p (0 = day, 1 = night).
// Coordinates are the shader's: units of screen height, y goes up.

export const smooth = (a, b, x) => {
  const t = Math.min(1, Math.max(0, (x - a) / (b - a)))
  return t * t * (3 - 2 * t)
}

export function orbit(p, width, height) {
  const aspect = width / height
  const big = width > 700
  const r = (big ? 52 : 43) / height * (1 + 1.25 * smooth(.02, .34, p) * (1 - smooth(.62, .98, p)))
  const x = Math.min(width - (big ? 90 : 64), width / 2 + 470) / height
  const y = 1 - (big ? 84 : 74) / height
  const set = smooth(0, .52, p)
  const rise = smooth(.46, 1, p)
  return {
    s: [x - (x - aspect * .5) * smooth(0, .4, p), y - (y + .2) * set, r],
    m: [x - (x - aspect * .5) * (1 - smooth(.68, 1, p)), -.2 + (y + .2) * rise, r * 1.08],
  }
}

export const inOutCubic = (k) => (k < .5 ? 4 * k * k * k : 1 - Math.pow(-2 * k + 2, 3) / 2)
