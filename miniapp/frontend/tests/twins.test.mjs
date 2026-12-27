import assert from 'node:assert/strict'
import test from 'node:test'
import { momentOfDay, momentOfTick, momentOfVisit, momentOfWrite, movedTask, pickLine } from '../src/twins/choose.js'
import { layout, onDrawing, onPage } from '../src/twins/layout.js'
import { LINES } from '../src/twins/lines.js'
import { flight, poses } from '../src/twins/pass.js'
import { nexus } from '../src/twins/rigNexus.js'
import { arcana } from '../src/twins/rigArcana.js'

const rigs = { nexus, arcana }
const post = (path, body = {}) => ({ method: 'POST', path, body })
const plan = (...done) => done.map((d, i) => ({ id: String(i), done: !!d }))

test('every line has a pose, a face and a text; every pose is drawn', () => {
  for (const [name, all] of Object.entries(LINES)) {
    const rig = rigs[name]
    for (const [key, one] of Object.entries(all)) for (const m of Array.isArray(one) ? one : [one]) {
      assert.ok(m.lines.length && m.lines.every((x) => x && x.length <= 60), `${name}.${key}`)
      assert.equal(new Set(m.lines).size, m.lines.length, `${name}.${key}: a line twice`)
      if (m.pose) { assert.ok(rig.poses[m.pose], `${name}.${key}: ${m.pose}`); assert.ok(rig.files[m.pose], `${name}: no picture ${m.pose}`) }
      for (const f of [m.face, m.then]) if (f) assert.ok(rig.faces[f], `${name}.${key}: ${f}`)
    }
  }
})

test('both show every face and nearly every pose', () => {
  for (const [name, all] of Object.entries(LINES)) {
    const used = Object.values(all).flat()
    const faces = new Set(used.flatMap((m) => [m.face, m.then]).filter(Boolean))
    assert.deepEqual(Object.keys(rigs[name].faces).filter((f) => !faces.has(f)), [])
    const shown = new Set(used.map((m) => m.pose).filter(Boolean))
    // these belong to the passing of the sun and the moon, `yawn` follows `yawn0`
    const passing = ['wind', 'throw', 'catch', 'grab', 'hug', 'reach', 'release', 'yawn']
    assert.deepEqual(Object.keys(rigs[name].poses).filter((p) => !shown.has(p) && !passing.includes(p)), [])
  }
})

test('every section of both modes has its words', async () => {
  const { readFileSync } = await import('node:fs')
  const source = readFileSync(new URL('../src/shell/registry.jsx', import.meta.url), 'utf8')
  const [day, night] = source.slice(source.indexOf('nexus: [')).split('arcana: [')
  const keys = (text) => [...text.matchAll(/\{ key: '(\w+)'/g)].map((x) => x[1])
  assert.ok(keys(day).length >= 10 && keys(night).length >= 9)
  for (const k of keys(day)) assert.ok(LINES.nexus[k], k)
  for (const k of keys(night)) assert.ok(LINES.arcana[k], k)
})

test('a write is a moment', () => {
  const at = { today: '2026-12-23' }
  assert.equal(momentOfWrite(post('/api/tasks/7/edit', { date: '2026-12-24' }), at), 'moved')
  assert.equal(momentOfWrite(post('/api/tasks/7/edit', { date: '2026-12-24' }), { ...at, movedTimes: 3 }), 'again')
  assert.equal(momentOfWrite(post('/api/tasks/7/edit', { title: 'x' }), at), null)
  assert.equal(momentOfWrite(post('/api/arcana/works/7/postpone'), at), 'moved')
  assert.equal(momentOfWrite(post('/api/tasks/7/cancel'), at), 'dropped')
  assert.equal(momentOfWrite(post('/api/tasks/7/done'), at), null)
  assert.equal(momentOfWrite(post('/api/tasks'), at), 'added')
  assert.equal(momentOfWrite(post('/api/arcana/clients'), at), 'client')
  assert.equal(momentOfWrite(post('/api/undo'), at), null)
  assert.equal(movedTask(post('/api/tasks/7/edit', { date: '2026-12-24' }), at.today), '7')
  assert.equal(movedTask(post('/api/tasks/7/edit', { date: '2026-12-23' }), at.today), null)
})

test('a tick: one more, half, the last one, all', () => {
  assert.equal(momentOfTick(plan(1, 0, 0), true), 'done')
  assert.equal(momentOfTick(plan(1, 1, 0, 0), true), 'half')
  assert.equal(momentOfTick(plan(1, 1, 0), true), 'last')
  assert.equal(momentOfTick(plan(1, 1), true), 'all')
  assert.equal(momentOfTick(plan(1, 0), false), 'reopened')
})

test('the first word of a visit', () => {
  const visit = { night: false, hour: 14, daysAway: 0, plan: 3, waiting: 0, weather: 'clear' }
  assert.equal(momentOfVisit(visit), 'hello')
  assert.equal(momentOfVisit({ ...visit, daysAway: 4 }), 'away')
  assert.equal(momentOfVisit({ ...visit, hour: 9 }), 'morning')
  assert.equal(momentOfVisit({ ...visit, hour: 1 }), 'late')
  assert.equal(momentOfVisit({ ...visit, weather: 'snow' }), 'snow')
  assert.equal(momentOfVisit({ ...visit, night: true, hour: 1 }), 'hello')
  assert.equal(momentOfVisit({ ...visit, plan: 0 }), 'empty')
  assert.equal(momentOfDay({ plan: plan(0, 0), waiting: [{ section: 'Дела, просрочено на 2 дн.' }] }), 'urgent')
  assert.equal(momentOfDay({ plan: plan(0, 0, 0, 0, 0, 0, 0), waiting: [] }), 'many')
  assert.equal(momentOfDay({ plan: plan(1, 1), waiting: [] }), null)
})

test('the same line is not said twice in a row', () => {
  for (let i = 0; i < 20; i++) assert.notEqual(pickLine(['а', 'б', 'в'], 'б', () => i / 20), 'б')
  assert.equal(pickLine(['а'], 'а'), 'а')
})

test('the figure stands at its edge and leaves the page its place', () => {
  for (const [width, height] of [[1440, 900], [1920, 1080], [1100, 700], [390, 844], [360, 740]]) for (const name of ['nexus', 'arcana']) {
    const at = layout({ width, height, name, })
    assert.ok(at.column < width * (width >= 1100 ? .31 : .5), `${name} ${width}: ${at.column}`)
    const [x] = onPage(rigs[name], at, 500, 400)
    assert.ok(name === 'nexus' ? x < width / 2 : x > width / 2)
    const [bx, by] = onDrawing(rigs[name], at, ...onPage(rigs[name], at, 500, 400))
    assert.ok(Math.abs(bx - 500) < 1e-6 && Math.abs(by - 400) < 1e-6)
  }
})

test('the sun goes from his hands under the sea, the moon from under it to hers, and back', () => {
  const hands = { nexus: [200, 400, 50], arcana: [1200, 420, 52], back: [40, 380, 50] }
  const sea = [720, 830, 30, 150]
  for (const toNight of [true, false]) {
    assert.deepEqual(flight(0, toNight, hands, sea).sun, toNight ? hands.back : hands.nexus)
    assert.deepEqual(flight(1, toNight, hands, sea).moon, hands.arcana)
    const middle = flight(.5, toNight, hands, sea)
    assert.ok(middle.sun[1] > sea[1] && middle.moon[1] > sea[1])
    let before = flight(0, toNight, hands, sea)
    for (let p = .005; p <= 1; p += .005) {               // nothing jumps while it is seen
      const now = flight(p, toNight, hands, sea)
      if (p < .31) assert.ok(Math.hypot(now.sun[0] - before.sun[0], now.sun[1] - before.sun[1]) < 60, `sun at ${p}`)
      if (p > .72) assert.ok(Math.hypot(now.moon[0] - before.moon[0], now.moon[1] - before.moon[1]) < 60, `moon at ${p}`)
      before = now
    }
    const both = poses(.5, toNight)
    assert.equal(toNight ? both.nexus.pose : both.arcana.pose, toNight ? 'yawn' : 'yawn0')
    assert.ok(both.nexus.here && both.arcana.here && !both.nexus.hold && !both.arcana.hold)
  }
})
