// The care of the Atelier in the plan of the day and of the week: invented routines only.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const phone = () => test.info().project.name === 'phone'
const step = (id, title, done = false, situational = false) => ({ id, title, done, situational })
const item = (id, title, part, steps, extra = {}) => ({ id: `routine-${id}`, kind: 'steps', title, part, card: null, time: null, minutes: null, about: null, steps, actions: ['done', 'undo'], link: '/a', ...extra })
const morning = () => item(1, 'Утро', 'morning', [step('1', 'Умыться', true), step('2', 'Крем')], { minutes: 10 })
const short = () => item(3, 'Мини-душ', 'evening', [step('1', 'Душ'), step('2', 'Зубы')], { minutes: 10 })
const wash = () => [
  item(4, 'Полное мытьё', 'evening', [step('1', 'Душ с головой'), step('2', 'Бальзам на длину'), step('3', 'Крем, если сухо', false, true)], { minutes: 50 }),
  item(10, 'Маникюр', 'evening', [step('1', 'Подпилить')]),
  item(14, 'Постельное', 'evening', [step('1', 'Свежий комплект'), step('2', 'Снятое в стирку')], { card: 'Сменить постельное', time: '00:50', minutes: 10 }),
  item(15, 'Щётка', 'evening', [step('1', 'Пройтись щёткой')], { card: 'Вычесать котов', time: '23:30', minutes: 15, about: 'cats' }),
]
const daytime = () => item(2, 'Днём', 'day', [step('1', 'Пить воду')])
const DAY = '2026-12-23', NEXT = '2026-12-24'
const open = async (page, { at = '2026-12-23T18:00:00+03:00', today = DAY } = {}) => {
  await page.clock.setFixedTime(new Date(at))
  const data = makeData()
  data.nexus.waiting = []
  data.nexus.date = today
  data.nexus.streak.today = true
  data.modules = { day: DAY, part: 'evening', modules: [{ module: 'atelier', title: 'Уход', link_title: 'Ателье', url: '/a', available: true,
    generated_at: '2026-12-23T14:00:00+00:00', moves: {}, items: [morning(), daytime(), ...wash()] }] }
  data.weekModules = (start) => ({ day: DAY, start: start || today, modules: [{ ...data.modules.modules[0], items: undefined,
    days: start ? [] : [{ day: DAY, items: data.modules.modules[0].items }, { day: NEXT, items: [morning(), daytime(), short()] }] }] })
  const api = await mockApi(page, data)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/nexus')
  await expect(page.locator('.plan.byhour .grid')).toBeVisible()
  return { ...api, errors }
}
const block = (page, title) => page.locator('.plan.byhour .block', { hasText: title })
const week = async (page) => {
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Все дела' }).click()
  await expect(page.locator('[data-day]').first()).toBeVisible()
}
// on the computer a thing with an hour stands in the grid, under the head of its day
const on = (page, date, title) => page.locator(phone() ? `[data-day="${date}"] .wk-item` : `[data-on="${date}"]`, { hasText: title })
const shot = async (page, name) => process.env.SHOTS && page.screenshot({ path: `${process.env.SHOTS}/${name}-${test.info().project.name}.png` })
const sent = (api, end) => api.calls.filter((c) => c.path.endsWith(end)).map((c) => c.body)

test('the cards stand at their hours with a mark, the evening goes on past midnight, the daytime has none', async ({ page }) => {
  const api = await open(page)
  await expect(block(page, 'Уход: утро')).toContainText('11:00')
  await expect(block(page, 'Уход: вечер')).toContainText('00:00–00:50')
  await expect(block(page, 'Вычесать котов').locator('.from')).toHaveText('ателье')
  await expect(block(page, 'Сменить постельное')).toBeVisible()
  await expect(page.locator('.plan')).not.toContainText('Днём')
  const y = async (t) => (await block(page, t).boundingBox()).y
  expect(await y('Вычесать котов')).toBeLessThan(await y('Уход: вечер'))
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await block(page, 'Уход: вечер').scrollIntoViewIfNeeded()
  await shot(page, 'day')
  await block(page, 'Уход: вечер').locator('.grow').click()
  await expect(page.locator('.module-card')).toContainText('Душ с головой')
  await expect(page.locator('.module-card')).not.toContainText('Свежий комплект')          // it has its own card
  await shot(page, 'card')
  expect(api.errors).toEqual([])
})

test('a step is ticked in the card, the tick of the card writes the rest', async ({ page }) => {
  const api = await open(page)
  await block(page, 'Уход: вечер').locator('.grow').click()
  await page.locator('.module-card').getByRole('button', { name: 'Душ с головой' }).last().click()
  await expect.poll(() => sent(api, '/act').length).toBe(1)
  expect(sent(api, '/act')[0]).toMatchObject({ item_id: 'routine-4', step_id: '1', action: 'done', day: DAY })
  if (phone()) {                               // the sheet covers the day; the steps kept from before the tick are drawn first
    await Promise.all([page.waitForResponse('**/api/today/modules'), page.reload()])
    await page.waitForTimeout(300)
    await expect(page.locator('.plan.byhour .grid')).toBeVisible()
  }
  await block(page, 'Уход: вечер').locator('.ck').click({ force: true })
  await expect.poll(() => sent(api, '/act').length).toBe(3)
  expect(sent(api, '/act').slice(1).map((b) => `${b.item_id}|${b.step_id}`).sort()).toEqual(['routine-10|1', 'routine-4|2'])     // «если сухо» is not owed
  await expect(block(page, 'Уход: вечер')).toHaveClass(/done/)
  expect(api.errors).toEqual([])
})

test('a drag moves the card for today only', async ({ page }) => {
  test.skip(phone(), 'by a mouse')
  const api = await open(page)
  const box = await block(page, 'Уход: вечер').boundingBox()
  const h = await page.evaluate(() => { const a = document.querySelectorAll('.plan.byhour .hour'); return a[1].getBoundingClientRect().top - a[0].getBoundingClientRect().top })
  await page.mouse.move(box.x + 120, box.y + 8)
  await page.mouse.down()
  await page.mouse.move(box.x + 120, box.y + 8 - 2 * h, { steps: 8 })
  await page.mouse.up()
  await expect(block(page, 'Уход: вечер')).toContainText('22:00')
  expect(sent(api, '/move')).toEqual([{ card: 'evening', time: '22:00', day: DAY }])
  await week(page)
  await expect(on(page, DAY, 'Уход: вечер')).toHaveAttribute('title', /^22:00/)
  await expect(on(page, NEXT, 'Уход: вечер')).toHaveAttribute('title', /^00:00/)
  expect(api.errors).toEqual([])
})

test('the week has the cards on their days, and a card stays on its day', async ({ page }) => {
  const api = await open(page)
  await week(page)
  await expect(on(page, DAY, 'Сменить постельное')).toBeVisible()
  await expect(on(page, NEXT, 'Уход: вечер')).toBeVisible()
  await expect(on(page, NEXT, 'постельное')).toHaveCount(0)
  await expect(on(page, NEXT, 'Уход: утро')).toHaveClass(/stays/)
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  await shot(page, 'week')
  await on(page, DAY, 'Вычесать котов').locator('.ck').click()
  await expect.poll(() => sent(api, '/act').map((b) => b.item_id)).toEqual(['routine-15'])
  await on(page, NEXT, 'Уход: вечер').locator('.grow').click()
  await expect(page.locator('.module-card')).toContainText('Отметить можно в сам день')
  expect(api.errors).toEqual([])
})

test('after midnight the evening of yesterday is still there and its tick is for yesterday', async ({ page }) => {
  const api = await open(page, { at: '2026-12-24T00:30:00+03:00', today: NEXT })
  // the day turns at four: the plan is still the one of yesterday, the line of now is under its midnight
  await expect(block(page, 'Уход: вечер')).toContainText('00:00–00:50')
  await expect(page.locator('.plan.byhour .now')).toBeVisible()
  await shot(page, 'night')
  await block(page, 'Сменить постельное').locator('.ck').click()
  await expect.poll(() => sent(api, '/act').map((b) => b.day)).toEqual([DAY, DAY])
  await week(page)
  await expect(page.getByRole('group', { name: 'Раньше' })).toContainText('Уход: вечер')
  expect(api.errors).toEqual([])
})
