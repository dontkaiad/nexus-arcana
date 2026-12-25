// Zarya's movement (src/booking-site/motion.js): she looks at the pointer but never turns too far, a spring settles, the ring slows down.
import assert from 'node:assert/strict'
import test from 'node:test'
import { idleLook, keysOnRing, lookAt, spring } from '../src/booking-site/motion.js'

const box = { left: 100, top: 0, width: 400, height: 600 }

test('she looks where the pointer is and stays within the limit', () => {
  const eyes = lookAt({ x: 302, y: 128 }, box)
  assert.ok(Math.abs(eyes.x) < .02 && Math.abs(eyes.y) < .02)
  assert.ok(lookAt({ x: 0, y: 128 }, box).x < -.4)
  assert.ok(lookAt({ x: 900, y: 128 }, box).x > .4)
  const far = lookAt({ x: 1e6, y: -1e6 }, box)
  assert.ok(far.x <= 1 && far.y >= -1)
})

test('without a pointer she comes back to the visitor', () => {
  assert.deepEqual(idleLook(0), { x: 0, y: 0 })
  for (let t = 0; t < 60; t += .5) assert.ok(Math.abs(idleLook(t).x) <= 1)
})

test('a spring swings and then settles', () => {
  const s = spring()
  for (let i = 0; i < 600; i++) s.to(1, 1 / 60, 46, 2.6)
  assert.ok(Math.abs(s.value - 1) < .01)
})

test('the keys spin fast at first and never stop or turn back', () => {
  let was = -1
  for (let t = 0; t < 30; t += .1) { const k = keysOnRing(t); assert.ok(k.at > was && k.speed > 1); was = k.at }
  assert.ok(keysOnRing(0).speed > 3 * keysOnRing(4).speed)
})
