// the offline queue: one silent module does not hold the rest
import test from 'node:test'
import assert from 'node:assert/strict'

const store = new Map()
globalThis.localStorage = { getItem: (k) => store.get(k) ?? null, setItem: (k, v) => store.set(k, v) }
const { clearOutbox, enqueue, flushOutbox, outboxList } = await import('../src/outbox.js')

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
