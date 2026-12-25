// Zarya's ring of keys (src/booking-site/motion.js): it runs round her finger, slows down and hangs.
import assert from 'node:assert/strict'
import test from 'node:test'
import { flick, turnRing } from '../src/booking-site/motion.js'

test('the keys go round a few times, then weight wins and they hang', () => {
  const ring = flick()
  turnRing(ring, .3)
  assert.ok(ring.lift > .7)
  turnRing(ring, 9)
  const turns = ring.at / (2 * Math.PI)
  assert.ok(turns > 2 && turns < 6, `${turns}`)
  assert.ok(Math.abs(Math.sin(ring.at) - 1) < .02 && Math.abs(ring.speed) < .2 && ring.lift < .05)
})
