import test from 'node:test'
import assert from 'node:assert/strict'
import { partRows, stepsLeft, timeAt, withPending } from '../src/shell/moduleSteps.js'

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
