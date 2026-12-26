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
const CARD = {
  available: true, url: 'https://atelier.example/', total: 16, archived: 2,
  look: { title: 'Город в плюс четыре', why: '+4°, пасмурно', lines: [{ ...T.coat }, { ...T.knit }, { ...T.pants, instead: 'Джинсы синие' }, T.boots, T.ring, T.bag] },
  occasions: ['в магазин, на час', 'город', 'работа', 'лес', 'бар'],
  attention: [{ ...ITEMS[15], why: 'осталось на три раза', act: 'В покупки' }, { ...ITEMS[13], why: 'в починке 12 дней', act: 'Забрала' }],
  items: ITEMS,
}
const step = (id, title, done = false) => ({ id: String(id), title, done, situational: false })
const CARE = { day: '2026-12-26', part: 'evening', modules: [{ module: 'atelier', title: 'Уход', link_title: 'Ателье', available: true, generated_at: '2026-12-26T16:00:00Z', url: 'https://atelier.example/',
  items: [{ id: 'routine-1', kind: 'steps', title: 'Утро', part: 'morning', time: null, steps: [step(1, 'Умыться', true), step(2, 'Крем', true)], actions: ['done', 'undo'] },
    { id: 'routine-2', kind: 'steps', title: 'Вечер', part: 'evening', time: null, steps: [step(1, 'Снять макияж'), step(2, 'Умыться'), step(3, 'Маска для волос')], actions: ['done', 'undo'] }] }] }

test('the Atelier is a wardrobe, not a door', async ({ page }, info) => {
  await page.clock.setFixedTime(new Date('2026-12-26T19:40:00+03:00'))
  await mockApi(page)
  await page.route('**/api/shell/atelier', (r) => r.fulfill({ json: CARD }))
  await page.route('**/api/today/modules', (r) => r.fulfill({ json: CARE }))
  await page.goto('/nexus')
  const wide = page.viewportSize().width >= 1100
  if (wide) await page.locator('.rail').getByRole('button', { name: 'Ателье' }).click()
  else {
    await page.locator('.app-nav button').nth(1).click()
    await page.getByRole('button', { name: /Ателье/ }).click()
  }
  await expect(page.getByRole('region', { name: 'Что надеть' })).toContainText('Карго хаки')
  await page.waitForTimeout(600)
  if (process.env.SHOTS) {
    await page.setViewportSize({ width: wide ? 1440 : 390, height: wide ? 1500 : 2700 })
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${process.env.SHOTS}/at-${wide ? 'mac' : 'phone'}.png` })
  }
})
