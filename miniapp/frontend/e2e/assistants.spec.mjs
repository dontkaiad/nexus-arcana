// «Что меняли помощники» (#495): groups, one undo and a group undo, a refusal, a slow and a broken server.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const row = (key, over = {}) => ({ key, source: key.split(':')[0], id: Number(key.split(':')[1]), at: '2026-12-20T12:05:00+00:00',
  action: 'Добавил в покупки', title: 'Корм для Тучки', changes: [], actor: 'assistant', state: 'open', ...over })
const ROWS = [
  row('memory:3', { action: 'Изменил факт', title: '', changes: [{ label: '', was: 'Тучка любит коробки', now: 'Тучка любит большие коробки' }] }),
  row('lists:2', { at: '2026-12-20T12:01:00+00:00' }),
  row('atelier:9', { at: '2026-12-20T09:00:00+00:00', actor: 'unknown', action: 'Изменил вещь', title: 'Футболка Пончик',
    changes: [{ label: 'заметки', was: 'пусто', now: 'стирать отдельно' }] }),
  row('idea:1', { at: '2026-12-01T09:00:00+00:00', action: 'Записал идею', title: 'Домик для Рыжика', state: 'expired' }),
]

const open = async (page, rules = {}, prepare = () => {}) => {
  const data = makeData()
  data.assistants = { rows: structuredClone(ROWS), unavailable: [], next: null, refuse: {} }
  prepare(data.assistants)
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, data, rules)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  page.on('dialog', (d) => d.accept())
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  const phone = test.info().project.name === 'phone'
  if (phone) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone ? '.tile' : '.rail button', { hasText: 'Память' }).click()
  await page.getByText('Что меняли помощники').click()
  return { ...api, data, errors, win: page.locator('.sky-window') }
}
const sent = (api) => api.calls.filter((c) => c.path === '/api/assistants/undo').map((c) => c.body.keys)
const line = (api, key) => api.win.locator(`[data-row="${key}"]`)

test('rows are grouped by author and time, and an expired one has no button', async ({ page }) => {
  const api = await open(page)
  await expect(api.win.getByText('помощник · ').first()).toContainText('2 записи')
  await expect(api.win.getByText('автор неизвестен')).toBeVisible()
  await expect(line(api, 'memory:3')).toContainText('Тучка любит коробки → Тучка любит большие коробки')
  await expect(line(api, 'idea:1')).toContainText('срок отмены вышел')
  await expect(line(api, 'idea:1').getByRole('button')).toHaveCount(0)
  await page.waitForTimeout(1200)      // the window has faded in
  await page.screenshot({ path: `test-results/assistants-${test.info().project.name}.png` })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  expect(api.errors).toEqual([])
})

test('a group asks how many, and says which did not come back', async ({ page }) => {
  const api = await open(page, {}, (a) => { a.refuse = { 'lists:2': 'Ты это уже меняла, оставил как есть' } })
  let asked = ''
  page.on('dialog', (d) => { asked = d.message() })
  await api.win.getByRole('button', { name: 'Отменить все (2)' }).click()
  await expect(line(api, 'memory:3')).toContainText('отменено')
  await expect(api.win.getByText('Не отменилось 1: Корм для Тучки')).toBeVisible()
  await expect(line(api, 'lists:2')).toContainText('Ты это уже меняла')
  expect(asked).toBe('Отменить 2 записи?')
  expect(sent(api)).toEqual([['memory:3', 'lists:2']])
})

test('a slow server: the press is seen at once', async ({ page }) => {
  const api = await open(page, { 'POST /api/assistants/undo': { delay: 2500 } })
  await line(api, 'lists:2').getByRole('button', { name: 'Отменить' }).click()
  await expect(line(api, 'lists:2').locator('.savemark')).toContainText('сохраняется')
  await expect(line(api, 'lists:2').getByRole('button')).toHaveCount(0)
  await expect(line(api, 'lists:2').locator('.savemark')).toContainText('сохранено', { timeout: 9000 })
})

test('a server error: the row comes back and can be sent again', async ({ page }) => {
  const rules = { 'POST /api/assistants/undo': { status: 500, delay: 300 } }
  const api = await open(page, rules)
  await line(api, 'lists:2').getByRole('button', { name: 'Отменить' }).click()
  await expect(line(api, 'lists:2').locator('.savemark')).toContainText('не сохранилось', { timeout: 9000 })
  await expect(line(api, 'lists:2').getByRole('button', { name: 'Отменить' })).toBeVisible()
  delete rules['POST /api/assistants/undo']
  await line(api, 'lists:2').getByRole('button', { name: 'повторить' }).click()
  await expect(line(api, 'lists:2')).toContainText('отменено')
  expect(api.errors).toEqual([])
})

test('a silent Atelier is said plainly, the next page is added and hides no group button', async ({ page }) => {
  const api = await open(page, {}, (a) => { a.rows = a.rows.slice(0, 2); a.unavailable = ['atelier']; a.next = 'lists:2'
    a.page2 = [row('lists:1', { at: '2026-12-20T12:00:00+00:00', title: 'Миска' })] })
  await expect(api.win.getByText('Записей Ателье сейчас нет')).toBeVisible()
  await expect(api.win.getByRole('button', { name: /Отменить все/ })).toHaveCount(0)    // the visit may go on
  await api.win.getByRole('button', { name: 'Показать ещё' }).click()
  await expect(api.win.getByRole('button', { name: 'Отменить все (3)' })).toBeVisible()
})

test('a list that does not load says so and loads again', async ({ page }) => {
  const rules = { 'GET /api/assistants/writes': { status: 500 } }
  const api = await open(page, rules)
  await expect(api.win.getByText('Повторить')).toBeVisible({ timeout: 15000 })
  delete rules['GET /api/assistants/writes']
  await api.win.getByText('Повторить').click()
  await expect(line(api, 'lists:2')).toBeVisible()
})

// one visit of 60 rows, as a bulk edit of the wardrobe leaves it
const many = (a) => {
  a.rows = Array.from({ length: 60 }, (_, i) => row(`lists:${60 - i}`, { title: `Вещь ${60 - i}` }))
}
const keys = (from, to) => Array.from({ length: from - to + 1 }, (_, i) => `lists:${from - i}`)

test('a group of 60 goes in portions of 50, newest first', async ({ page }) => {
  const api = await open(page, { 'POST /api/assistants/undo': { delay: 700 } }, many)
  await api.win.getByRole('button', { name: 'Отменить все (60)' }).click()
  await expect(line(api, 'lists:1')).toContainText('отменено')
  await expect(line(api, 'lists:60')).toContainText('отменено')
  // the rows say «отменено» at the press; the second portion leaves only after the answer to the first
  await expect.poll(() => sent(api)).toEqual([keys(60, 11), keys(10, 1)])
  expect(api.errors).toEqual([])
})

test('a second portion that fails stops there, and its rows can be sent again', async ({ page }) => {
  const api = await open(page, {}, (a) => { many(a); a.rows = [...a.rows, ...Array.from({ length: 50 }, (_, i) => row(`idea:${50 - i}`))]; a.failPost = 2 })
  await api.win.getByRole('button', { name: 'Отменить все (110)' }).click()
  await expect(line(api, 'lists:10').locator('.savemark')).toContainText('не сохранилось', { timeout: 20000 })
  await expect(line(api, 'idea:1').getByRole('button', { name: 'повторить' })).toBeVisible()
  await expect(line(api, 'lists:11')).toContainText('отменено')
  expect(sent(api)).toHaveLength(2)                                   // the third portion was never sent
  await line(api, 'lists:10').getByRole('button', { name: 'повторить' }).click()
  await expect(line(api, 'lists:10')).toContainText('отменено')
  expect(sent(api)[2]).toEqual(['lists:10'])
  await expect(api.win.getByRole('button', { name: 'Отменить все (59)' })).toBeVisible()
})
