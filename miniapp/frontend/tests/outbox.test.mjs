// the offline queue: one silent module does not hold the rest
import test from 'node:test'
import assert from 'node:assert/strict'

const store = new Map()
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) }
const { clearOutbox, enqueue, flushOutbox, laneOf, onSettled, outboxList } = await import('../src/outbox.js')

const silent = () => Object.assign(new Error('424'), { held: true })
const paths = () => outboxList().map((e) => e.body.n)

test('a held entry waits, the others are sent', async () => {
  clearOutbox()
  enqueue({ path: '/api/memory', body: { n: 1 } })
  enqueue({ path: '/api/finance', body: { n: 2 } })
  enqueue({ path: '/api/memory', body: { n: 3 } })
  const sent = []
  await flushOutbox(async (e) => { if (e.body.n === 1) throw silent(); sent.push(e.body.n) })
  assert.deepEqual(sent, [2, 3])
  assert.deepEqual(paths(), [1])
})

test('an undo does not overtake the tick of the same step', async () => {
  clearOutbox()
  const act = (n, step, action) => enqueue({ path: '/api/today/modules/atelier/act', body: { n, item_id: 'routine-1', step_id: step, action } })
  act(1, '1', 'done'); act(2, '1', 'undo'); act(3, '2', 'done')
  const sent = []
  await flushOutbox(async (e) => { if (e.body.n === 1) throw silent(); sent.push(e.body.n) })
  assert.deepEqual(sent, [3])
  assert.deepEqual(paths(), [1, 2])
})

test('a lost network still stops the pass', async () => {
  clearOutbox()
  enqueue({ path: '/api/finance', body: { n: 1 } })
  enqueue({ path: '/api/finance', body: { n: 2 } })
  let calls = 0
  await flushOutbox(async () => { calls += 1; throw new TypeError('Failed to fetch') })
  assert.equal(calls, 1)
  assert.deepEqual(paths(), [1, 2])
})

test('a queued press keeps its key: a lost answer makes no second expense', () => {
  clearOutbox()
  assert.equal(enqueue({ path: '/api/lists/71/checkout', body: { price: 1 }, idempotencyKey: 'press-1' }).idempotencyKey, 'press-1')
})

test('a fact keeps the order of its writes, and «не то» never waits', async () => {
  const lane = (path) => laneOf({ path, body: {}, id: 'x' })
  assert.equal(lane('/api/memory/9'), lane('/api/memory/9/section'))
  assert.notEqual(lane('/api/memory/9'), lane('/api/memory/10'))
  const { isOfflineEligible } = await import('../src/outbox.js')
  assert.equal(isOfflineEligible('/api/memory/miss'), false)
})

test('every write of one thing of a list is in one lane, another thing in its own', () => {
  const lane = (path) => laneOf({ path, body: {}, id: 'x' })
  assert.equal(lane('/api/lists/71'), lane('/api/lists/71/checkout'))
  assert.notEqual(lane('/api/lists/71'), lane('/api/lists/72'))
})

test('the queue says what became of each entry, and nothing about one still waiting', async () => {
  clearOutbox()
  for (const n of [1, 2, 3, 4]) enqueue({ path: '/api/memory', body: { n } })
  const told = []
  const off = onSettled((e, outcome) => told.push([e.body.n, outcome]))
  await flushOutbox(async (e) => {
    if (e.body.n === 2) throw Object.assign(new Error('422'), { permanent: true })
    if (e.body.n === 3) throw new Error('500')
  })
  off()
  assert.deepEqual(told, [[1, 'sent'], [2, 'refused']])
  assert.deepEqual(paths(), [3, 4])
})
