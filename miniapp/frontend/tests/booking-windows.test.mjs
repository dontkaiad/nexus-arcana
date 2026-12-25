// The week of «Запись»: cells and windows. Invented windows only.
import assert from 'node:assert/strict'
import { test } from 'node:test'
import { cellState, change, paint, requests, shownHours, span, whole, zoneOffset } from '../src/booking/windows.js'

const win = (id, weekday, start, end, more = {}) => ({
  id, context: 'friends', weekday, specific_date: null, start_time: start, end_time: end, tz: 'Europe/Moscow',
  slot_minutes: 60, min_notice_hours: 12, max_advance_days: 60, buffer_before_min: 0, buffer_after_min: 0, active: true, ...more,
})
const cells = (day, ...hours) => hours.map((hour) => ({ day, hour }))
const times = (rows) => rows.map((r) => `${r.context[0]}${r.weekday} ${r.start_time}-${r.end_time}`).sort()

test('neighbouring hours are saved as one window', () => {
  const { rows } = paint([], 3, 'friends', cells(1, 19, 20, 21), false)
  assert.deepEqual(times(rows), ['f1 19:00-22:00'])
  assert.equal(rows[0].tz, 'Europe/Moscow')
})

test('an hour beside a window joins it, one with its own settings is left as it is', () => {
  assert.deepEqual(times(paint([win(1, 1, '19:00', '21:00')], 3, 'friends', cells(1, 21), false).rows), ['f1 19:00-22:00'])
  const own = win(1, 1, '19:00', '21:00', { slot_minutes: 90 })
  const { rows } = paint([own], 3, 'friends', cells(1, 21), false)
  assert.deepEqual(times(rows), ['f1 19:00-21:00', 'f1 21:00-22:00'])
  assert.equal(rows.find((r) => r.id === 1).slot_minutes, 90)
})

test('the same colour clears; the middle of a window leaves two with its settings', () => {
  const { rows } = paint([win(1, 5, '13:00', '18:00', { buffer_after_min: 15 })], 3, 'friends', cells(5, 15), true)
  assert.deepEqual(times(rows), ['f5 13:00-15:00', 'f5 16:00-18:00'])
  assert.deepEqual(rows.map((r) => r.buffer_after_min), [15, 15])
})

test('the other colour takes the hour over', () => {
  const { rows } = paint([win(1, 0, '20:00', '22:00')], 3, 'arcana', cells(0, 21), false)
  assert.deepEqual(times(rows), ['a0 21:00-22:00', 'f0 20:00-21:00'])
})

test('a window with minutes is shown and not rounded', () => {
  const odd = win(1, 2, '19:30', '21:00')
  assert.equal(whole(odd, 3), false)
  assert.equal(cellState([odd], 3, { day: 2, hour: 19 }).odd.length, 1)
  const { rows, locked } = paint([odd], 3, 'friends', cells(2, 19, 22), false)
  assert.equal(locked.length, 1)
  assert.deepEqual(times(rows), ['f2 19:30-21:00', 'f2 22:00-23:00'])
})

test('a window of another zone is shown in hers and stays in its own', () => {
  const row = win(1, 0, '20:00', '22:00')
  assert.equal(zoneOffset('Europe/Moscow'), 3)
  assert.deepEqual(span(row, 5), [22 * 60, 24 * 60])          // 22:00–24:00 on Monday at +05:00
  const { rows } = paint([row], 5, 'friends', cells(0, 23), true)
  assert.deepEqual(times(rows), ['f0 20:00-21:00'])
})

test('the grid shows the evening and every hour that has a window', () => {
  assert.equal(shownHours([], 3, false)[0], 13)
  assert.equal(shownHours([win(1, 0, '09:00', '10:00')], 3, false)[0], 9)
  assert.equal(shownHours([], 3, true).length, 23)
})

test('a change is taken back by what the rows say, whatever their ids became', () => {
  const before = [win(1, 5, '13:00', '18:00')]
  const { rows: after } = paint(before, 3, 'friends', cells(5, 15), true)
  const made = change(before, after)
  const forward = requests(before, made.removed, made.added)
  assert.deepEqual(forward.map((o) => o.method), ['PATCH', 'POST'])
  const server = [win(1, 5, '13:00', '15:00'), win(7, 5, '16:00', '18:00')]
  const back = requests(server, made.added, made.removed)
  assert.deepEqual(back.map((o) => o.method), ['DELETE', 'PATCH'])
  assert.equal(back[0].id, 7)
  assert.equal(back[1].body.end_time, '18:00')
})
