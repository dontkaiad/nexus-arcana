// The day of Nexus by the hour: invented things only.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const phone = () => test.info().project.name === 'phone'
const loose = (id, title) => ({ id, source: 'task', title, section: 'Дела', time: '', date: '', done: false, subtasks: [], cat: '', prio: '🟡', repeat: '', remind: false, dur: 0 })
const open = async (page, change = () => {}) => {
  await page.clock.setFixedTime(new Date('2026-12-23T14:20:00+03:00'))
  const data = makeData()
  data.nexus.waiting = []
  data.nexus.loose = ['Разобрать полку', 'Подписать коробки'].map((t, i) => loose(`4${i}`, t))
  change(data.nexus)
  const api = await mockApi(page, data)
  await page.goto('/nexus')
  await expect(page.locator('.plan.byhour .grid')).toBeVisible()
  return api
}
const block = (page, title) => page.locator('.plan.byhour .block', { hasText: title })
const edits = (api, id) => api.calls.filter((c) => c.path === `/api/tasks/${id}/edit`).map((c) => c.body)
const hour = (page) => page.evaluate(() => { const h = document.querySelectorAll('.plan.byhour .hour'); return h[1].getBoundingClientRect().top - h[0].getBoundingClientRect().top })
const yOf = (page, h) => page.evaluate((h) => { const all = [...document.querySelectorAll('.plan.byhour .hour')]; return all.find((x) => x.textContent === `${h}:00`).getBoundingClientRect().top }, h)
const drag = async (page, from, to, steps = 8) => { await page.mouse.move(from.x, from.y); await page.mouse.down(); await page.mouse.move(to.x, to.y, { steps }); await page.mouse.up() }
const middle = async (locator) => { const b = await locator.boundingBox(); return { x: b.x + b.width / 2, y: b.y + b.height / 2, box: b } }

test('a block stands at its hour and is as high as it lasts, the line of now is there', async ({ page }) => {
  await open(page, (d) => { d.plan[1].dur = 120 })
  const [box, h] = [await block(page, 'Собрать статью').boundingBox(), await hour(page)]
  expect(Math.abs(box.y - await yOf(page, 15))).toBeLessThan(3)
  expect(Math.abs(box.height - 2 * h)).toBeLessThan(5)
  await expect(block(page, 'Собрать статью')).toContainText('15:00–17:00')
  const now = (await page.locator('.plan.byhour .now').boundingBox()).y
  expect(Math.abs(now - (await yOf(page, 14) + h / 3))).toBeLessThan(4)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
})

test('a mouse moves a block, makes it longer, and the press that ends a drag opens nothing', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  const api = await open(page, (d) => { d.plan[1].dur = 60 })
  const h = await hour(page)
  const from = await middle(block(page, 'Собрать статью'))
  await drag(page, from, { x: from.x, y: from.y + h * 1.5 })
  await expect.poll(() => edits(api, '2')).toEqual([{ date: '2026-12-23', deadline_time: '16:30' }])
  await expect(block(page, 'Собрать статью')).toContainText('16:30–17:30')
  await expect(page.locator('.task-card')).toHaveCount(0)
  const { box } = await middle(block(page, 'Собрать статью'))
  await drag(page, { x: box.x + box.width / 2, y: box.y + box.height - 3 }, { x: box.x + box.width / 2, y: box.y + box.height - 3 + h })
  await expect.poll(() => edits(api, '2')[1]).toEqual({ duration_min: 120, explicit_duration: true })
  await expect(block(page, 'Собрать статью')).toContainText('16:30–18:30')
})

test('a thing without a date is dragged in; dropped beside the grid it stays where it was', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  const api = await open(page)
  const from = await middle(page.locator('.loose .take', { hasText: 'Разобрать полку' }))
  await drag(page, from, { x: from.x + 40, y: from.y + 60 })
  expect(edits(api, '40')).toEqual([])
  const grid = await page.locator('.plan.byhour .grid').boundingBox()
  await drag(page, from, { x: grid.x + grid.width / 2, y: await yOf(page, 17) + 6 })
  await expect.poll(() => edits(api, '40')).toEqual([{ date: '2026-12-23', deadline_time: '17:00' }])
  await expect(block(page, 'Разобрать полку')).toBeVisible()
  await expect(page.locator('.loose')).not.toContainText('Разобрать полку')
})

test('Escape drops a drag', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  const api = await open(page)
  const from = await middle(block(page, 'Созвон по проекту'))
  await page.mouse.move(from.x, from.y); await page.mouse.down(); await page.mouse.move(from.x, from.y - 90, { steps: 5 })
  await expect(block(page, 'Созвон по проекту')).toHaveClass(/held/)
  await page.keyboard.press('Escape'); await page.mouse.up()
  await expect(block(page, 'Созвон по проекту')).toContainText('19:00')
  expect(edits(api, '3')).toEqual([])
})

test('a press on an empty hour takes a new thing there', async ({ page }) => {
  const api = await open(page)
  const grid = await page.locator('.plan.byhour .grid').boundingBox()
  const y = await yOf(page, 17) + 5
  if (phone()) { await page.locator('.plan.byhour .grid').evaluate((el) => el.scrollIntoView({ block: 'center' })); await page.touchscreen.tap(grid.x + 200, await yOf(page, 17) + 5) }
  else await page.mouse.click(grid.x + grid.width / 2, y)
  await page.getByLabel('Новое дело, 17:00').fill('Полить фикус')
  await page.keyboard.press('Enter')
  await expect(block(page, 'Полить фикус')).toContainText('17:00–18:00')
  const made = api.calls.filter((c) => c.path === '/api/tasks').map((c) => c.body)
  expect(made).toEqual([{ title: 'Полить фикус', date: '2026-12-23T17:00:00', duration_min: 60, reminder_min: 0 }])
})

test('a finger that scrolls moves nothing, a finger that holds moves the block', async ({ page }) => {
  test.skip(!phone(), 'touch')
  const api = await open(page)
  await block(page, 'Созвон по проекту').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  const h = await hour(page)
  const touch = await page.context().newCDPSession(page)
  const send = (type, x, y) => touch.send('Input.dispatchTouchEvent', { type, touchPoints: type === 'touchEnd' ? [] : [{ x, y }] })
  let at = await middle(block(page, 'Созвон по проекту'))
  await send('touchStart', at.x, at.y)
  for (let i = 1; i <= 5; i++) await send('touchMove', at.x, at.y - i * 12)
  await send('touchEnd')
  await page.waitForTimeout(500)
  expect(edits(api, '3')).toEqual([])
  await block(page, 'Созвон по проекту').evaluate((el) => el.scrollIntoView({ block: 'center' }))
  await page.waitForTimeout(300)
  at = await middle(block(page, 'Созвон по проекту'))
  await send('touchStart', at.x, at.y)
  await page.waitForTimeout(450)
  await expect(block(page, 'Созвон по проекту')).toHaveClass(/held/)
  for (let i = 1; i <= 4; i++) await send('touchMove', at.x, at.y - i * h / 4)
  await send('touchEnd')
  await expect.poll(() => edits(api, '3')).toEqual([{ date: '2026-12-23', deadline_time: '18:00' }])
  await expect(page.locator('.sheet .task-card')).toHaveCount(0)
})

test('a repeating thing moves this one time', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  const api = await open(page, (d) => { d.plan[2].repeat = 'Ежедневно' })
  const from = await middle(block(page, 'Созвон по проекту'))
  await drag(page, from, { x: from.x, y: from.y - 2 * await hour(page) })
  await expect.poll(() => edits(api, '3')).toEqual([{ date: '2026-12-23', deadline_time: '17:00', once: true }])
  await page.waitForTimeout(300)               // the press that ends a drag opens nothing
  await block(page, 'Созвон по проекту').locator('.grow').click()
  await expect(page.locator('.task-card')).toContainText('меняются на один раз')
})

test('the hour a thing would land on is said in large while it is held', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  await open(page)
  const from = await middle(block(page, 'Созвон по проекту'))
  await page.mouse.move(from.x, from.y); await page.mouse.down(); await page.mouse.move(from.x, from.y - 2 * await hour(page), { steps: 5 })
  await expect(page.locator('.plan.byhour .aim')).toHaveText('на 17:00')
  await page.mouse.up()
  await expect(page.locator('.plan.byhour .aim')).toHaveCount(0)
})

test('the whole day is seen at once', async ({ page }) => {
  await open(page, (d) => { d.plan[0].time = '09:00' })
  const grid = await page.locator('.plan.byhour .grid').boundingBox()
  expect(await page.locator('.plan.byhour .hour').count()).toBe(20)
  expect(grid.height).toBeLessThan(page.viewportSize().height - 150)
})

test('in Arcana the night goes on past midnight, and a work is dropped there', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:20:00+03:00'))
  const data = makeData()
  data.arcana.waiting = []
  data.arcana.night = '2026-12-23'
  data.arcana.loose = [{ ...loose('50', 'Почистить колоду'), source: 'work', section: '🗂️ Прочее' }]
  const api = await mockApi(page, data)
  await page.goto('/arcana')
  await expect(page.locator('.plan.byhour .hour').last()).toHaveText('6:00')
  await expect(block(page, 'Подготовить алтарь')).toBeVisible()
  await expect(page.locator('.loose')).toContainText('Почистить колоду')
  if (phone()) return
  const works = (path) => api.calls.filter((c) => c.path === path).map((c) => c.body)
  const from = await middle(block(page, 'Подготовить алтарь'))
  await drag(page, from, { x: from.x, y: from.y + 3 * await hour(page) })
  await expect.poll(() => works('/api/arcana/works/13/edit')).toEqual([{ date: '2026-12-24', deadline_time: '02:00' }])
  await expect(block(page, 'Подготовить алтарь')).toContainText('02:00')
  const grid = await page.locator('.plan.byhour .grid').boundingBox()
  await page.mouse.click(grid.x + grid.width / 2, await yOf(page, 1) + 4)
  await page.getByLabel('Новое дело, 01:00').fill('Заговорить воду')
  await page.keyboard.press('Enter')
  await expect.poll(() => works('/api/arcana/works')).toEqual([{ title: 'Заговорить воду', date: '2026-12-24', deadline_time: '01:00', duration_min: 60, reminder_date: '2026-12-24', reminder_time: '01:00' }])
})

test('in the evening a thing is written over midnight', async ({ page }) => {
  test.skip(phone(), 'a mouse')
  const api = await open(page)
  await page.clock.setFixedTime(new Date('2026-12-23T22:30:00+03:00'))
  await page.reload()
  await expect(page.locator('.plan.byhour .hour').last()).toHaveText('4:00')
  const h = await hour(page)
  const [x, top] = [(await page.locator('.plan.byhour .grid').boundingBox()).x + 200, await yOf(page, 23) + h]
  await drag(page, { x, y: top - h / 2 + 2 }, { x, y: top + h })
  await page.getByRole('textbox', { name: 'Новое дело, 23:30' }).fill('Дописать письмо')
  await page.keyboard.press('Enter')
  await expect.poll(() => api.calls.find((c) => c.path === '/api/tasks')?.body).toMatchObject({ date: '2026-12-23T23:30:00', duration_min: 90 })
  await expect(page.getByRole('textbox', { name: 'Новое дело, 23:30' })).toHaveCount(0)
  await page.mouse.click(x + 300, top + h * 1.5 + 2)
  await page.getByRole('textbox', { name: 'Новое дело, 01:30' }).fill('Выключить свет')
  await page.keyboard.press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.path === '/api/tasks')[1]?.body.date).toBe('2026-12-24T01:30:00')
})

test('leafed to tomorrow and back: a thing is moved and written there', async ({ page }) => {
  const api = await open(page, (d) => { d.streak.today = true })
  api.data.leafed = { '2026-12-24': [{ ...api.data.nexus.plan[1], id: '71', title: 'Забрать ключи', time: '12:00', date: '2026-12-24', dur: 60, remind: false }],
    '2026-12-22': [{ ...api.data.nexus.plan[1], id: '72', title: 'Вчерашнее', time: '12:00', date: '2026-12-22', done: true }] }
  const head = page.locator('.plan.byhour h2')
  await page.getByRole('button', { name: 'День вперёд' }).click()
  await expect(head).toHaveText('Завтра')
  await expect(block(page, 'Забрать ключи')).toBeVisible()
  await expect(block(page, 'Собрать статью')).toHaveCount(0)
  await expect(page.locator('.plan.byhour .now')).toHaveCount(0)
  if (!phone()) {
    const from = await middle(block(page, 'Забрать ключи')), h = await hour(page)
    await drag(page, from, { x: from.x, y: from.y + h * 2 })
    await expect.poll(() => edits(api, '71')).toEqual([{ date: '2026-12-24', deadline_time: '14:00' }])
    await page.mouse.click(from.x, await yOf(page, 17) + 5)
    await page.getByLabel('Новое дело, 17:00').fill('Полить фикус')
    await page.keyboard.press('Enter')
    await expect.poll(() => api.calls.find((c) => c.path === '/api/tasks')?.body).toEqual({ title: 'Полить фикус', date: '2026-12-24T17:00:00', duration_min: 60, reminder_min: 0 })
  }
  await page.getByRole('button', { name: 'Сегодня', exact: true }).click()
  await expect(head).toHaveText('План')
  await page.getByRole('button', { name: 'День назад' }).click()
  await expect(head).toHaveText('Вчера')
  await expect(block(page, 'Вчерашнее')).toBeVisible()
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await page.screenshot({ path: `test-results/leaf-${test.info().project.name}.png` })
})
