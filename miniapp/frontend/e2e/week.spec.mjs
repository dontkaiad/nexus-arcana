import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const phone = () => test.info().project.name === 'phone'
const open = async (page, { path = '/nexus', loose = [], past = [], later = [] } = {}) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const data = makeData()
  data.nexus.streak.today = true            // the card of the first tick of the day would stand over the page
  data.nexus.loose = loose.map(([id, title]) => ({ ...data.nexus.plan[0], id, title, time: '', date: '', section: 'Дом' }))
  data.past = past.map(([id, title, date]) => ({ ...data.nexus.plan[0], id, title, time: '', date, section: 'Дом' }))
  data.later = later.map(([id, title, date, stands]) => ({ ...data.nexus.plan[0], id, title, time: '', date, stands, section: 'Дом' }))
  const api = await mockApi(page, data)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(path)
  await expect(page.locator('.plan')).toBeVisible()
  if (phone()) await page.locator('.app-nav').getByText(path === '/arcana' ? 'Практика' : 'Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: path === '/arcana' ? 'Работы' : 'Все дела' }).click()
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
  await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 8 })
  await expect(page.locator('.carried')).toBeVisible()
  await page.mouse.up()
}

test('seven days from today, the daily ones said once', async ({ page }) => {
  const api = await open(page)
  await expect(page.locator('[data-day]')).toHaveCount(7)
  await expect(day(page, '2026-12-23')).toContainText('Созвон по проекту')
  await expect(day(page, '2026-12-25')).toContainText('Забрать посылку')
  await expect(page.locator('.wk-top .daily')).toHaveText('Каждый день: Полить цветы')
  await expect(page.locator('.leaf b')).toHaveText('23 – 29 дек')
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

test('what was left, what comes later: everything open is here, and goes to a day', async ({ page }) => {
  const api = await open(page, { past: [['61', 'Отдать пальто', '2026-12-20']], later: [['63', 'Продлить страховку', '2027-01-14', '14 янв']], loose: [['51', 'Разобрать полку']] })
  await expect(page.getByRole('group', { name: 'Раньше' })).toContainText('Отдать пальто')
  await expect(page.getByRole('group', { name: 'Позже' })).toContainText('14 янв')
  await expect(page.getByRole('group', { name: 'Без даты' })).toContainText('Разобрать полку')
  if (!phone()) {
    await drag(page, item(page, 'Отдать пальто'), day(page, '2026-12-24'))
    await expect(day(page, '2026-12-24')).toContainText('Отдать пальто')
    expect(edits(api)).toEqual([['/api/tasks/61/edit', { date: '2026-12-24' }]])
  }
  await page.getByRole('button', { name: 'Закрытые' }).click()
  await expect(page.locator('[data-day]')).toHaveCount(0)
  await page.getByRole('button', { name: 'К неделе' }).click()
  await expect(page.locator('[data-day]')).toHaveCount(7)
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
  await day(page, '2026-12-27').getByRole('button', { name: 'Новое дело' }).click()
  const input = page.getByRole('textbox', { name: 'Новое дело, 2026-12-27' })
  await input.fill('позвонить мастеру в 12:30')
  await input.press('Enter')
  await expect(day(page, '2026-12-27')).toContainText('позвонить мастеру')
  expect(api.calls.filter((c) => c.path === '/api/tasks').map((c) => c.body)).toEqual([{ title: 'позвонить мастеру', date: '2026-12-27T12:30:00', reminder_min: 0 }])
  expect(api.errors).toEqual([])
})

test('a thing opens its card, a tick stays only on today, the day screen is only the day', async ({ page }) => {
  const api = await open(page)
  await item(page, 'Забрать посылку').locator('.grow').click()
  await expect(page.locator('.task-card')).toBeVisible()
  await page.locator('.sheet').getByRole('button', { name: 'Закрыть' }).click()
  await expect(day(page, '2026-12-25').locator('.ck')).toHaveCount(0)
  await item(page, 'Созвон по проекту').locator('.ck').click()
  await expect(item(page, 'Созвон по проекту')).toHaveClass(/done/)
  await page.goBack()
  if (phone()) await page.goBack()
  await expect(page.locator('.plan')).toBeVisible()
  await expect(page.locator('.week')).toHaveCount(0)
  expect(api.errors).toEqual([])
})

test('leafed further and back', async ({ page }) => {
  await open(page)
  await expect(page.getByRole('button', { name: 'Неделя назад' })).toBeDisabled()
  await page.getByRole('button', { name: 'Неделя вперёд' }).click()
  await expect(day(page, '2026-12-30')).toBeVisible()
  await page.getByRole('button', { name: 'Неделя назад' }).click()
  await expect(day(page, '2026-12-23')).toBeVisible()
})

test('in Arcana the small hours belong to the night before', async ({ page }) => {
  const api = await open(page, { path: '/arcana' })
  await day(page, '2026-12-26').getByRole('button', { name: 'Новое дело' }).click()
  const input = page.getByRole('textbox', { name: 'Новое дело, 2026-12-26' })
  await input.fill('свеча в 2:00')
  await input.press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.path === '/api/arcana/works').map((c) => c.body)).toMatchObject([{ title: 'свеча', date: '2026-12-27', deadline_time: '02:00' }])
  expect(api.errors).toEqual([])
})
