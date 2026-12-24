import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const open = async (page, rules, path = '/nexus') => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, makeData(), rules)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(path)
  await expect(page.locator('.plan')).toBeVisible()
  return { ...api, errors }
}
const posted = (api, path) => api.calls.filter((c) => c.path === path)
const row = (page, title) => page.locator('.plan .dr', { hasText: title }).first()
const phone = () => test.info().project.name === 'phone'
const openTask = (page, title) => row(page, title).locator(phone() ? '.when' : '.grow').click()
const card = (page) => page.locator('.task-card')

test('a thing is ticked off and the plan counts it', async ({ page }) => {
  const api = await open(page)
  await row(page, 'Поменять воду').locator('.ck').click()
  await expect(row(page, 'Поменять воду')).toHaveClass(/done/)
  await expect(page.locator('.plan .top small')).toHaveText('1 из 4')
  expect(posted(api, '/api/tasks/1/done')).toHaveLength(1)
  expect(api.errors).toEqual([])
})

test('a tile saves at once, the row follows', async ({ page }) => {
  const api = await open(page)
  await openTask(page, 'Созвон по проекту')
  await card(page).getByRole('group', { name: 'Время' }).getByRole('button', { name: '21:30' }).click()
  await expect(card(page).getByRole('button', { name: '21:30' })).toHaveAttribute('aria-pressed', 'true')
  await expect.poll(() => posted(api, '/api/tasks/3/edit').map((c) => c.body)).toEqual([{ date: '2026-12-23', deadline_time: '21:30' }])
  expect(api.errors).toEqual([])
})

test('one line writes a thing down', async ({ page }) => {
  const api = await open(page)
  if (phone()) await page.getByRole('button', { name: 'Добавить' }).first().click()
  const input = page.locator(phone() ? '.field input' : '.line input')
  await input.fill('полить цветы в 19:30')
  await input.press('Enter')
  await expect(row(page, 'полить цветы')).toContainText('19:30')
  expect(posted(api, '/api/tasks')[0].body).toMatchObject({ title: 'полить цветы', date: '2026-12-23T19:30:00', reminder_min: 0 })
  expect(api.errors).toEqual([])
})

test('search finds across the sections', async ({ page }) => {
  await open(page)
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator('.find input').fill('паяль')
  await expect(page.locator('.hit')).toHaveCount(1)
  await expect(page.locator('.hit')).toContainText('Инвентарь')
})

test('a server error: the change is taken back and offered again', async ({ page }) => {
  const rules = { 'POST /api/tasks/1/done': { status: 500 } }
  const api = await open(page, rules)
  await row(page, 'Поменять воду').locator('.ck').click()
  await expect(page.locator('.toast')).toContainText('Не сохранилось')
  await expect(row(page, 'Поменять воду')).not.toHaveClass(/done/)
  delete rules['POST /api/tasks/1/done']
  await page.locator('.toast').getByRole('button', { name: 'Повторить' }).click()
  await expect(row(page, 'Поменять воду')).toHaveClass(/done/)
  expect(posted(api, '/api/tasks/1/done')).toHaveLength(2)
})

test('a slow network: nothing disappears while it is asked again', async ({ page }) => {
  const rules = {}
  await open(page, rules)
  Object.assign(rules, { 'GET /api/day': { delay: 3000 }, 'POST /api/tasks/1/done': { delay: 1000 } })
  await row(page, 'Поменять воду').locator('.ck').click()
  await expect(row(page, 'Поменять воду')).toHaveClass(/done/, { timeout: 500 })
  await expect(page.locator('.plan .dr')).toHaveCount(4)
  await expect(page.locator('.skeleton')).toHaveCount(0)
})

test('«back» closes the window, then the section', async ({ page }) => {
  await open(page)
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Все дела' }).click()
  await expect(page.locator('.section-body')).toBeVisible()
  await page.goBack()
  await expect(page.locator('.section-body')).toHaveCount(0)
  if (phone()) { await page.goBack(); await expect(page.locator('.plan')).toBeVisible() }

  await openTask(page, 'Собрать статью')
  await expect(card(page)).toBeVisible()
  await page.goBack()
  await expect(card(page)).toHaveCount(0)
  await expect(page).toHaveURL(/\/nexus$/)
})

test('a sheet is pulled down to close it', async ({ page }) => {
  test.skip(!phone(), 'touch')
  await open(page)
  await openTask(page, 'Собрать статью')
  await expect(page.locator('.glass.sheet')).toBeVisible()
  await page.locator('.glass.sheet').evaluate((el) => {
    const touch = (y) => new Touch({ identifier: 1, target: el, clientX: 100, clientY: y })
    const send = (type, y) => el.dispatchEvent(new TouchEvent(type, { bubbles: true, cancelable: true, touches: type === 'touchend' ? [] : [touch(y)], changedTouches: [touch(y)] }))
    send('touchstart', 200); send('touchmove', 260); send('touchmove', 380); send('touchend', 380)
  })
  await expect(page.locator('.glass.sheet')).toHaveCount(0)
})

test('«/» goes to the line, Esc clears and leaves it', async ({ page }) => {
  test.skip(phone(), 'keyboard')
  await open(page)
  const input = page.locator('.line input')
  await page.keyboard.press('/')
  await expect(input).toBeFocused()
  await input.fill('молок')
  await page.keyboard.press('Escape')
  await expect(input).toHaveValue('')
  await page.keyboard.press('Escape')
  await expect(input).not.toBeFocused()
})

test('Arcana: a work is ticked off and edited', async ({ page }) => {
  const api = await open(page, {}, '/arcana')
  await openTask(page, 'Расклад для Марины')
  await card(page).getByRole('button', { name: 'Потом' }).click()
  await expect.poll(() => posted(api, '/api/arcana/works/11/edit').map((c) => c.body)).toEqual([{ prio: '⚪' }])
  if (phone()) await page.goBack()
  await row(page, 'Подготовить алтарь').locator('.ck').click()
  await expect(row(page, 'Подготовить алтарь')).toHaveClass(/done/)
  expect(api.errors).toEqual([])
})

test('«back» closes a card inside a section before the section', async ({ page }) => {
  await open(page)
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Люди' }).click()
  await page.getByText('Тимур').click()
  await expect(page.getByText('+ Человек')).toHaveCount(0)
  await page.goBack()
  await expect(page.getByText('+ Человек')).toBeVisible()
})

test('a section that breaks takes down only itself', async ({ page }) => {
  const api = await open(page)
  const go = async (name) => {
    if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
    await page.locator(phone() ? '.tile' : '.rail button', { hasText: name }).click()
  }
  api.data.broken = true
  await go('Заметки')
  await expect(page.getByRole('alert')).toContainText('Что-то сломалось')
  await expect(page.locator(phone() ? '.app-nav' : '.rail')).toBeVisible()
  if (!phone()) await expect(page.locator('.line input')).toBeVisible()
  api.data.broken = false
  await page.getByRole('button', { name: 'Повторить' }).click()
  await expect(page.getByText('Плейлист для вечерней работы')).toBeVisible()

  api.data.broken = true
  await page.reload()
  await go('Заметки')
  await expect(page.getByRole('alert')).toBeVisible()
  await go('Покупки')
  await expect(page.getByText('Молоко')).toBeVisible()
  await expect(page.getByRole('alert')).toHaveCount(0)
})

test('rain: one canvas over the sky, none in the cards, and it goes on while the page scrolls', async ({ page }) => {
  // without a graphics card (CI) every frame of the sky is computed by the processor: few frames, a long leash
  test.slow()
  const api = await open(page)
  await page.route(/\/api\/weather/, (route) => route.fulfill({ json: { kind: 'rain', temp: 3, description: 'Дождь', city: 'Город' } }))
  // with reduced motion the rain stands on purpose
  await page.emulateMedia({ reducedMotion: 'no-preference' })
  await page.reload()
  await expect(page.locator('.glass').first()).toBeVisible()
  await expect(page.locator('.glass canvas')).toHaveCount(0)
  // the picture of the rain canvas changes between two frames of a scroll that never stops
  const changed = await page.evaluate(() => new Promise((done) => {
    const scroller = document.querySelector('.app-scroll')
    const fx = document.querySelector('.sky-fx')
    const shots = []
    let n = 0
    const tick = () => {
      scroller.scrollTop = n % 2 ? 0 : 40
      if (n === 6 || n === 12) shots.push(fx.toDataURL())
      if (++n <= 12) requestAnimationFrame(tick)
      else done(shots[0] !== shots[1])
    }
    requestAnimationFrame(tick)
  }))
  expect(changed).toBe(true)
})

test('weather: the city is in the header and follows the server without a reload', async ({ page }) => {
  let city = 'Saint Petersburg'
  const asked = []
  await page.clock.install({ time: new Date('2026-12-23T18:00:00+03:00') })
  await mockApi(page, makeData())
  await page.route(/\/api\/weather/, (route) => {
    asked.push(new URL(route.request().url()).search)
    return route.fulfill({ json: { kind: 'rain', temp: 4, description: 'Морось', city } })
  })
  await page.goto('/nexus')
  const line = page.locator('.app-header .weather')
  await expect(line).toHaveText('Санкт-Петербург, +4°, морось')
  expect((await line.boundingBox()).height).toBeLessThan(30)   // one line, on the narrow phone too

  city = 'Tbilisi'
  await page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))
  await expect(line).toContainText('Тбилиси')
  city = 'Yerevan'
  await page.clock.fastForward('10:01')
  await expect(line).toContainText('Ереван')
  expect(asked.every((q) => q === '?tip=0')).toBe(true)
})

test('a sheet keeps its title and cross while the body scrolls', async ({ page }) => {
  await open(page)
  test.skip(!phone(), 'on the computer a task opens beside the day')
  await page.setViewportSize({ width: 360, height: 420 })
  await openTask(page, 'Созвон по проекту')
  const cross = page.locator('.sheet-head').getByRole('button', { name: 'Закрыть' })
  const before = await cross.boundingBox()
  const moved = await page.locator('.sheet-body').evaluate((el) => { el.scrollTop = el.scrollHeight; return el.scrollTop })
  expect(moved).toBeGreaterThan(0)
  expect(await cross.boundingBox()).toEqual(before)
  await cross.click()
  await expect(page.locator('.sheet')).toHaveCount(0)
})

test('Memory: a failed load is an error with «Повторить», not an empty section', async ({ page }) => {
  let down = true
  await open(page)
  await page.route(/\/api\/memory\/sections/, (route) => (down
    ? route.fulfill({ status: 500, json: { detail: 'boom' } })
    : route.fulfill({ json: { me: { total: 12, pending: 0 }, people: { total: 3, pending: 0 }, cats: { total: 2 }, misc: { total: 5 } } })))
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Память' }).click()
  await expect(page.getByText('Ошибка загрузки')).toBeVisible()
  await expect(page.getByText('Карточки «Я» ещё нет.')).toHaveCount(0)
  down = false
  await page.getByText('Повторить').click()
  await expect(page.getByText('Ошибка загрузки')).toHaveCount(0)
  await expect(page.getByText('Я · 12')).toBeVisible()
})

const emptyDay = (undated, plan = []) => ({ date: '2026-12-23', tz_offset: 3, label: 'Среда, 23 дек', plan, waiting: [], undated, streak: { current: 0, today: false } })
const undatedTask = { id: '41', source: 'task', title: 'Разобрать полку', section: 'Дела', time: '', date: '', done: false, subtasks: [] }

test('an empty day offers things without a date, one press takes one', async ({ page }) => {
  const api = await open(page)
  await page.route(/\/api\/day\?/, (route) => route.fulfill({ json: emptyDay([undatedTask]) }))
  await page.reload()
  await expect(page.getByText('На сегодня дел нет')).toBeVisible()
  await page.getByRole('button', { name: 'На сегодня: Разобрать полку' }).click()
  await expect.poll(() => posted(api, '/api/tasks/41/edit').map((c) => c.body)).toEqual([{ date: '2026-12-23' }])
  if (!phone()) await expect(page.getByRole('region', { name: 'Можно взять' })).toBeVisible()
})

test('nothing to decide and nothing to take: on the computer the plan takes the width', async ({ page }) => {
  test.skip(phone(), 'the phone has one column anyway')
  await open(page)
  await page.route(/\/api\/day\?/, (route) => route.fulfill({ json: emptyDay([], [{ ...undatedTask, time: '11:00', date: '2026-12-23' }]) }))
  await page.reload()
  await expect(page.locator('.plan')).toBeVisible()
  const [plan, mid] = [await page.locator('.plan').boundingBox(), await page.locator('.mid').boundingBox()]
  expect(plan.width).toBeGreaterThan(mid.width - 2)
})

const filled = (locator) => locator.evaluateAll((els) => els.map((el) => getComputedStyle(el).backgroundImage.includes('linear-gradient')))

test('a card that is a button has its glass', async ({ page }) => {
  await open(page)
  for (const mode of ['nexus', 'arcana']) {
    await page.goto(`/${mode}`)
    await expect(page.locator('.plan')).toBeVisible()
    if (phone()) await page.locator('.app-nav').getByText(mode === 'nexus' ? 'Мозг' : 'Практика').click()
    else await page.locator('.rail button', { hasText: mode === 'nexus' ? 'Память' : 'Клиенты' }).click()
    const buttons = page.locator('button.glass:visible')
    await expect(buttons.first()).toBeVisible()
    expect(await filled(buttons)).not.toContain(false)
  }
})

test('cards dissolve from the shore the sky draws, at any window height', async ({ page }) => {
  await open(page)
  for (const height of phone() ? [740, 640] : [900, 700, 1080]) {
    const width = phone() ? 360 : height === 1080 ? 1920 : 1440
    await page.setViewportSize({ width, height })
    const share = width / height < .75 ? .21 : .15
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--shore'))).toBe(`${Math.round(height - share * height)}px`)
    expect(await page.locator('.app-scroll').evaluate((el) => getComputedStyle(el).maskImage)).toContain(`${Math.round(height - share * height)}px`)
  }
})

const tab = (page) => page.evaluate(() => ({ title: document.title, icons: [...document.querySelectorAll('link[rel*=icon]')].map((l) => l.getAttribute('href')).sort() }))
const iconsOf = (name) => [`/icons/${name}-32.png`, `/icons/${name}-apple-180.png`, `/icons/${name}.svg`].sort()

test('the tab wears the mode on screen, its own from the first moment', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  await mockApi(page, makeData())
  for (const [name, title] of [['arcana', 'Arcana'], ['nexus', 'Nexus']]) {
    // what the tab wears before the app has started: the scripts of the app never arrive
    await page.route(/\/assets\/.*\.js$/, (route) => route.abort())
    await page.goto(`/${name}`)
    expect(await tab(page)).toEqual({ title, icons: iconsOf(name) })
    await page.unroute(/\/assets\/.*\.js$/)
  }
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  await page.locator('.sky-orb').click()
  await expect.poll(() => tab(page)).toEqual({ title: 'Arcana', icons: iconsOf('arcana') })
  for (const href of [...iconsOf('nexus'), ...iconsOf('arcana'), ...iconsOf('zarya')]) {
    const got = await page.request.get(href)
    expect([href, got.status(), got.headers()['content-type']]).toEqual([href, 200, href.endsWith('.svg') ? 'image/svg+xml' : 'image/png'])
  }
})

