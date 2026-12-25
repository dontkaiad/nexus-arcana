// How Zarya moves, without the drawing: where she looks, how a thing swings after her, how the keys run round her finger.

export const SIZE = { w: 1024, h: 1536 }
const EYES = { x: .505, y: .213 }              // between her eyes, in shares of her box

const clamp = (v, a, b) => Math.min(b, Math.max(a, v))

// from the pointer to −1…1 on both axes: a soft turn, never past the limit however far the pointer is
export function lookAt(point, box) {
  const x = (point.x - box.left - box.width * EYES.x) / (box.width * .9)
  const y = (point.y - box.top - box.height * EYES.y) / (box.height * .5)
  return { x: Math.tanh(x), y: clamp(Math.tanh(y), -.8, 1) }
}

// nobody moves the pointer (a phone): she glances aside now and then and comes back to the one who looks at her
const GLANCES = [[0, 0], [.55, .12], [0, 0], [-.5, .05], [0, .1], [.35, .5], [0, 0], [-.3, -.25]]
export function idleLook(time) {
  const [x, y] = GLANCES[Math.floor(time / 2.6) % GLANCES.length]
  return { x, y }
}

// a weight on a spring: `to` pulls it, `push` kicks it
export function spring(value = 0) {
  return {
    value,
    speed: 0,
    push(v) { this.speed += v },
    to(target, dt, stiff, damp) {
      this.speed += ((target - this.value) * stiff - this.speed * damp) * dt
      this.value += this.speed * dt
      return this.value
    },
  }
}

// a strong spin that dies down to a lazy one; `at` is the angle of the first key, `speed` in radians a second
const FAST = 11, LAZY = 1.1, DIES = 1.3
export function keysOnRing(time) {
  const t = Math.max(0, time)
  return { at: LAZY * t + (FAST - LAZY) * DIES * (1 - Math.exp(-t / DIES)), speed: LAZY + (FAST - LAZY) * Math.exp(-t / DIES) }
}
