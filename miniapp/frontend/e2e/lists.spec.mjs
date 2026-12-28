// «Нажала, и сразу записано» for the things to buy and the things at home (#491, part 2).
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const open = async (page, rules, data = makeData()) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, data, rules)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  const phone = test.info().project.name === 'phone'
  if (phone) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone ? '.tile' : '.rail button', { hasText: 'Покупки' }).click()
  await expect(page.locator('.itemlist')).toBeVisible()
  return { ...api, errors }
}
const thing = (page, name) => page.locator('.itemlist .item', { hasText: name })
const sent = (api, path) => api.calls.filter((c) => c.path === path)
const shot = (page, name) => process.env.SHOTS && page.screenshot({ path: `${process.env.SHOTS}/${name}-${test.info().project.name}.png` })
const card = (page) => page.locator('.task-card.thing')

test('a slow network: the word «сохраняется» beside the thing, three presses send one request', async ({ page }) => {
  const api = await open(page, { 'PATCH /api/lists/72': { delay: 5000 }, 'POST /api/lists/73/checkout': { delay: 1500 } })
  await page.getByRole('button', { name: 'Переименовать: Молоко' }).click()
  await page.getByRole('textbox', { name: 'Название' }).fill('Молоко 2 л')
  await page.keyboard.press('Enter')
  await expect(thing(page, 'Молоко 2 л').locator('.savemark')).toContainText('сохраняется', { timeout: 700 })
  await shot(page, 'saving')
  await expect(thing(page, 'Молоко 2 л').locator('.savemark')).toContainText('сохранено', { timeout: 9000 })

  const tick = page.locator('.itemlist .ck[aria-label="Лампочка E14"]')
  await tick.click()
  await tick.click({ force: true, timeout: 500 }).catch(() => {})
  await tick.click({ force: true, timeout: 500 }).catch(() => {})
  await expect.poll(() => sent(api, '/api/lists/73/checkout').length).toBe(1)
  await page.waitForTimeout(1800)
  expect(sent(api, '/api/lists/73/checkout')).toHaveLength(1)
  expect(api.errors).toEqual([])
})

test('a server error: the value returns, «повторить» sends the same words again', async ({ page }) => {
  const rules = { 'PATCH /api/lists/72': { status: 500 } }
  const api = await open(page, rules)
  await page.getByRole('button', { name: 'Переименовать: Молоко' }).click()
  await page.getByRole('textbox', { name: 'Название' }).fill('Молоко безлактозное')
  await page.keyboard.press('Enter')
  const mark = thing(page, 'Молоко').locator('.savemark')
  await expect(mark).toContainText('не сохранилось')
  await expect(page.getByRole('button', { name: 'Переименовать: Молоко' })).toBeVisible()
  await shot(page, 'failed')
  delete rules['PATCH /api/lists/72']
  await mark.getByRole('button', { name: 'повторить' }).click()
  await expect(page.getByRole('button', { name: 'Переименовать: Молоко безлактозное' })).toBeVisible()
  expect(sent(api, '/api/lists/72').map((c) => c.body)).toEqual([{ name: 'Молоко безлактозное' }, { name: 'Молоко безлактозное' }])
  expect(api.errors).toEqual([])
})

test('a tick the server refused: the thing is back among the open ones and can be sent again', async ({ page }) => {
  const rules = { 'POST /api/lists/73/checkout': { status: 500 } }
  const api = await open(page, rules)
  await page.locator('.itemlist .ck[aria-label="Лампочка E14"]').click()
  const mark = thing(page, 'Лампочка E14').locator('.savemark')
  await expect(mark).toContainText('не сохранилось')
  await expect(page.locator('.itemlist .ck[aria-label="Лампочка E14"]')).toHaveAttribute('aria-pressed', 'false')
  delete rules['POST /api/lists/73/checkout']
  await mark.getByRole('button', { name: 'повторить' }).click()
  await expect(thing(page, 'Лампочка E14')).toHaveCount(0)        // it has left for «Куплено»
  expect(sent(api, '/api/lists/73/checkout')).toHaveLength(2)
  expect(api.errors).toEqual([])
})

test('two quick presses on a tile go one after another, the last one stands', async ({ page }) => {
  const api = await open(page, { 'PATCH /api/lists/71': { delay: 700 } })
  await page.getByRole('button', { name: 'Открыть: Корм котам' }).click()
  const prio = card(page).getByRole('group', { name: 'Приоритет' })
  await prio.getByRole('button', { name: 'Важно' }).click()
  await prio.getByRole('button', { name: 'Потом' }).click()
  await expect(prio.getByRole('button', { name: 'Потом' })).toHaveAttribute('aria-pressed', 'true')
  await expect(card(page).locator('.savemark')).toContainText('сохранено', { timeout: 5000 })
  await expect(prio.getByRole('button', { name: 'Потом' })).toHaveAttribute('aria-pressed', 'true')
  expect(sent(api, '/api/lists/71').map((c) => c.body.priority)).toEqual(['🟡', '⚪'])
  expect(api.errors).toEqual([])
})

test('a slow search keeps the rows on the screen', async ({ page }) => {
  const rules = {}
  const api = await open(page, rules)
  Object.assign(rules, { 'GET /api/lists': { delay: 2000 } })
  const before = await page.locator('.itemlist .item').count()
  if (test.info().project.name === 'phone') await page.locator('.app-header').getByRole('button', { name: 'Поиск' }).click()
  await page.getByPlaceholder('Поиск', { exact: true }).fill('мол')
  await page.waitForTimeout(400)
  await expect(page.locator('.itemlist .item')).toHaveCount(before)
  await expect(page.locator('.section-body .skeleton')).toHaveCount(0)
  await shot(page, 'search')
  expect(api.errors).toEqual([])
})

test('a delete asks in place, without a browser window', async ({ page }) => {
  const api = await open(page, {})
  page.on('dialog', () => { throw new Error('a browser dialog') })
  await page.getByRole('button', { name: 'Открыть: Скотч' }).click()
  await card(page).getByRole('button', { name: 'Ещё' }).click()
  await card(page).getByRole('button', { name: 'Удалить' }).click()
  expect(sent(api, '/api/lists/74/delete')).toHaveLength(0)
  await card(page).getByRole('button', { name: 'Точно удалить?' }).click()
  await expect.poll(() => sent(api, '/api/lists/74/delete').length).toBe(1)
  expect(api.errors).toEqual([])
})

// Without the network a press waits in the offline queue; the mark beside the thing follows what becomes of it.
const offline = (page) => page.context().setOffline(true)
const online = (page) => page.context().setOffline(false)
const rename = async (page, from, to) => {
  await page.getByRole('button', { name: `Переименовать: ${from}` }).click()
  await page.getByRole('textbox', { name: 'Название' }).fill(to)
  await page.keyboard.press('Enter')
}
const waiting = (page) => page.evaluate(() => JSON.parse(localStorage.getItem('nx_outbox_v1') || '[]').length)

test('without the network: the press waits, goes when the network is back and says «сохранено»', async ({ page }) => {
  const api = await open(page, {})
  await offline(page)
  await rename(page, 'Молоко', 'Кефир')
  const mark = thing(page, 'Кефир').locator('.savemark')
  await expect(mark).toContainText('ждёт сети')
  await shot(page, 'queued')
  expect(sent(api, '/api/lists/72')).toHaveLength(0)
  await online(page)
  await expect(mark).toContainText('сохранено')
  await expect(thing(page, 'Кефир').locator('.savemark')).toHaveCount(0)
  await expect(page.getByRole('button', { name: 'Переименовать: Кефир' })).toBeVisible()
  expect(sent(api, '/api/lists/72')).toHaveLength(1)
  expect(await waiting(page)).toBe(0)
  expect(api.errors).toEqual([])
})

test('without the network, then refused: the old value is back, «повторить» sends it again', async ({ page }) => {
  const rules = { 'PATCH /api/lists/72': { status: 422 } }
  const api = await open(page, rules)
  await offline(page)
  await rename(page, 'Молоко', 'Кефир')
  await expect(thing(page, 'Кефир').locator('.savemark')).toContainText('ждёт сети')
  await online(page)
  const mark = thing(page, 'Молоко').locator('.savemark')
  await expect(mark).toContainText('не сохранилось')
  await expect(page.getByRole('button', { name: 'Переименовать: Молоко' })).toBeVisible()
  delete rules['PATCH /api/lists/72']
  await mark.getByRole('button', { name: 'повторить' }).click()
  await expect(page.getByRole('button', { name: 'Переименовать: Кефир' })).toBeVisible()
  expect(sent(api, '/api/lists/72').map((c) => c.body)).toEqual([{ name: 'Кефир' }, { name: 'Кефир' }])
  expect(api.errors).toEqual([])
})

test('two edits of one thing without the network: one result does not take the other off', async ({ page }) => {
  const api = await open(page, { 'PATCH /api/lists/71': { delay: 1200 } })
  await offline(page)
  await rename(page, 'Корм котам', 'Корм Тучке')
  await page.getByRole('button', { name: 'Открыть: Корм Тучке' }).click()
  const prio = card(page).getByRole('group', { name: 'Приоритет' })
  await prio.getByRole('button', { name: 'Потом' }).click()
  await expect(card(page).locator('.savemark')).toContainText('ждёт сети')
  expect(await waiting(page)).toBe(2)
  await online(page)
  await expect.poll(() => waiting(page)).toBe(1)                  // the first has gone, the second is on its way
  await expect(card(page).locator('.savemark')).toContainText('ждёт сети')
  await expect(prio.getByRole('button', { name: 'Потом' })).toHaveAttribute('aria-pressed', 'true')
  await expect(card(page).locator('.savemark')).toContainText('сохранено', { timeout: 6000 })
  await expect(prio.getByRole('button', { name: 'Потом' })).toHaveAttribute('aria-pressed', 'true')
  expect(sent(api, '/api/lists/71').map((c) => c.body)).toEqual([{ name: 'Корм Тучке' }, { priority: '⚪' }])
  expect(api.errors).toEqual([])
})

test('a purchase with a price without the network makes one expense', async ({ page }) => {
  const data = makeData()
  const api = await open(page, {}, data)
  await offline(page)
  const tick = page.locator('.itemlist .ck[aria-label="Корм котам"]')
  await tick.click()
  await tick.click({ force: true, timeout: 500 }).catch(() => {})
  await expect.poll(() => waiting(page)).toBe(1)
  await online(page)
  await expect.poll(() => sent(api, '/api/lists/71/checkout').length).toBe(1)
  await expect.poll(() => waiting(page)).toBe(0)
  await expect(thing(page, 'Корм котам')).toHaveCount(0)
  expect(sent(api, '/api/lists/71/checkout')).toHaveLength(1)
  expect(data.spent).toEqual([{ id: '71', amount: 900 }])
  expect(api.errors).toEqual([])
})

test('the tags of a note are changed in place, a new one is written', async ({ page }) => {
  const api = await mockApi(page, makeData())
  await page.goto('/nexus?tab=brain')
  await expect(page.locator('.plan, .tile').first()).toBeVisible()
  if (test.info().project.name === 'phone' && await page.locator('.tile').count() === 0) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(test.info().project.name === 'phone' ? '.tile' : '.rail button', { hasText: 'Заметки' }).click()
  const note = page.locator('.note', { hasText: 'Плейлист' })
  await note.locator('.grow').click()
  await expect(note.getByRole('button', { name: '💡 Идея', exact: true })).toBeDisabled()          // the last one stays
  await note.getByRole('button', { name: '🏠 Дом' }).click()
  await note.getByRole('button', { name: '💡 Идея', exact: true }).click()
  await expect(note.locator('small')).toContainText('🏠 Дом, 2026-12-20')
  await note.getByLabel('Новый тег').fill('Музыка')
  await page.keyboard.press('Enter')
  await expect(note.locator('small')).toContainText('🏠 Дом, Музыка')
  await expect(note.getByLabel('Новый тег')).toHaveValue('')
  expect(api.calls.map((c) => c.body?.tags).filter(Boolean)).toEqual([['💡 Идея', '🏠 Дом'], ['🏠 Дом'], ['🏠 Дом', 'Музыка']])
  await page.screenshot({ path: `test-results/note-tags-${test.info().project.name}.png` })
})
