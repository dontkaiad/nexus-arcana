import test from 'node:test'
import assert from 'node:assert/strict'
import { cardsOf, dayCards, partRows, stepsLeft, ticksOf, timeAt, weekCards, withPending } from '../src/shell/moduleSteps.js'

const step = (id, done = false, situational = false) => ({ id, title: id, done, situational })
const item = (id, part, steps) => ({ id, kind: 'steps', part, steps })

test('rows go by the part of the day; a step «по ситуации» is not owed', () => {
  const rows = partRows([item('b', 'evening', [step('1'), step('2', false, true)]), item('a', 'morning', [step('1', true), step('2', true)])])
  assert.deepEqual(rows.map((r) => [r.title, r.note]), [['Утро', 'готово'], ['Вечер', '0 из 1']])
})

test('a tick waiting in the queue is shown; the last one of the step wins', () => {
  const act = (action, day = '2026-12-23') => ({ path: '/api/today/modules/atelier/act', body: { item_id: 'a', step_id: '1', action, day } })
  const done = (queue) => withPending([item('a', 'day', [step('1')])], 'atelier', '2026-12-23', queue)[0].steps[0].done
  assert.equal(done([act('done')]), true)
  assert.equal(done([act('done'), act('undo')]), false)
  assert.equal(done([act('done', '2026-12-22')]), false)
})

test('the time of the last answer is in her zone', () => {
  assert.equal(timeAt('2026-12-23T09:30:00+00:00', 3), '12:30')
})

test('the menu says how much of the care still hangs, by the parts of the day', () => {
  const items = [item('a', 'morning', [step('1', true), step('2')]), item('b', 'evening', [step('1'), step('2'), step('3', false, true)]), item('c', 'day', [step('1', true)])]
  assert.deepEqual(stepsLeft(items), { total: 3, said: 'утро\u00a01, вечер\u00a02' })
  assert.deepEqual(stepsLeft([]), { total: 0, said: '' })
})

// ── the cards in the plan ──
const DAY = '2026-12-23', NEXT = '2026-12-24'
const routine = (id, part, steps, extra = {}) => ({ ...item(`routine-${id}`, part, steps), title: `уход ${id}`, card: null, time: null, minutes: null, about: null, ...extra })
const wash = [
  routine(1, 'morning', [step('1'), step('2', false, true)], { minutes: 10 }),
  routine(2, 'day', [step('1')]),
  routine(4, 'evening', [step('1'), step('2')], { minutes: 50 }),
  routine(12, 'evening', [step('1')]),
  routine(14, 'evening', [step('1')], { card: 'Сменить постельное', time: '00:50', minutes: 10 }),
  routine(15, 'evening', [step('1')], { card: 'Вычесать котов', time: '23:40', minutes: 15, about: 'cats' }),
]
const atelier = (extra) => ({ module: 'atelier', link_title: 'Ателье', url: '/a', moves: {}, ...extra })
const brief = (cards) => cards.map((c) => [c.title, c.time, c.dur, c.subtasks.length])

test('the morning and the evening are one card each, a routine with its own card stands apart, the daytime has none', () => {
  const cards = cardsOf(wash, { module: 'atelier', from: 'Ателье', day: DAY })
  assert.deepEqual(brief(cards), [['Уход: утро', '11:00', 10, 1], ['Уход: вечер', '00:00', 50, 3], ['Сменить постельное', '00:50', 10, 1], ['Вычесать котов', '23:40', 15, 1]])
  assert.deepEqual(cards.map((c) => c.section), ['Ателье', 'Ателье', 'Ателье', 'Коты'])
  // no step stands on two cards
  const all = cards.flatMap((c) => c.items.map((i) => i.id))
  assert.equal(new Set(all).size, all.length)
  // an ordinary evening is short by itself, and an Atelier that says nothing yet still gives both cards
  assert.deepEqual(brief(cardsOf([routine(3, 'evening', [step('1')], { minutes: 10 })], { module: 'atelier' })), [['Уход: вечер', '00:00', 10, 1]])
  assert.deepEqual(brief(cardsOf([item('a', 'morning', [step('1')]), item('b', 'any', [step('1')])], { module: 'atelier' })), [['Уход: утро', '11:00', 10, 1], ['Уход: вечер', '00:00', 10, 1]])
})

test('a card is done when nothing owed is left; its tick writes what is missing, and takes all back', () => {
  const [card] = cardsOf([routine(4, 'evening', [step('1', true), step('2'), step('3', false, true)])], { module: 'atelier' })
  assert.equal(card.done, false)
  assert.deepEqual(ticksOf(card).map((t) => t.step.id), ['2'])
  const [done] = cardsOf([routine(4, 'evening', [step('1', true), step('2', true), step('3', false, true)])], { module: 'atelier' })
  assert.equal(done.done, true)
  assert.deepEqual(ticksOf(done).map((t) => t.step.id), ['1', '2'])
})

test('a card put elsewhere today stands there, tomorrow it is at its usual hour', () => {
  const moves = { evening: '22:30' }
  const today = { day: DAY, modules: [atelier({ items: wash, moves })] }
  assert.equal(dayCards(today, DAY, []).find((c) => c.card === 'evening').time, '22:30')
  const week = weekCards({ day: DAY, start: DAY, modules: [atelier({ moves, days: [{ day: DAY, items: wash }, { day: NEXT, items: wash }] })] }, [])
  assert.deepEqual([DAY, NEXT].map((d) => week[d].find((c) => c.card === 'evening').time), ['22:30', '00:00'])
  assert.equal(week[DAY][0].usual, '11:00')
})

test('after midnight the evening of yesterday is still open and stands on no day of the new week', () => {
  const night = { day: DAY, modules: [atelier({ items: wash })] }
  assert.deepEqual(dayCards(night, NEXT, []).map((c) => [c.title, c.time, c.before, c.day]), [['Уход: вечер', '', true, DAY], ['Сменить постельное', '', true, DAY], ['Вычесать котов', '', true, DAY]])
  // moved to the afternoon it is the evening all the same
  assert.equal(dayCards({ ...night, modules: night.modules.map((m) => ({ ...m, moves: { evening: '16:30' } })) }, NEXT, []).filter((c) => c.card === 'evening').length, 1)
  assert.equal(dayCards({ ...night, modules: night.modules.map((m) => ({ ...m, moves: { morning: '22:00' } })) }, NEXT, []).some((c) => c.card === 'morning'), true)
  const week = weekCards({ day: DAY, start: NEXT, modules: [atelier({ days: [{ day: DAY, items: wash }, { day: NEXT, items: wash }] })] }, [])
  assert.deepEqual(week.past.map((c) => c.title), ['Уход: вечер', 'Сменить постельное', 'Вычесать котов'])
  assert.equal(week[DAY], undefined)
  assert.equal(week[NEXT].length, 4)
})

test('a tick that waits in the queue is on the card', () => {
  const queue = [{ path: '/api/today/modules/atelier/act', body: { item_id: 'routine-14', step_id: '1', action: 'done', day: DAY } }]
  const cards = dayCards({ day: DAY, modules: [atelier({ items: wash })] }, DAY, queue)
  assert.deepEqual(cards.filter((c) => c.done).map((c) => c.title), ['Сменить постельное'])
})
