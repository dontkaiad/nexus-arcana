// The Atelier inside Nexus. Invented things only.
import { expect, test } from '@playwright/test'
import { mockApi } from './mock.mjs'

const thing = (id, name, type, hex, more = {}) => ({ id, name, type, hex, ...more })
const T = {
  coat: thing(1, 'Пальто графитовое', 'clothing', '#4c4f58'), knit: thing(2, 'Свитер тёмно-вишнёвый', 'clothing', '#7a2b40'),
  pants: thing(3, 'Карго хаки', 'clothing', '#6c6f4e'), boots: thing(4, 'Ботинки чёрные', 'shoes', '#2c2a2e'),
  ring: thing(5, 'Кольцо-печатка', 'jewelry', '#c9a04e'), bag: thing(6, 'Рюкзак бирюзовый', 'accessory', '#2f7577'),
}
const ITEMS = [...Object.values(T), thing(7, 'Чёрная футболка', 'clothing', '#2d2b30', { mark: 'в стирке' }), thing(8, 'Юбка в складку', 'clothing', '#5b3b4a'),
  thing(9, 'Платье молочное', 'clothing', '#eadfce'), thing(10, 'Кеды белые', 'shoes', '#e9e4dd'), thing(11, 'Джинсы синие', 'clothing', '#4a6286'),
  thing(12, 'Худи серое', 'clothing', '#9a979b'), thing(13, 'Шарф горчичный', 'accessory', '#c8963c'), thing(14, 'Куртка джинсовая', 'clothing', '#5f7fa5', { mark: 'в починке' }),
  thing(15, 'Лонгслив оливковый', 'clothing', '#7f8258'), thing(16, 'Тестовый шампунь', 'care', '#8fb7a8', { mark: 'заканчивается' })]
const line = (key, t, more = {}) => ({ key: String(key), slot: '', text: '', thing: t, missing: false, options: 1, added: false, instead: null, why: '', or: [], ...more })
const LOOK = { day: '2026-12-26', scenario: '', occasions: ['в магазин, на час', 'город', 'работа', 'лес', 'бар'], has_looks: true, look: { id: 7, title: 'Город в плюс четыре' },
  note: '', worn: false, adjusted: false, weather: { temp: 4, kind: 'cloudy', description: 'Пасмурно', city: 'Город Н' }, weather_changed: false, rules: [], shown: [1, 2, 3, 4, 5, 6],
  lines: [line(0, T.coat, { options: 3 }), line(1, T.knit, { options: 2 }), line(2, T.pants, { instead: 'Джинсы синие', options: 2 }), line(3, T.boots), line(4, T.ring), line(5, T.bag)] }
const CARD = { available: true, url: 'https://atelier.example/', total: 16, look: LOOK, items: ITEMS,
  attention: [{ ...ITEMS[15], why: 'заканчивается', act: 'bought' }, { ...ITEMS[13], why: 'в починке', act: 'back' }] }
const step = (id, title, done = false) => ({ id: String(id), title, done, situational: false })
const CARE = { day: '2026-12-26', part: 'evening', modules: [{ module: 'atelier', title: 'Уход', link_title: 'Ателье', available: true, generated_at: '2026-12-26T16:00:00Z', url: 'https://atelier.example/',
  items: [{ id: 'routine-1', kind: 'steps', title: 'Утро', part: 'morning', time: null, steps: [step(1, 'Умыться', true), step(2, 'Крем', true)], actions: ['done', 'undo'] },
    { id: 'routine-2', kind: 'steps', title: 'Вечер', part: 'evening', time: null, steps: [step(1, 'Снять макияж'), step(2, 'Умыться'), step(3, 'Маска для волос')], actions: ['done', 'undo'] }] }] }

async function open(page, card = CARD) {
  await page.clock.setFixedTime(new Date('2026-12-26T19:40:00+03:00'))
  await mockApi(page)
  const state = { card, sent: [], answer: null }
  await page.route('**/api/shell/atelier', (r) => r.fulfill({ json: state.card }))
  await page.route('**/api/shell/atelier/act', (r) => {
    state.sent.push(r.request().postDataJSON())
    if (state.answer?.status) return r.fulfill(state.answer)
    state.card = state.answer || state.card
    return r.fulfill({ json: state.card })
  })
  await page.route('**/api/today/modules', (r) => r.fulfill({ json: CARE }))
  await page.goto('/nexus')
  if (page.viewportSize().width >= 1100) await page.locator('.rail').getByRole('button', { name: 'Ателье' }).click()
  else {
    await page.locator('.app-nav button').nth(1).click()
    await page.getByRole('button', { name: /Ателье/ }).click()
  }
  return state
}

test('the Atelier is a wardrobe, not a door', async ({ page }) => {
  await open(page)
  const wide = page.viewportSize().width >= 1100
  await expect(page.getByRole('region', { name: 'Что надеть' })).toContainText('Карго хаки')
  await expect(page.getByRole('region', { name: 'Что надеть' })).toContainText('+4°, пасмурно')
  const all = page.getByRole('region', { name: 'Гардероб' })
  await expect(all.locator('.at-cell')).toHaveCount(12)
  await all.getByRole('button', { name: 'Показать все 16' }).click()
  await expect(all.locator('.at-cell')).toHaveCount(16)
  await all.getByRole('button', { name: 'Обувь' }).click()
  await expect(all.locator('.at-cell')).toHaveCount(2)
  await all.getByRole('button', { name: 'Всё' }).click()
  await all.getByLabel('Найти вещь').fill('чёрная')
  await expect(all.locator('.at-cell')).toHaveCount(1)
  await all.getByLabel('Найти вещь').fill('')
  await page.evaluate(() => { document.activeElement.blur(); scrollTo(0, 0) })
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  if (process.env.SHOTS) {
    await page.setViewportSize({ width: wide ? 1440 : 390, height: wide ? 1500 : 2700 })
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${process.env.SHOTS}/at-${wide ? 'mac' : 'phone'}.png` })
  }
})

test('a tap goes to the Atelier and its answer is what stands on the screen', async ({ page }) => {
  const state = await open(page)
  const look = page.getByRole('region', { name: 'Что надеть' })
  state.answer = { ...CARD, look: { ...LOOK, lines: [line(0, ITEMS[13]), ...LOOK.lines.slice(1)], shown: [14, 2, 3, 4, 5, 6] } }
  await look.getByRole('button', { name: 'Поменять: Пальто графитовое' }).click()
  await expect(look).toContainText('Куртка джинсовая')
  state.answer = { ...state.answer, look: { ...state.answer.look, worn: true } }
  await look.getByRole('button', { name: 'Надела' }).click()
  await expect(look.getByRole('button', { name: 'Записала' })).toBeDisabled()
  state.answer = { ...state.answer, attention: [] }
  await page.getByRole('button', { name: 'Купила: Тестовый шампунь' }).click()
  await expect(page.getByRole('region', { name: 'Просит внимания' })).toHaveCount(0)
  expect(state.sent).toEqual([{ action: 'swap', key: '0' }, { action: 'wear', look_id: 7, shown: [14, 2, 3, 4, 5, 6] }, { action: 'bought', item_id: 16 }])
})

test('a silent Atelier says so and is not an empty wardrobe', async ({ page }) => {
  const state = await open(page, { available: false, message: 'x' })
  await expect(page.getByRole('status').filter({ hasText: 'не отвечает' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'Гардероб' })).toHaveCount(0)
  state.card = CARD
  await page.getByRole('button', { name: 'Попробовать ещё раз' }).click()
  await expect(page.getByRole('region', { name: 'Гардероб' })).toContainText('16 вещей')
})
