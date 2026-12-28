// The Atelier inside Nexus. Invented things only.
import { expect, test } from '@playwright/test'
import { isDark, kindOf, S } from '../src/atelier/garments.js'
import { makeData, mockApi } from './mock.mjs'

const thing = (id, name, type, hex, more = {}) => ({ id, name, type, hex, ...more })
const T = {
  coat: thing(1, 'Пальто графитовое', 'clothing', '#4c4f58'), knit: thing(2, 'Свитер тёмно-вишнёвый', 'clothing', '#7a2b40'),
  pants: thing(3, 'Карго хаки', 'clothing', '#6c6f4e'), boots: thing(4, 'Ботинки чёрные', 'shoes', '#2c2a2e'),
  ring: thing(5, 'Кольцо-печатка', 'jewelry', '#c9a04e'), bag: thing(6, 'Рюкзак бирюзовый', 'accessory', '#2f7577'),
  belt: thing(7, 'Ремень чёрный', 'accessory', '#2d2b30'), gloves: thing(8, 'Перчатки чёрные', 'accessory', '#2d2b30'), jacket: thing(9, 'Куртка чёрная', 'clothing', '#2d2b30'),
}
const SHAMPOO = thing(16, 'Тестовый шампунь', 'care', '#8fb7a8')
const line = (key, t, more = {}) => ({ key: String(key), slot: '', text: '', thing: t, missing: false, options: 1, added: false, instead: null, why: '', or: [], ...more })
const LOOK = { day: '2026-12-26', scenario: '', occasions: ['в магазин, на час', 'город', 'работа', 'лес', 'бар'], has_looks: true, look: { id: 7, title: 'Город в плюс четыре' },
  note: '', worn: false, adjusted: false, weather: { temp: 4, kind: 'cloudy', description: 'Пасмурно', city: 'Город Н' }, weather_changed: false, rules: [], shown: [1, 2, 3, 4, 5, 6, 7, 8],
  lines: [line(0, T.coat, { options: 3 }), line(1, T.knit, { options: 2 }), line(2, T.pants, { instead: 'Джинсы синие', options: 2 }), line(3, T.boots), line(4, T.ring), line(5, T.bag), line(6, T.belt), line(7, T.gloves), line(8, null, { text: 'цепочка' })] }
const CARD = { available: true, generated_at: '2026-12-26T11:20:00+00:00', url: 'https://atelier.example/', look: LOOK,
  attention: [{ ...SHAMPOO, why: 'заканчивается', act: 'bought' }, { ...thing(14, 'Кеды белые', 'shoes', '#e9e4dd'), why: 'в починке', act: 'back' }] }
const step = (id, title, done = false) => ({ id: String(id), title, done, situational: false })
const CARE = { day: '2026-12-26', part: 'evening', modules: [{ module: 'atelier', title: 'Уход', link_title: 'Ателье', available: true, generated_at: '2026-12-26T16:00:00Z', url: 'https://atelier.example/',
  items: [{ id: 'routine-1', kind: 'steps', title: 'Утро', part: 'morning', time: null, steps: [step(1, 'Умыться', true), step(2, 'Крем', true)], actions: ['done', 'undo'] },
    { id: 'routine-2', kind: 'steps', title: 'Вечер', part: 'evening', time: null, steps: [step(1, 'Снять макияж'), step(2, 'Умыться'), step(3, 'Маска для волос')], actions: ['done', 'undo'] }] }] }

const SILENT_CARE = { ...CARE, modules: CARE.modules.map((m) => ({ ...m, available: false })) }

async function open(page, card = CARD, care = CARE) {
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
  await page.route('**/api/today/modules', (r) => r.fulfill({ json: care }))
  await page.goto('/nexus')
  if (page.viewportSize().width >= 1100) await page.locator('.rail').getByRole('button', { name: 'Ателье' }).click()
  else {
    await page.locator('.app-nav button').nth(1).click()
    await page.getByRole('button', { name: /Ателье/ }).click()
  }
  return state
}

async function shot(page, name) {
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
  if (!process.env.SHOTS) return
  const wide = page.viewportSize().width >= 1100
  await page.setViewportSize({ width: wide ? 1440 : 390, height: wide ? 1250 : 2000 })
  await page.waitForTimeout(500)
  await page.screenshot({ path: `${process.env.SHOTS}/${name}-${wide ? 'mac' : 'phone'}.png` })
}

test('the section holds what is needed today and a way to the rest', async ({ page }) => {
  const state = await open(page)
  const look = page.getByRole('region', { name: 'Что надеть' })
  await expect(look).toContainText('Карго хаки')
  await expect(look).toContainText('+4°, пасмурно')
  await expect(page.getByRole('region', { name: 'Уход' })).toBeVisible()
  await expect(page.getByRole('region', { name: 'В починке' })).toContainText('Кеды белые')
  await expect(page.getByText('Тестовый шампунь')).toHaveCount(0)                  // what runs out is in the purchases
  await expect(page.getByRole('link', { name: 'Открыть ателье' })).toHaveAttribute('href', 'https://atelier.example/')
  await expect(page.getByRole('region', { name: 'Гардероб' })).toHaveCount(0)
  await shot(page, 'at')
  state.answer = { ...CARD, look: { ...LOOK, scenario: 'лес', look: { id: 8, title: 'Лес, костёр' } } }
  await look.getByRole('button', { name: 'лес' }).click()
  await expect(look).toContainText('Лес, костёр')
  await expect(look.getByRole('button', { name: 'лес' })).toHaveAttribute('aria-pressed', 'true')
  expect(state.sent).toEqual([{ action: 'occasion', scenario: 'лес' }])
})

test('a tap goes to the Atelier and its answer is what stands on the screen', async ({ page }) => {
  const state = await open(page)
  const look = page.getByRole('region', { name: 'Что надеть' })
  state.answer = { ...CARD, look: { ...LOOK, lines: [line(0, T.jacket), ...LOOK.lines.slice(1)], shown: [9, 2, 3, 4, 5, 6, 7, 8] } }
  await look.getByRole('button', { name: 'Поменять: Пальто графитовое' }).click()
  await expect(look).toContainText('Куртка чёрная')
  state.answer = { ...state.answer, look: { ...state.answer.look, worn: true } }
  await look.getByRole('button', { name: 'Надела' }).click()
  await expect(look.getByRole('button', { name: 'Записала' })).toBeDisabled()
  state.answer = { ...state.answer, attention: CARD.attention.slice(0, 1) }
  await page.getByRole('button', { name: 'Забрала: Кеды белые' }).click()
  await expect(page.getByRole('region', { name: 'В починке' })).toHaveCount(0)
  expect(state.sent).toEqual([{ action: 'swap', key: '0' }, { action: 'wear', look_id: 7, shown: [9, 2, 3, 4, 5, 6, 7, 8] }, { action: 'back', item_id: 14 }])
})

test('the way to the Atelier stands by the title and moves nothing; all of the section begins on the first screen', async ({ page }) => {
  await open(page)
  const box = (l) => l.boundingBox()
  const link = await box(page.getByRole('link', { name: 'Открыть ателье' }))
  const wide = page.viewportSize().width >= 1100
  const title = await box(wide ? page.locator('.section-card > .top h2') : page.locator('.app-header h1'))
  expect(Math.abs(link.y + link.height / 2 - title.y - title.height / 2)).toBeLessThan(12)
  expect(link.x + link.width).toBeLessThanOrEqual(page.viewportSize().width)
  if (!wide) return
  const [top, away, look, care] = await Promise.all([page.locator('.section-card > .top'), ...['В починке', 'Что надеть', 'Уход'].map((name) => page.getByRole('region', { name }))].map(box))
  expect(away.y - top.y - top.height).toBeLessThan(20)
  expect(away.height).toBeLessThan(64)
  expect(look.y).toBeCloseTo(care.y, 0)
  expect(look.y).toBeLessThan(460)
})

test('a silent Atelier: the last look with its time, and nothing to press in it', async ({ page }) => {
  const state = await open(page, { ...CARD, available: false }, SILENT_CARE)
  const look = page.getByRole('region', { name: 'Что надеть' })
  await expect(page.getByRole('status').filter({ hasText: 'не отвечает' })).toContainText('Образ и «В починке» на 14:20')
  await expect(look).toContainText('Карго хаки')
  await expect(look.getByRole('button')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'В починке' }).getByRole('button')).toHaveCount(0)
  await expect(page.getByRole('region', { name: 'Уход' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'Открыть ателье' })).toBeVisible()
  await shot(page, 'at-silent')
  state.card = CARD
  await page.getByRole('button', { name: 'Попробовать ещё раз' }).click()
  await expect(look.getByRole('button', { name: 'Надела' })).toBeEnabled()
})

test('a silent Atelier: yesterday is not shown as today, and nothing read is not an empty wardrobe', async ({ page }) => {
  const state = await open(page, { ...CARD, available: false, look: null, generated_at: '2026-12-25T11:20:00+00:00' })
  const said = page.getByRole('status').filter({ hasText: 'не отвечает' })
  await expect(said).toContainText('Образа на сегодня пока нет, «В починке» на 25 декабря, 14:20')
  await expect(page.getByRole('region', { name: 'Что надеть' })).toHaveCount(0)
  state.card = { available: false, generated_at: null, url: CARD.url, look: null, attention: [] }
  await page.getByRole('button', { name: 'Попробовать ещё раз' }).click()
  await expect(said).toContainText('Вещи на месте')
  await expect(page.getByRole('link', { name: 'Открыть ателье' })).toBeVisible()
})

test('a thing is drawn by what its name says it is', () => {
  const kinds = { biker: 'Косуха чёрная', coat: 'Дублёнка', jacket: 'Чёрная джинсовка', shirt: 'Джинсовая рубашка', body: 'Боди-майка', stockings: 'Чулки',
    tights: 'Колготки в сетку', bra: 'Чёрный лифчик с широким поясом', briefs: 'Трусы', socks: 'Шерстяные носки', leggings: 'Леггинсы', pants: 'Чёрные джинсы', shorts: 'Шорты карго',
    skirt: 'Юбка-шорты', tee: 'Футболка-водолазка', tank: 'Майка с горлом', hoodie: 'Худи', knit: 'Свитшот', hanger: 'Что-то новое' }
  for (const [kind, name] of Object.entries(kinds)) expect(kindOf({ name, type: 'clothing' }), name).toBe(kind)
  const others = [['belt', 'Ремень', 'accessory'], ['gloves', 'Перчатки', 'accessory'], ['glasses', 'Очки', 'accessory'], ['watch', 'Часы', 'accessory'], ['backpack', 'Рюкзак', 'accessory'],
    ['hanger', 'Зонт', 'accessory'], ['boots', 'Модель 12, 2 ремня', 'shoes'], ['shoes', 'Белые кроссовки', 'shoes'], ['pendant', 'Кулон', 'jewelry'], ['chain', 'Чокер', 'jewelry'],
    ['tube', 'Зубная паста', 'hygiene'], ['bottle', 'Бальзам «Бархатное платье»', 'care'], ['chain', 'одна цепь', undefined]]
  for (const [kind, name, type] of others) expect(kindOf({ name, type }), name).toBe(kind)
  for (const [kind, [outline]] of Object.entries(S)) expect(outline, kind).toMatch(/^M.*Z$/)
  expect([isDark('#2d2b30'), isDark('#eadfce')]).toEqual([true, false])
})

const SEVEN = { ...CARE, modules: CARE.modules.map((m) => ({ ...m, items: m.items.map((i) => (i.part !== 'evening' ? i : { ...i, steps: ['Душ три минуты', 'Крем тонким слоем на руки и ноги, когда купишь', 'Лицо: умыться прохладной водой', 'Сыворотка', 'Крем для лица', 'Зубы', 'Бальзам для губ'].map((t, n) => step(n + 1, t)) })) })) }
for (const [name, width, height, twins, card, section] of [['laptop', 1440, 750, true, { ...CARD, attention: [] }, 'at'], ['laptop-repair', 1440, 750, true, CARD, 'at'], ['narrow', 1260, 750, true, CARD, 'at'],
  ['big', 1920, 1080, true, CARD, 'at'], ['phone', 390, 800, false, CARD, 'at'], ['buy', 1440, 750, true, CARD, 'buy']]) {
  test.describe(name, () => {
    test.use({ launchOptions: { args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] } })
    test('peek', async ({ page }) => {
      test.setTimeout(120_000)
      test.skip((test.info().project.name === 'phone') !== (name === 'phone'))
      await page.setViewportSize({ width, height })
      await page.clock.setFixedTime(new Date('2026-12-26T19:40:00+03:00'))
      const data = makeData()
      data.toBuy = { available: true, generated_at: null, items: [['8', 'Тестовая маска', 'уход · закончилось'], ['16', 'Тестовый шампунь', 'уход · заканчивается']].map(([id, n, about]) => ({ id: `atelier-${id}`, name: n, shelf: 'Уход', about, wish: false, link: 'https://atelier.example/#/items/care' })) }
      await mockApi(page, data, {}, { twins })
      await page.route('**/api/shell/atelier', (r) => r.fulfill({ json: card }))
      await page.route('**/api/today/modules', (r) => r.fulfill({ json: SEVEN }))
      await page.goto('/nexus')
      const what = section === 'at' ? /Ателье/ : /Покупки/
      if (twins) { await expect(page.locator('html')).toHaveClass(/with-twins/, { timeout: 60_000 }); await page.locator('.rail').getByRole('button', { name: what }).click() }
      else { await page.locator('.app-nav button').nth(1).click(); await page.getByRole('button', { name: what }).click() }
      await page.waitForTimeout(4000)
      const b = (await page.screenshot({ type: 'jpeg', quality: 60 })).toString('base64')
      const lines = b.match(/.{1,3000}/g)
      lines.forEach((l, i) => console.log(`PEEK ${name} ${i} ${l}`))
    })
  })
}
