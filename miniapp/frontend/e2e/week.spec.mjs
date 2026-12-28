import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const phone = () => test.info().project.name === 'phone'
const open = async (page, { path = '/nexus', loose = [] } = {}) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const data = makeData()
  data.nexus.streak.today = true            // the card of the first tick of the day would stand over the page
  data.nexus.loose = loose.map(([id, title]) => ({ ...data.nexus.plan[0], id, title, time: '', date: '', section: 'Дом' }))
  const api = await mockApi(page, data)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(path)
  await expect(page.locator('.plan')).toBeVisible()
  await page.getByRole('button', { name: 'Неделя' }).click()
  await expect(page.locator('.wk-day').first()).toBeVisible()
  return { ...api, errors }
}
const day = (page, date) => page.locator(`[data-day="${date}"]`)
const item = (page, title) => page.locator('.wk-item', { hasText: title })
const edits = (api) => api.calls.filter((c) => c.path.endsWith('/edit')).map((c) => [c.path, c.body])
const drag = async (page, from, to) => {
  const a = await from.boundingBox(), b = await to.boundingBox()
  await page.mouse.move(a.x + 40, a.y + 10)
  await page.mouse.down()
  await page.mouse.move(b.x + b.width / 2, b.y + b.height - 12, { steps: 8 })
  await expect(page.locator('.carried')).toBeVisible()
  await page.mouse.up()
}

test('seven days from today, the daily ones said once', async ({ page }) => {
  const api = await open(page)
  await expect(page.locator('[data-day]')).toHaveCount(7)
  await expect(day(page, '2026-12-23')).toContainText('Созвон по проекту')
  await expect(day(page, '2026-12-25')).toContainText('Забрать посылку')
  await expect(page.locator('.week .daily')).toHaveText('Каждый день: Полить цветы')
  await expect(page.locator('.leaf small')).toHaveText('23 – 29 дек')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  expect(api.errors).toEqual([])
})

test('a drag puts a thing on another day, its hour is not touched', async ({ page }) => {
  test.skip(phone(), 'by a mouse')
  const api = await open(page, { loose: [['51', 'Разобрать полку']] })
  await drag(page, item(page, 'Забрать посылку'), day(page, '2026-12-26'))
  await expect(day(page, '2026-12-26')).toContainText('Забрать посылку')
  await expect(day(page, '2026-12-25')).not.toContainText('Забрать посылку')
  await drag(page, item(page, 'Разобрать полку'), day(page, '2026-12-24'))
  await expect(day(page, '2026-12-24')).toContainText('Разобрать полку')
  expect(edits(api)).toEqual([['/api/tasks/31/edit', { date: '2026-12-26' }], ['/api/tasks/51/edit', { date: '2026-12-24' }]])
  await expect(page.locator('.task-card')).toHaveCount(0)
  expect(api.errors).toEqual([])
})

test('dropped outside a day it stays', async ({ page }) => {
  test.skip(phone(), 'by a mouse')
  const api = await open(page)
  await drag(page, item(page, 'Забрать посылку'), page.locator('.rail'))
  await expect(day(page, '2026-12-25')).toContainText('Забрать посылку')
  expect(edits(api)).toEqual([])
})

test('a press on the empty place writes a thing on that day, with its hour', async ({ page }) => {
  const api = await open(page)
  await day(page, '2026-12-27').locator('.wk-room').click()
  const input = page.getByRole('textbox', { name: 'Новое дело, 2026-12-27' })
  await input.fill('позвонить мастеру в 12:30')
  await input.press('Enter')
  await expect(day(page, '2026-12-27')).toContainText('позвонить мастеру')
  expect(api.calls.filter((c) => c.path === '/api/tasks').map((c) => c.body)).toEqual([{ title: 'позвонить мастеру', date: '2026-12-27T12:30:00', reminder_min: 0 }])
  expect(api.errors).toEqual([])
})

test('a thing opens its card, a tick stays only on today, «День» leads back', async ({ page }) => {
  const api = await open(page)
  await item(page, 'Забрать посылку').locator('.grow').click()
  await expect(page.locator('.task-card')).toBeVisible()
  await page.locator('.sheet').getByRole('button', { name: 'Закрыть' }).click()
  await expect(day(page, '2026-12-25').locator('.ck')).toHaveCount(0)
  await item(page, 'Созвон по проекту').locator('.ck').click()
  await expect(item(page, 'Созвон по проекту')).toHaveClass(/done/)
  await page.locator('.views').getByRole('button', { name: 'День' }).click()
  await expect(page.locator('.plan')).toBeVisible()
  expect(api.errors).toEqual([])
})

test('leafed further and back', async ({ page }) => {
  await open(page)
  await expect(page.getByRole('button', { name: 'Раньше' })).toBeDisabled()
  await page.getByRole('button', { name: 'Дальше' }).click()
  await expect(day(page, '2026-12-30')).toBeVisible()
  await page.getByRole('button', { name: 'Раньше' }).click()
  await expect(day(page, '2026-12-23')).toBeVisible()
})

test('in Arcana the small hours belong to the night before', async ({ page }) => {
  const api = await open(page, { path: '/arcana' })
  await day(page, '2026-12-26').locator('.wk-room').click()
  const input = page.getByRole('textbox', { name: 'Новое дело, 2026-12-26' })
  await input.fill('свеча в 2:00')
  await input.press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.path === '/api/arcana/works').map((c) => c.body)).toMatchObject([{ title: 'свеча', date: '2026-12-27', deadline_time: '02:00' }])
  expect(api.errors).toEqual([])
})
