import assert from 'node:assert/strict'
import test from 'node:test'
import { DAY } from '../src/sky/palettes.js'
import { DAWN_DARK, fallingStar, makeSparks, sunBehind } from '../src/booking-site/scene.js'

test('the dark dawn has the same nine colours as every palette of the sky', () => {
  assert.equal(DAWN_DARK.length, DAY[0].length)
  assert.ok(DAWN_DARK.every((v) => v >= 0 && v <= 1))
})

test('the sun stands behind her head in any window', () => {
  for (const [box, H] of [[{ left: 50, top: 160, width: 600, height: 900 }, 900], [{ left: 0, top: 117, width: 390, height: 585 }, 844]]) {
    const [x, y, r] = sunBehind(box, H)
    assert.equal(Math.round(x * H), box.left + box.width / 2)
    const head = (1 - y) * H
    assert.ok(head > box.top + box.height * .15 && head < box.top + box.height * .35)
    assert.ok(r * H > box.width * .3)
    assert.ok(sunBehind(box, H, 1)[2] > r)
  }
})

test('a falling star is rare and stays in the upper part', () => {
  const seen = Array.from({ length: 1100 }, (_, i) => fallingStar(i / 10)).filter(Boolean)
  assert.ok(seen.length > 0 && seen.length < 1100 * .15)
  assert.ok(seen.every((s) => s.x <= .92 && s.y <= .2 && s.k >= 0 && s.k < 1))
})

test('the sparks are inside the window', () => {
  assert.ok(makeSparks(20).every((f) => f.x >= 0 && f.x < 1 && f.y >= 0 && f.y < 1))
})
