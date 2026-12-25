// How the keys move on Zarya's finger, without the drawing.

export const SIZE = { w: 1024, h: 1536 }

// The keys on her finger. The ring is wider than the finger, so it runs round it off-centre and throws both keys to the far
// side; as it slows, weight wins: it slips down, swings and hangs. `at` is where the keys are (π/2 is towards us), `speed` is
// radians a second, `lift` is how far they fly out: 1 level with the ring, 0 straight down.
const DRAG = .55, WEIGHT = 7, FLICK = 15
export const flick = () => ({ at: .4, speed: FLICK, lift: 1 })
export function turnRing(ring, dt) {
  for (let left = dt; left > 1e-6; left -= .004) {
    const h = Math.min(.004, left)
    const slow = 1 - Math.min(1, Math.abs(ring.speed) / 6)
    ring.speed += (WEIGHT * Math.cos(ring.at) - (DRAG + slow * 1.1) * ring.speed) * h
    ring.at += ring.speed * h
    const out = ring.speed ** 2 / (ring.speed ** 2 + 22)
    ring.lift += (out - ring.lift) * h * 5
  }
  return ring
}
