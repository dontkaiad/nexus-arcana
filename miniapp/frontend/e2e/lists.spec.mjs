// «Нажала, и сразу записано» for the things to buy and the things at home (#491, part 2).
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const open = async (page, rules) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, makeData(), rules)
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
