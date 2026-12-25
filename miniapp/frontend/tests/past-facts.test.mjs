import assert from 'node:assert/strict'
import test from 'node:test'
import { isPast, pastLast } from '../src/people/bulkFilter.js'

const fact = (id, is_current, review_status = 'confirmed') => ({ id, is_current, review_status })

test('a replaced fact stands after the current ones and keeps its group', () => {
  const groups = [{ type: 'likes', items: [fact(1, false), fact(2, true), fact(3, true)] }, { type: 'other', items: [] }]
  assert.deepEqual(pastLast(groups).map((g) => g.items.map((f) => f.id)), [[2, 3, 1], []])
  assert.deepEqual(groups[0].items.map((f) => f.id), [1, 2, 3])
})

test('only a confirmed fact becomes history: a rejected or waiting one keeps its own label', () => {
  assert.equal(isPast(fact(1, false)), true)
  assert.equal(isPast(fact(1, true)), false)
  assert.equal(isPast(fact(1, false, 'rejected')), false)
  assert.equal(isPast(fact(1, false, 'pending')), false)
})
