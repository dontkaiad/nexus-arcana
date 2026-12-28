import assert from 'node:assert/strict'
import { readFileSync, readdirSync } from 'node:fs'
import test from 'node:test'

// the day of the app turns at four in the morning: a scenario on the real clock is red every night from midnight till then
test('every browser scenario has a clock of its own', () => {
  const dir = new URL('../e2e/', import.meta.url)
  const real = readdirSync(dir).filter((f) => f.endsWith('.spec.mjs') && !readFileSync(new URL(f, dir), 'utf8').includes('clock.setFixedTime'))
  assert.deepEqual(real, [])
})
