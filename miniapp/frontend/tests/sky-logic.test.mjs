import { restMs } from '../src/sky/pace.js'
import test from 'node:test'
import assert from 'node:assert/strict'
import { dayPhase, nightPhase, ownerNow } from '../src/sky/timeOfDay.js'
import { weatherVector } from '../src/sky/weather.js'
import { orbit } from '../src/sky/orbit.js'
import { dawnPlan } from '../src/sky/dawn.js'
import { DAY, NIGHT } from '../src/sky/palettes.js'
import { palette, theme } from '../src/tokens.js'
import { fs } from '../src/theme.js'

test('time of day: Nexus has morning, day, evening', () => {
  assert.deepEqual([4, 5, 10, 11, 16, 17, 23].map(dayPhase), [2, 0, 0, 1, 1, 2, 2])
})

test('time of day: deep night from 22:00 to 5:00', () => {
  assert.deepEqual([21, 22, 0, 4, 5, 12].map(nightPhase), [0, 1, 1, 1, 0, 0])
})

test("time of day: the owner's zone, not the phone's, moves the hour and the date", () => {
  const now = new Date('2026-12-24T22:30:00Z')
  assert.deepEqual(ownerNow(3, now), { hour: 1, minute: 30, date: '2026-12-25' })
  assert.deepEqual(ownerNow(-5, now), { hour: 17, minute: 30, date: '2026-12-24' })
})

test("time of day: without the offset the phone's clock is used", () => {
  const now = new Date(2026, 11, 24, 8, 15)
  assert.deepEqual(ownerNow(null, now), { hour: 8, minute: 15, date: '2026-12-24' })
})

test('weather: every kind of /api/weather has its own sky', () => {
  const kinds = ['clear', 'cloudy', 'rain', 'snow', 'fog']
  assert.equal(new Set(kinds.map((k) => String(weatherVector(k)))).size, kinds.length)
  assert.equal(weatherVector('snow')[1], 1)
  assert.equal(weatherVector('rain')[2], 1)
  assert.equal(weatherVector('fog')[3], 1)
  assert.deepEqual(weatherVector('неизвестно'), weatherVector('clear'))
  assert.deepEqual(weatherVector(undefined), weatherVector('clear'))
})

test('orbit: the sun is up by day and gone by night, the moon the other way round', () => {
  for (const [w, h] of [[360, 780], [1440, 900]]) {
    const day = orbit(0, w, h)
    const night = orbit(1, w, h)
    assert.ok(day.s[1] > .8 && day.m[1] < 0, 'day')
    assert.ok(night.m[1] > .8 && night.s[1] < 0, 'night')
    for (const [x, , r] of [day.s, night.m]) assert.ok((x + r) * h <= w && (x - r) * h >= 0, 'inside the screen')
  }
})

test('dawn: the full rise once a day, then a short one', () => {
  const first = dawnPlan({ lastDate: '2026-12-23', today: '2026-12-24', night: false })
  const again = dawnPlan({ lastDate: '2026-12-24', today: '2026-12-24', night: false })
  assert.ok(first.duration > again.duration)
  assert.ok(first.from > again.from)
  assert.equal(first.to, 0)
})

test('dawn: Arcana rises mirrored, reduced motion does not rise', () => {
  const night = dawnPlan({ lastDate: null, today: '2026-12-24', night: true })
  assert.equal(night.to, 1)
  assert.ok(night.from > .5)
  assert.equal(dawnPlan({ lastDate: null, today: '2026-12-24', night: false, calm: true }), null)
})

test('tokens: theme colours stay hex, screens append an alpha to them', () => {
  for (const night of [false, true]) {
    const s = theme(palette(night, 1, 1))
    for (const key of ['text', 'acc', 'amber', 'red', 'good']) assert.match(s[key], /^#[0-9a-f]{6}$/)
  }
})

test('type: nothing from fs() is under 13 px', () => {
  assert.equal(fs(9), 13)
  assert.equal(fs(11), 13)
  assert.equal(fs(15), 18)
})

test('the sea moves the same beside another window; the phone rests slower', () => {
  assert.equal(restMs({ width: 1440, falling: false, calm: false }), 33)
  assert.equal(restMs({ width: 360, falling: false, calm: false }), 66)
  assert.equal(restMs({ width: 360, falling: true, calm: false }), 33)
  assert.equal(restMs({ width: 1440, falling: true, calm: true }), 1000)
})

