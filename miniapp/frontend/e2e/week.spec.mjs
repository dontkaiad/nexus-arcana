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
  await expect(page.locator('[data-day]').first()).toBeVisible()
  return { ...api, errors }
}
const day = (page, date) => page.locator(`[data-day="${date}"]`)
const item = (page, title) => page.locator('.wk-item, .wg-block', { hasText: title })
// on the computer a thing with an hour stands in the grid, under the head of its day
const on = (page, date, title) => (phone() ? day(page, date) : page.locator(`[data-day="${date}"], [data-on="${date}"]`)).filter({ hasText: title })
const hourY = (page, h) => page.locator('.wg-grid .hour', { hasText: new RegExp(`^${h}:00$`) }).evaluate((n) => n.getBoundingClientRect().top)
const midX = async (page, date) => { const b = await day(page, date).boundingBox(); return b.x + b.width / 2 }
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
  await expect(on(page, '2026-12-23', 'Созвон по проекту')).toBeVisible()
  await expect(on(page, '2026-12-25', 'Забрать посылку')).toBeVisible()
  await expect(page.locator('.wk-top .daily')).toHaveText('Каждый день: Полить цветы')
  await expect(page.locator('.leaf b')).toHaveText('23 – 29 дек')
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  expect(api.errors).toEqual([])
})

test('a block goes to another day and hour, becomes longer, and goes up to the days without an hour', async ({ page }) => {
  test.skip(phone(), 'the grid is of the computer')
  const api = await open(page, { loose: [['51', 'Разобрать полку']] })
  const pull = async (x0, y0, x, y) => { await page.mouse.move(x0, y0); await page.mouse.down(); await page.mouse.move(x, y, { steps: 8 }); await page.mouse.up() }
  let b = await item(page, 'Забрать посылку').boundingBox()
  await pull(b.x + 20, b.y + 5, await midX(page, '2026-12-26'), await hourY(page, 15) + 6)
  await expect(on(page, '2026-12-26', 'Забрать посылку')).toBeVisible()
  await expect.poll(() => edits(api)).toEqual([['/api/tasks/31/edit', { date: '2026-12-26', deadline_time: '15:00' }]])
  b = await item(page, 'Забрать посылку').boundingBox()
  const hour = await hourY(page, 16) - await hourY(page, 15)
  await pull(b.x + 20, b.y + b.height - 3, b.x + 20, await hourY(page, 15) + hour * 2)
  await expect.poll(() => edits(api)[1]).toEqual(['/api/tasks/31/edit', { duration_min: 120, explicit_duration: true }])
  b = await item(page, 'Забрать посылку').boundingBox()
  expect(Math.abs(b.height - 2 * (await hourY(page, 16) - await hourY(page, 15)))).toBeLessThan(5)
  const head = await day(page, '2026-12-28').boundingBox()
  await pull(b.x + 20, b.y + 5, head.x + head.width / 2, head.y + 12)
  await expect.poll(() => edits(api).slice(2)).toEqual([['/api/tasks/31/edit', { date: '2026-12-28' }], ['/api/tasks/31/edit', { no_time: true }]])
  await expect(page.locator('.task-card')).toHaveCount(0)
  await item(page, 'Разобрать полку').scrollIntoViewIfNeeded()
  b = await item(page, 'Разобрать полку').boundingBox()
  await pull(b.x + 30, b.y + 8, await midX(page, '2026-12-24'), await hourY(page, 20) + 5)
  await expect.poll(() => edits(api)[4]).toEqual(['/api/tasks/51/edit', { date: '2026-12-24', deadline_time: '20:00' }])
  expect(api.errors).toEqual([])
})

test('what was left, what comes later: everything open is here, and goes to a day', async ({ page }) => {
  const api = await open(page, { past: [['61', 'Отдать пальто', '2026-12-20']], later: [['63', 'Продлить страховку', '2027-01-14', '14 янв']], loose: [['51', 'Разобрать полку']] })
  await expect(page.getByRole('group', { name: 'Раньше' })).toContainText('Отдать пальто')
  await expect(page.getByRole('group', { name: 'Позже' })).toContainText('14 янв')
  await expect(page.getByRole('group', { name: 'Без даты' })).toContainText('Разобрать полку')
  if (!phone()) {
    await item(page, 'Отдать пальто').scrollIntoViewIfNeeded()
    await drag(page, item(page, 'Отдать пальто'), day(page, '2026-12-24').locator('h3'))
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
  await expect(on(page, '2026-12-25', 'Забрать посылку')).toBeVisible()
  expect(edits(api)).toEqual([])
})

test('a press on the empty place writes a thing on that day, with its hour', async ({ page }) => {
  const api = await open(page)
  if (!phone()) {
    await page.mouse.click(await midX(page, '2026-12-27'), await hourY(page, 12) + 20)
    const line = page.getByRole('textbox', { name: /Новое дело, 12:/ })
    await line.fill('позвонить мастеру')
    await line.press('Enter')
    await expect(on(page, '2026-12-27', 'позвонить мастеру')).toBeVisible()
    expect(api.calls.filter((c) => c.path === '/api/tasks' && c.body).map((c) => c.body)).toEqual([{ title: 'позвонить мастеру', date: '2026-12-27T12:30:00', duration_min: 60, reminder_min: 0 }])
    return
  }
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
  await expect(item(page, 'Забрать посылку').locator('.ck')).toHaveCount(0)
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
  test.skip(!phone(), 'on the computer the hour is pressed itself')
  const api = await open(page, { path: '/arcana' })
  await day(page, '2026-12-26').getByRole('button', { name: 'Новое дело' }).click()
  const input = page.getByRole('textbox', { name: 'Новое дело, 2026-12-26' })
  await input.fill('свеча в 2:00')
  await input.press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.path === '/api/arcana/works').map((c) => c.body)).toMatchObject([{ title: 'свеча', date: '2026-12-27', deadline_time: '02:00' }])
  expect(api.errors).toEqual([])
})

test('the urgent is marked, «потом» is paler: the colour is the category', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const data = makeData()
  data.nexus.streak.today = true
  const like = data.nexus.plan[0]
  data.nexus.plan = [['1', 'Срочное', '🔴'], ['2', 'Обычное', '🟡'], ['3', 'Неспешное', '⚪']].map(([id, title, prio], i) => ({ ...like, id, title, prio, time: `1${i * 2}:00`, section: 'Дом' }))
  await mockApi(page, data)
  await page.goto('/nexus')
  const seen = async (box) => {
    await expect(box.filter({ hasText: 'Срочное' }).getByRole('img', { name: 'Срочно' })).toBeVisible()
    for (const other of ['Обычное', 'Неспешное']) await expect(box.filter({ hasText: other }).getByRole('img')).toHaveCount(0)
    const shade = (title) => box.filter({ hasText: title }).evaluate((n) => getComputedStyle(n).backgroundColor)
    expect(await shade('Срочное')).toBe(await shade('Обычное'))
    expect(await shade('Неспешное')).not.toBe(await shade('Обычное'))
  }
  await seen(page.locator('.plan .block'))
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Все дела' }).click()
  await seen(page.locator('[data-day="2026-12-23"] .wk-item, .wg-block'))
})

test('a pulled edge follows the hand, whether the thing had a length or not', async ({ page }) => {
  test.skip(phone(), 'the grid is on the computer')
  const api = await open(page)
  const block = on(page, '2026-12-23', 'Созвон по проекту')
  const was = await block.boundingBox()
  const h = await hourY(page, 20) - await hourY(page, 19)
  const [x, y] = [was.x + was.width / 2, was.y + was.height - 3]
  await page.mouse.move(x, y); await page.mouse.down(); await page.mouse.move(x, y + h, { steps: 8 })
  const held = await block.boundingBox()
  expect(Math.abs(held.height - was.height - h)).toBeLessThan(h / 4)
  await page.mouse.up()
  await expect.poll(() => edits(api).length).toBe(1)
  expect(Math.abs((await block.boundingBox()).height - held.height)).toBeLessThan(2)
})

test('the card opened from the week has its subtasks, the checklists stand here and not among the purchases', async ({ page }) => {
  const api = await open(page)
  api.data.ahead[0].subtasks = [{ id: 's1', title: 'Взять паспорт', done: false }]
  await page.getByRole('button', { name: 'Неделя вперёд' }).click()
  await expect(page.locator('.leaf b')).toHaveText('30 – 5 дек')
  await page.getByRole('button', { name: 'Неделя назад' }).click()
  await expect(page.locator('.leaf b')).toHaveText('23 – 29 дек')
  await item(page, 'Забрать посылку').locator('.grow').click()
  await expect(page.locator('.task-card .points')).toContainText('Взять паспорт')
  await page.goBack()
  await expect(page.locator('.task-card')).toHaveCount(0)
  await page.getByRole('button', { name: 'Чеклисты' }).click()
  await expect(page.getByText('Нет активных чеклистов')).toBeVisible()
  expect(api.errors).toEqual([])
})
