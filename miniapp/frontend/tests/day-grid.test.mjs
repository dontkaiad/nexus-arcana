import assert from 'node:assert/strict'
import test from 'node:test'
import { byHour, clock, dropAt, hours, lay, lengthTo, minutes, moveBody, moveTo, nightsOf, nowOn, partOf, place, said, span, tone, weekBody } from '../src/shell/dayGrid.js'

const at = (time, dur = 0, id = time) => ({ id, time, dur })

test('the grid starts at the first thing or at now, and at nine on another day', () => {
  assert.deepEqual(hours([at('16:00')], minutes('14:20')), [14, 24])
  assert.deepEqual(hours([at('11:00')], minutes('14:20')), [11, 24])
  assert.deepEqual(hours([at('16:00')], minutes('01:10')), [1, 24])
  assert.deepEqual(hours([at('16:00')], -1), [9, 24])
  assert.deepEqual(hours([], minutes('23:40'), false, true), [20, 28])     // the plan of a day goes on till four
})

test('things at one time stand side by side, the next one takes the whole width again', () => {
  const [a, b, c] = lay([at('16:00', 60, 'a'), at('16:00', 30, 'b'), at('18:00', 30, 'c')], 30)
  assert.deepEqual([a.lane, a.lanes, b.lane, b.lanes, c.lane, c.lanes], [0, 2, 1, 2, 0, 1])
  // a short thing is drawn longer than it is, and the next one does not lie on it
  const near = lay([at('16:00', 15, 'a'), at('16:15', 15, 'b')], 40)
  assert.deepEqual(near.map((x) => x.lane), [0, 1])
  // a chain: the third takes the lane that is free again
  assert.deepEqual(lay([at('10:00', 60, 'a'), at('10:30', 60, 'b'), at('11:00', 60, 'c')], 30).map((x) => [x.lane, x.lanes]), [[0, 2], [1, 2], [0, 2]])
})

test('a drag lands on a quarter of an hour inside the day', () => {
  assert.equal(clock(moveTo(minutes('16:07'), 30, 9)), '16:00')
  assert.equal(clock(moveTo(minutes('16:08'), 30, 9)), '16:15')
  assert.equal(clock(moveTo(minutes('07:00'), 30, 9)), '09:00')
  assert.equal(clock(moveTo(24 * 60, 60, 9)), '00:00')                       // after midnight too
  assert.equal(lengthTo(minutes('16:00'), minutes('17:20')), 75)
  assert.equal(lengthTo(minutes('16:00'), minutes('15:00')), 15)
  assert.deepEqual([span(90), span(60), span(15)], ['1 ч 30 мин', '1 ч', '15 мин'])
})

test('a move says the new time, takes the ring along and leaves another day alone', () => {
  const day = '2026-12-23', to = { date: day, time: '18:00' }
  assert.deepEqual(moveBody({ date: day, time: '16:00' }, to, day, true), { date: day, deadline_time: '18:00' })
  assert.deepEqual(moveBody({ date: day, time: '16:00', remind: true }, to, day, true), { date: day, deadline_time: '18:00', time: '18:00', reminder_date: day })
  assert.deepEqual(moveBody({ date: day, time: '16:00', remind: true }, to, day, false), { date: day, deadline_time: '18:00' })
  assert.deepEqual(moveBody({ date: '2026-12-30', time: '16:00', remind: true }, to, day, true), { time: '18:00', reminder_date: day })
  assert.deepEqual(moveBody({ date: '', time: '16:00', remind: true }, to, day, true), { time: '18:00', reminder_date: day })
  assert.deepEqual(moveBody({ date: '', time: '' }, to, day, true), { date: day, deadline_time: '18:00' })
  // a series moves this one time
  assert.deepEqual(moveBody({ date: '', time: '16:00', remind: true, repeat: 'Ежедневно' }, to, day, true), { time: '18:00', reminder_date: day, once: true })
})

test('the night of Arcana goes on past midnight, till six', () => {
  assert.deepEqual([place('23:00', true), place('02:00', true), place('02:00', false)], [1380, 1560, 120])
  assert.deepEqual(hours([at('17:00'), at('02:00')], nowOn(1, 30, true), true), [17, 30])
  assert.deepEqual(hours([], nowOn(9, 0, true), true), [12, 30])
  assert.deepEqual(lay([at('01:30', 60, 'late'), at('23:00', 60, 'early')], 30, true).map((x) => x.item.id), ['early', 'late'])
  assert.equal(moveTo(31 * 60, 60, 17, true), 29 * 60)
  assert.deepEqual(dropAt(23 * 60, '2026-12-31'), { date: '2026-12-31', time: '23:00' })
  assert.deepEqual(dropAt(26 * 60, '2026-12-31'), { date: '2027-01-01', time: '02:00' })
  // midnight sharp is «no time» in the data
  assert.deepEqual(dropAt(24 * 60, '2026-12-31'), { date: '2027-01-01', time: '00:01' })
  assert.equal(said(place('00:01', true)), '00:00')
})

test('a part of life has its colour whatever its name was', () => {
  assert.equal(tone('🃏 Расклад'), tone('Расклад'))
  assert.equal(tone('Жильё'), tone('Дом'))
  assert.equal(tone('Дела'), undefined)
  assert.deepEqual(['Работа', 'Разработка', 'Коты', 'Ателье', 'Люди', 'Прочее'].map(partOf), ['work', 'own', 'home', 'care', 'rest', ''])
})

test('a thing that only touches the drawn foot of a short one keeps its width and goes a little lower', () => {
  const rows = lay([at('15:15', 0, 'a'), at('15:15', 0, 'b'), at('15:15', 0, 'c'), at('16:00', 0, 'd'), at('16:00', 0, 'e')], 50)
  assert.deepEqual(rows.map((x) => x.lanes), [3, 3, 3, 2, 2])
  assert.deepEqual(rows.map((x) => x.shown - x.start), [0, 0, 0, 5, 5])
  // a real overlap still stands beside
  assert.deepEqual(lay([at('15:00', 90, 'a'), at('16:00', 30, 'b')], 30).map((x) => x.lanes), [2, 2])
})

test('what is put at the small hours stands under the midnight of the evening before', () => {
  const late = { ...at('00:30', 30, 'late'), late: true, date: '2026-12-24' }
  assert.deepEqual(hours([late], minutes('14:20')), [14, 25])
  assert.deepEqual(lay([late, at('23:00', 60, 'a')], 10).map((x) => x.start), [1380, 1470])
  assert.equal(moveTo(24 * 60 + 35, 60, 9), 24 * 60 + 30)
  // moved back before midnight its day goes along, not only the ring
  assert.deepEqual(moveBody({ ...late, remind: true }, { date: '2026-12-23', time: '23:00' }, '2026-12-23', true), { date: '2026-12-23', deadline_time: '23:00', time: '23:00', reminder_date: '2026-12-23' })
  const [a, b] = nightsOf([{ date: '1', items: [at('01:00', 0, 'own')] }, { date: '2', items: [at('00:30', 0, 'x'), at('09:00', 0, 'y'), { ...at('01:00', 0, 'z'), repeat: 'Ежедневно' }] }])
  assert.deepEqual([a.items.map((x) => [x.id, !!x.late]), b.items.map((x) => x.id)], [[['own', false], ['x', true]], ['y', 'z']])
})

test('a task of the day may go on after midnight', () => {
  const late = at('23:45', 75)
  assert.equal(lengthTo(minutes('23:45'), 25 * 60), 75)
  assert.equal(lengthTo(minutes('23:45'), 40 * 60), 255)
  assert.deepEqual(hours([late], minutes('14:20')), [14, 25])
  assert.deepEqual(lay([late], 10).map((x) => [said(x.start), said(x.end)]), [['23:45', '01:00']])
})

test('a card of a module begins past midnight too', () => {
  const care = (time, dur, id = time) => ({ ...at(time, dur, id), source: 'module' })
  assert.deepEqual(hours([at('16:00'), care('00:00', 50)], minutes('14:20')), [14, 25])
  assert.deepEqual(hours([care('11:00', 10), at('23:40', 60)], minutes('14:20')), [11, 25])
  assert.deepEqual(lay([care('00:50', 10), at('23:00', 60), care('00:00', 50)], 10).map((x) => [x.start, x.end]), [[1380, 1440], [1440, 1490], [1490, 1500]])
  assert.deepEqual([care('00:00'), at(''), at('09:00'), care('23:40')].sort(byHour(false)).map((x) => x.time), ['09:00', '23:40', '00:00', ''])
  assert.equal(moveTo(25 * 60 + 10, 50, 14, 'late'), 25 * 60 + 15)
  assert.equal(moveTo(30 * 60, 60, 14, 'late'), 27 * 60)
  assert.equal(place('04:00', 'late'), 240)
})

test('in the week a thing takes its day along, what only rings moves its ring', () => {
  const to = { date: '2026-12-26', time: '15:00' }
  assert.deepEqual(weekBody({ date: '2026-12-25', time: '10:00' }, to, true), { date: '2026-12-26', deadline_time: '15:00' })
  assert.deepEqual(weekBody({ date: '2026-12-25', time: '10:00', remind: true }, to, true), { date: '2026-12-26', deadline_time: '15:00', time: '15:00', reminder_date: '2026-12-26' })
  assert.deepEqual(weekBody({ date: '', time: '10:00', remind: true }, to, true), { time: '15:00', reminder_date: '2026-12-26' })
  assert.equal(weekBody({ date: '2026-12-25', time: '10:00', repeat: 'Еженедельно' }, to, true).once, true)
})
