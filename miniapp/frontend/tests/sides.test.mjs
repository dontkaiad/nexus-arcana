import test from 'node:test'
import assert from 'node:assert/strict'
import { createSwipe } from '../src/shell/sides.js'

const run = (events, night) => { const swipe = createSwipe(); return events.map(([dx, dy, at]) => swipe({ dx, dy, at, night })).filter((x) => x !== null) }
const along = (dx, n, from = 0) => Array.from({ length: n }, (_, i) => [dx, 0, from + i * 16])

test('a swipe to the left goes from Nexus to Arcana, once with all its inertia', () => {
  assert.deepEqual(run(along(30, 40), false), [true])
  assert.deepEqual(run(along(-30, 40), true), [false])
})

test('to the side where there is nobody, up and down, or a short touch: nothing', () => {
  assert.deepEqual(run(along(-30, 40), false), [])
  assert.deepEqual(run(along(30, 40), true), [])
  assert.deepEqual(run(Array.from({ length: 40 }, (_, i) => [8, 40, i * 16]), false), [])
  assert.deepEqual(run(along(20, 4), false), [])
  assert.deepEqual(run([[60, 0, 0], [60, 0, 900]], false), [])       // two touches are not one swipe
})
