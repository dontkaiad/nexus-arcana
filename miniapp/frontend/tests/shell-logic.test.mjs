// The rules of the one line and of the «back» stack.
import test from 'node:test'
import assert from 'node:assert/strict'
import { dayChoices, findItems, isSlash, levelOf, parseLine, plain, rankName, timeChoices } from '../src/shell/logic.js'

const TODAY = '2026-12-31'

test('the line: a time and a day are taken out of the title', () => {
  assert.deepEqual(parseLine('полить цветы в 18:00', TODAY), { title: 'полить цветы', date: TODAY, time: '18:00' })
  assert.deepEqual(parseLine('Завтра в 9:05 позвонить', TODAY), { title: 'позвонить', date: '2027-01-01', time: '09:05' })
  assert.deepEqual(parseLine('купить корм послезавтра', TODAY), { title: 'купить корм', date: '2027-01-02', time: '' })
  assert.deepEqual(parseLine('забрать посылку 18:30', TODAY), { title: 'забрать посылку', date: TODAY, time: '18:30' })
})

test('the line: what only looks like a time stays in the title', () => {
  for (const line of ['счёт 25:00', 'пункт 3:999', 'сегодняшние дела', 'в 18:00']) {
    assert.equal(parseLine(line, TODAY).title, line)
  }
})

test('search: every section, «ё» as «е», from two letters', () => {
  const items = [{ section: 'mem', title: 'Ёлка на балконе', sub: '', words: '' }, { section: 'inv', title: 'Паяльник', sub: 'коробка', words: '' }]
  assert.equal(findItems(items, 'елк').length, 1)
  assert.equal(findItems(items, 'короб')[0].title, 'Паяльник')
  assert.equal(findItems(items, 'е').length, 0)
})

test('«/» works in the Russian layout too, not with a modifier', () => {
  assert.equal(isSlash({ key: '.', code: 'Slash' }), true)
  assert.equal(isSlash({ key: '/', code: 'Digit7' }), true)
  assert.equal(isSlash({ key: '/', code: 'Slash', metaKey: true }), false)
})

test('back closes the window, then the section, then the mode screen', () => {
  assert.equal(levelOf({ tab: 'day', section: null, open: null }), 0)
  assert.equal(levelOf({ tab: 'brain', section: null, open: null }), 1)
  assert.equal(levelOf({ tab: 'brain', section: 'ppl', open: { type: 'x' } }), 3)
  assert.equal(levelOf({ tab: 'day', section: 'ppl', open: null }), 1)
})

test('streak ranks', () => {
  assert.deepEqual([1, 7, 30, 100].map((n) => rankName(n).name), ['Солярис', 'Гелиос', 'Феникс', 'Invictus'])
})

test('tiles: the coming Saturday, the day\'s own times first', () => {
  assert.deepEqual(dayChoices('2026-12-23').map((x) => x[0]), ['2026-12-23', '2026-12-24', '2026-12-26'])
  assert.deepEqual(dayChoices('2026-12-26').map((x) => x[1]), ['Сегодня', 'Завтра'].concat([]))
  assert.deepEqual(timeChoices(['11:00', '', '15:00'], '18:30'), ['09:00', '11:00', '12:00', '15:00', '18:30'])
  assert.equal(plain('🐾 Коты'), 'Коты')
})
