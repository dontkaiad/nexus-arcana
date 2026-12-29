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
const openTask = (page, title) => row(page, title).locator('.grow').click()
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

test('cards go under the sea at the shore the sky draws, at any window height', async ({ page }) => {
  await open(page)
  for (const height of phone() ? [740, 640] : [900, 700, 1080]) {
    const width = phone() ? 360 : height === 1080 ? 1920 : 1440
    await page.setViewportSize({ width, height })
    const share = width / height < .75 ? .21 : .15
    await expect.poll(() => page.evaluate(() => document.documentElement.style.getPropertyValue('--shore'))).toBe(`${Math.round(height - share * height)}px`)
    // the sea lies over the page and lets a press through; the page itself is not masked, or the frosted glass would lose the sky
    const sea = await page.locator('.sky-sea').evaluate((el) => ({ top: Math.round(el.getBoundingClientRect().top), over: +getComputedStyle(el).zIndex, press: getComputedStyle(el).pointerEvents }))
    expect(Math.abs(sea.top - (height - share * height))).toBeLessThanOrEqual(1)
    expect(sea.press).toBe('none')
    const scroller = await page.locator('.app-scroll').evaluate((el) => ({ mask: getComputedStyle(el).maskImage, z: +getComputedStyle(el).zIndex }))
    expect(scroller.mask).toBe('none')
    expect(sea.over).toBeGreaterThan(scroller.z)
  }
})

test('a plain button and a filter in a section have a fill of their own', async ({ page }) => {
  await open(page)
  if (phone()) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone() ? '.tile' : '.rail button', { hasText: 'Люди' }).click()
  for (const one of [page.getByText('+ Человек'), page.locator('.pill:not(.active)').first()]) {
    await expect(one).toBeVisible()
    const alpha = await one.evaluate((el) => +(getComputedStyle(el).backgroundColor.match(/[\d.]+/g)[3] ?? 1))
    expect(alpha).toBeGreaterThan(.4)
  }
})

test('glass is frosted on the computer and has no blur on the phone', async ({ page }) => {
  await open(page)
  const blur = await page.locator('.glass.card').first().evaluate((el) => getComputedStyle(el).backdropFilter)
  if (phone()) expect(blur).toBe('none')
  else expect(blur).toContain('blur')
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

const openEmpty = async (page, mode = 'nexus') => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const data = makeData()
  data[mode] = { ...data[mode], date: '2026-12-23', plan: [], waiting: [], undated: [undatedTask, { ...undatedTask, id: '42', title: 'Подписать коробки' }] }
  const api = await mockApi(page, data)
  await page.goto(`/${mode}`)
  await expect(page.locator('.plan').first()).toBeVisible()
  return api
}
const waitingRow = (page, title) => page.locator('.loose .take', { hasText: title }).getByRole('button')
// without an hour a thing goes on today from its card
const put = async (page, title) => {
  await waitingRow(page, title).click()
  await card(page).getByRole('button', { name: 'Сегодня', exact: true }).click()
  await page.locator('.panel, .glass.sheet').getByRole('button', { name: 'Закрыть' }).click()
  await expect(card(page)).toHaveCount(0)
}
const planRow = (page, title) => page.locator('.plan .dr', { hasText: title })
const undoButton = (page) => page.locator('.toast').getByRole('button', { name: 'Отменить' })

test('put on today and take it back', async ({ page }) => {
  const api = await openEmpty(page)
  await put(page, 'Разобрать полку')
  await expect.poll(() => posted(api, '/api/tasks/41/edit').map((c) => c.body)).toEqual([{ date: '2026-12-23' }])
  await expect(planRow(page, 'Разобрать полку')).toBeVisible()
  await undoButton(page).click()
  await expect(waitingRow(page, 'Разобрать полку')).toBeVisible()
  await expect(planRow(page, 'Разобрать полку')).toHaveCount(0)
  await expect(page.locator('.toast')).toHaveCount(0)
})

test('the name opens a thing and does not move it', async ({ page }) => {
  const api = await openEmpty(page)
  if (phone()) expect((await waitingRow(page, 'Подписать коробки').boundingBox()).height).toBeGreaterThanOrEqual(44)
  await waitingRow(page, 'Разобрать полку').click()
  await expect(card(page).getByRole('button', { name: 'Без даты' })).toHaveAttribute('aria-pressed', 'true')
  expect(posted(api, '/api/tasks/41/edit')).toHaveLength(0)
})

test('«Без даты» sends an explicit field', async ({ page }) => {
  const api = await open(page)
  await openTask(page, 'Созвон по проекту')
  await card(page).getByRole('button', { name: 'Без даты' }).click()
  await expect.poll(() => posted(api, '/api/tasks/3/edit').map((c) => c.body)).toEqual([{ no_date: true }])
})

test('an undo the server refused says so and can be tried again', async ({ page }) => {
  const api = await openEmpty(page)
  let down = true
  await page.route(/\/api\/undo$/, (route) => (down ? route.fulfill({ status: 500, json: {} }) : route.fallback()))
  await put(page, 'Разобрать полку')
  await undoButton(page).click()
  await expect(page.locator('.toast')).toContainText('Не получилось отменить')
  down = false
  await page.locator('.toast').getByRole('button', { name: 'Повторить' }).click()
  await expect(waitingRow(page, 'Разобрать полку')).toBeVisible()
  expect(posted(api, '/api/undo')).toHaveLength(1)
})

test('a second action replaces the plaque, the first one stays done', async ({ page }) => {
  await openEmpty(page)
  await put(page, 'Разобрать полку')
  await planRow(page, 'Разобрать полку').locator('.ck').click()
  await expect(planRow(page, 'Разобрать полку')).toHaveClass(/done/)
  await expect(page.locator('.toast')).toHaveCount(1)
  await undoButton(page).click()
  await expect(planRow(page, 'Разобрать полку')).not.toHaveClass(/done/)
  await expect(waitingRow(page, 'Разобрать полку')).toHaveCount(0)
})

for (const mode of ['nexus', 'arcana']) {
  test(`the plaque leaves the menu and the line free (${mode})`, async ({ page }) => {
    await openEmpty(page, mode)
    await put(page, 'Разобрать полку')
    const toast = await page.locator('.toast').boundingBox()
    for (const part of await page.locator('.app-nav, .line').all()) {
      if (!await part.isVisible()) continue
      const box = await part.boundingBox()
      const apart = toast.y + toast.height <= box.y || box.y + box.height <= toast.y || toast.x + toast.width <= box.x || box.x + box.width <= toast.x
      expect(apart).toBe(true)
    }
  })
}

test('a finger that scrolls from a thing without a date takes nothing', async ({ browser }) => {
  test.skip(!phone(), 'touch')
  const context = await browser.newContext({ baseURL: 'http://localhost:4798', viewport: { width: 360, height: 420 }, hasTouch: true, isMobile: true })
  const page = await context.newPage()
  const api = await openEmpty(page)
  const box = await waitingRow(page, 'Разобрать полку').boundingBox()
  const touch = await context.newCDPSession(page)
  const at = (y) => [{ x: box.x + box.width / 2, y }]
  const start = box.y + box.height / 2
  await touch.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: at(start) })
  for (let i = 1; i <= 6; i++) await touch.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: at(start - i * 25) })
  await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  await page.waitForTimeout(300)
  expect(posted(api, '/api/tasks/41/edit')).toHaveLength(0)
  await context.close()
})

test('«Отменить» in an open card goes one step back, not to how the card was opened', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, makeData())
  await page.goto('/nexus')
  await planRow(page, 'Созвон по проекту').click()
  const press = (name) => card(page).getByRole('button', { name, exact: true }).click()
  const sent = () => posted(api, '/api/tasks/3/edit').map((c) => c.body)
  await press('Завтра')
  await press('21:30')
  await expect.poll(() => sent().length).toBe(2)
  await undoButton(page).click()
  await expect(page.locator('.toast')).toHaveCount(0)
  await press('11:00')
  await expect.poll(() => sent().length).toBe(3)
  expect(sent()[2]).toEqual({ date: '2026-12-24', deadline_time: '11:00' })
})


test('a press on the chosen time takes it off, a double press on a thing selects no text', async ({ page }) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, makeData())
  await page.goto('/nexus')
  await planRow(page, 'Созвон по проекту').dblclick()
  expect(await page.evaluate(() => String(window.getSelection()))).toBe('')
  if (!await card(page).isVisible()) await planRow(page, 'Созвон по проекту').click()
  await card(page).getByRole('button', { name: '19:00', exact: true }).click()
  await expect.poll(() => posted(api, '/api/tasks/3/edit').map((c) => c.body)).toEqual([{ no_time: true }])
})

const openSectionByName = async (page, label, change = () => {}, shown = '.itemlist') => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const data = makeData()
  change(data)
  const api = await mockApi(page, data)
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  if (page.viewportSize().width >= 1100) await page.locator('.rail').getByRole('button', { name: label }).click()
  else {
    await page.getByRole('button', { name: 'Мозг', exact: true }).click()
    await page.locator('.tile', { hasText: label }).click()
  }
  await expect(page.locator(shown).first()).toBeVisible()
  return api
}
const thingRow = (page, name) => page.locator('.itemlist .dr', { hasText: name })

test('shopping: categories, the tick, and it can be taken back', async ({ page }) => {
  const api = await openSectionByName(page, 'Покупки')
  await page.locator('.itemlist .chips').getByRole('button', { name: 'Дом', exact: true }).click()
  await expect(page.locator('.itemlist .dr')).toHaveCount(2)
  await page.locator('.itemlist .chips').getByRole('button', { name: 'Всё', exact: true }).click()
  await thingRow(page, 'Молоко').getByRole('button', { name: 'Молоко', exact: true }).click()
  await expect.poll(() => posted(api, '/api/lists/72/checkout').length).toBe(1)
  await expect(page.getByRole('button', { name: 'Куплено (1)' })).toBeVisible()
  await undoButton(page).click()
  await expect(page.getByRole('button', { name: 'Куплено (1)' })).toHaveCount(0)
  await expect(thingRow(page, 'Молоко')).toBeVisible()
})

test('inventory: a press opens the thing, beside the list on the computer, and saving shows at once', async ({ page }) => {
  const api = await openSectionByName(page, 'Инвентарь')
  await expect(thingRow(page, 'Кабель USB-C, 3 шт')).toContainText('верхний ящик стола')
  await thingRow(page, 'Паяльник').getByRole('button', { name: 'Открыть: Паяльник' }).click()
  const card = page.locator('.thing')
  await expect(card.getByRole('button', { name: /Где лежит/ })).toContainText('коробка на шкафу')
  await expect(card.getByText('Срок годности')).toHaveCount(0)        // empty: under «Ещё»
  if (page.viewportSize().width >= 1100) {
    await expect(page.locator('.split .panel')).toBeVisible()
    await expect(thingRow(page, 'Пластырь')).toBeVisible()
  }
  await card.getByRole('button', { name: /Название/ }).click()
  await card.getByRole('textbox', { name: 'Название' }).fill('Паяльник с подставкой')
  await card.getByRole('textbox', { name: 'Название' }).press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ name: 'Паяльник с подставкой' }])
  await expect(card.getByRole('button', { name: /Название/ })).toContainText('с подставкой')
  await undoButton(page).click()
  await expect(card.getByRole('button', { name: /Название/ })).not.toContainText('с подставкой')
  await expect(thingRow(page, 'Паяльник с подставкой')).toHaveCount(0)
})

test('phone: one title row with the arrow and the search, the list starts in the upper third', async ({ page }) => {
  test.skip(page.viewportSize().width >= 1100, 'the computer has its own layout')
  await openSectionByName(page, 'Покупки')
  await expect(page.locator('.app-header .meta')).toHaveCount(0)
  expect((await page.locator('.itemlist > .card').boundingBox()).y).toBeLessThan(page.viewportSize().height / 3)
  await expect(page.getByPlaceholder('Поиск', { exact: true })).toHaveCount(0)
  await page.locator('.app-header').getByRole('button', { name: 'Поиск' }).click()
  await expect(page.getByPlaceholder('Поиск', { exact: true })).toBeFocused()
  await page.getByRole('button', { name: 'Назад: Мозг' }).click()
  await expect(page.locator('.tile', { hasText: 'Покупки' })).toBeVisible()
  await expect(page.locator('.app-header')).toContainText('Всё, что ты помнишь и знаешь')

})

test('shopping: the icon of a category stands on its header, and a name is edited where it stands', async ({ page }) => {
  const api = await openSectionByName(page, 'Покупки')
  const home = page.getByRole('group', { name: 'Дом' }).filter({ has: page.locator('.cat-head') })
  await expect(home.locator('.cat-head')).toContainText('2')
  await expect(home.locator('.cat-head svg')).toHaveCount(1)
  await expect(page.locator('.itemlist .dr svg')).toHaveCount(0)
  await thingRow(page, 'Молоко').getByRole('button', { name: 'Переименовать: Молоко' }).click()
  const field = page.locator('.itemlist').getByRole('textbox', { name: 'Название' })
  await field.fill('Молоко 2 л')
  await field.press('Enter')
  await expect.poll(() => api.calls.filter((c) => c.method === 'PATCH').map((c) => c.body)).toEqual([{ name: 'Молоко 2 л' }])
  await expect(thingRow(page, 'Молоко 2 л')).toBeVisible()
  await expect(page.locator('.thing')).toHaveCount(0)
  await undoButton(page).click()
  await expect(thingRow(page, 'Молоко 2 л')).toHaveCount(0)
})

test('the title keeps the tails of its letters, and on the computer the groups stand in two columns until a thing is open', async ({ page }) => {
  await openSectionByName(page, 'Покупки')
  const columns = () => page.locator('.itemlist .groups').evaluate((el) => getComputedStyle(el).columnCount)
  if (page.viewportSize().width < 1100) {
    const [box, font] = await page.locator('.app-header h1 > span:not(.title-slot)').evaluate((el) => [el.getBoundingClientRect().height, parseFloat(getComputedStyle(el).fontSize)])
    expect(box).toBeGreaterThanOrEqual(font * 1.25)
    return
  }
  expect(await columns()).toBe('2')
  await page.getByRole('button', { name: 'Открыть: Молоко' }).click()
  await expect(page.locator('.split .panel')).toBeVisible()
  expect(await columns()).toBe('1')
  // «Ещё» shows everything at once: the card is not cut in the middle of the page; what is under the water comes up with the page
  await page.locator('.split > .panel .more').first().click()
  await expect.poll(() => page.locator('.split > .panel').evaluate((el) => el.scrollHeight - el.clientHeight)).toBeLessThanOrEqual(1)
  await page.locator('.app-scroll').evaluate((el) => { el.scrollTop = el.scrollHeight })
  await expect.poll(() => page.locator('.split > .panel').evaluate((el) => el.getBoundingClientRect().bottom - parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--shore')))).toBeLessThanOrEqual(0)
})


test('the moon of Arcana: a press shows how it looks and what comes next, Escape closes it', async ({ page }) => {
  await mockApi(page)
  await page.goto('/arcana')
  await page.getByRole('button', { name: 'Луна: Растущая луна' }).click()
  const card = page.getByRole('dialog', { name: 'Луна сегодня' })
  await expect(card).toContainText('Освещена на 98%, 14 дней от новолуния')
  await expect(card.locator('.next > span')).toHaveCount(4)
  await page.waitForTimeout(900)
  await page.screenshot({ path: `test-results/moon-${test.info().project.name}.png` })
  await page.keyboard.press('Escape')
  await expect(card).toHaveCount(0)
  await page.goto('/nexus')
  await expect(page.getByRole('button', { name: /^Луна:/ })).toHaveCount(0)
})

for (const mode of ['nexus', 'arcana']) {
  test(`subtasks are written one after another and ticked off in the card (${mode})`, async ({ page }) => {
    const api = await open(page, {}, `/${mode}`)
    const [title, path] = mode === 'nexus' ? ['Созвон по проекту', '/api/tasks/3'] : ['Подготовить алтарь', '/api/arcana/works/13']
    await openTask(page, title)
    const field = card(page).getByRole('textbox', { name: 'Добавить подзадачу' })
    for (const text of ['Открыть повестку', 'Записать итог']) { await field.fill(text); await field.press('Enter'); await expect(field).toHaveValue('') }
    await expect.poll(() => posted(api, `${path}/subtasks`).map((c) => c.body.title)).toEqual(['Открыть повестку', 'Записать итог'])
    await expect(card(page).locator('.points .dr')).toHaveCount(2)
    await card(page).locator('.points').getByRole('button', { name: 'Открыть повестку' }).click()
    await expect(card(page).locator('.points')).toContainText('1 из 2')
    expect(api.errors).toEqual([])
  })
}

test('the last button has the rest and no second set of buttons: the name, the length, the reminder, deleting in two presses', async ({ page }) => {
  const api = await open(page)
  await openTask(page, 'Созвон по проекту')
  const press = (name) => card(page).getByRole('button', { name, exact: true }).click()
  const sent = () => posted(api, '/api/tasks/3/edit').map((c) => c.body)
  await press('1,5 ч')
  await press('Название, точное время, напоминание')
  await expect(card(page).getByText('Редактировать')).toHaveCount(0)
  // what it opened is brought up to be seen: not under the edge of the card, not under the water
  const name = card(page).getByRole('textbox', { name: 'Название' })
  await expect.poll(async () => name.evaluate((el) => {
    const r = el.getBoundingClientRect(), shore = parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--shore')) || innerHeight
    return r.bottom <= (innerWidth < 1100 ? innerHeight : shore) && el.contains(document.elementFromPoint(r.x + 20, r.y + r.height / 2))
  })).toBe(true)
  await press('За час')
  await card(page).getByRole('textbox', { name: 'Название' }).fill('Созвон с командой')
  await page.keyboard.press('Enter')
  await expect.poll(sent).toEqual([{ duration_min: 90, explicit_duration: true }, { reminder_date: '2026-12-23', time: '18:00' }, { title: 'Созвон с командой' }])
  await press('Удалить')
  expect(posted(api, '/api/tasks/3/cancel')).toHaveLength(0)
  await press('Точно удалить?')
  await expect.poll(() => posted(api, '/api/tasks/3/cancel').length).toBe(1)
  await expect(card(page)).toHaveCount(0)
})

test('two fingers sideways on a trackpad change Nexus and Arcana', async ({ page }) => {
  test.skip(phone(), 'a trackpad')
  await open(page)
  await page.mouse.move(700, 420)
  const swipe = async (dx) => { for (let i = 0; i < 8; i++) await page.mouse.wheel(dx, 0) }
  await swipe(-40)
  await page.waitForTimeout(400)
  await expect(page).toHaveURL(/\/nexus$/)
  await swipe(40)
  await expect(page).toHaveURL(/\/arcana$/)
  await page.waitForTimeout(1500)
  await swipe(-40)
  await expect(page).toHaveURL(/\/nexus$/)
})

test('Enter twice in the line writes one thing, and the text is gone before the day is loaded again', async ({ page }) => {
  test.skip(phone(), 'the line stands on the computer')
  const api = await open(page)
  let free
  const held = new Promise((r) => { free = r })
  await page.route('**/api/day?*', async (route) => { await held; await route.fallback() })
  const line = page.getByLabel('Записать или найти')
  await line.fill('Полить фикус')
  await line.press('Enter')
  await line.press('Enter')
  await expect(line).toHaveValue('')
  await line.press('Enter')
  free()
  await expect(page.locator('.plan, .loose, .allday').getByText('Полить фикус').first()).toBeVisible()
  expect(posted(api, '/api/tasks').map((c) => c.body.title)).toEqual(['Полить фикус'])
  expect(api.errors).toEqual([])
})

test('inventory: the things of the Atelier stand on their shelves, a few at first, and open there', async ({ page }) => {
  const thing = (i, shelf, about) => ({ id: `atelier-${i}`, name: `${shelf} ${i}`, shelf, about, link: 'https://atelier.test/#/items' })
  await openSectionByName(page, 'Инвентарь', (data) => {
    data.things = { available: false, generated_at: '2026-12-23T12:30:00Z', items: [...[1, 2, 3, 4, 5, 6, 7].map((i) => thing(i, 'Гардероб', 'одежда')), thing(8, 'Уход', 'уход · заканчивается')] }
  })
  const shelf = (name) => page.getByRole('group', { name, exact: true })
  await expect(shelf('Гардероб').locator('.item')).toHaveCount(4)
  await expect(shelf('Уход')).toContainText('заканчивается')
  await expect(page.getByText('Ателье не отвечает, вещи на 15:30')).toBeVisible()
  await expect(shelf('Уход').getByRole('link')).toHaveAttribute('href', 'https://atelier.test/#/items')
  await page.getByRole('group', { name: 'Категории' }).getByRole('button', { name: 'Гардероб' }).click()
  await expect(shelf('Гардероб').locator('.item')).toHaveCount(7)
  if (phone()) return                       // there the search is behind its sign
  await page.getByPlaceholder('Поиск').fill('уход 8')
  await expect(shelf('Уход').locator('.item')).toHaveCount(1)
  await expect(shelf('Гардероб')).toHaveCount(0)
})

test('purchases: what ran out in the Atelier stands among them, a tick buys it there and can be taken back', async ({ page }) => {
  const api = await openSectionByName(page, 'Покупки', (data) => {
    data.toBuy = { available: true, generated_at: null, items: [{ id: 'atelier-8', name: 'Тестовый шампунь', shelf: 'Уход', about: 'уход · закончилось', wish: false, link: '' }] }
  })
  const thing = page.getByRole('group', { name: 'Уход', exact: true }).locator('.item')
  await expect(thing).toContainText('закончилось')
  await thing.locator('.ck').click()
  await expect(thing).toHaveCount(0)
  expect(posted(api, '/api/shell/atelier/bought').map((c) => c.body)).toEqual([{ item_id: 8, wish: false }])
  await page.getByRole('button', { name: 'Вернуть', exact: true }).click()
  await expect(thing).toHaveCount(1)
})

test('purchases: what the cats run out of stands on their shelf, a tick buys it in their app and can be taken back', async ({ page }) => {
  const api = await openSectionByName(page, 'Покупки', (data) => {
    data.catsToBuy = { available: true, generated_at: null, items: [{ id: 'cats-3', name: 'Тестовый наполнитель', shelf: '🐾 Коты', about: 'наполнитель · закончилось', link: '' }] }
  })
  const thing = page.getByRole('group', { name: 'Коты', exact: true }).locator('.item').filter({ hasText: 'Тестовый наполнитель' })
  await thing.locator('.ck').click()
  await expect(thing).toHaveCount(0)
  expect(posted(api, '/api/shell/cats/bought').map((c) => c.body)).toEqual([{ item_id: 3 }])
  await page.getByRole('button', { name: 'Вернуть', exact: true }).click()
  await expect(thing).toHaveCount(1)
})

test('what the sitter sees is opened from the cats, not from the purchases', async ({ page }) => {
  await openSectionByName(page, 'Коты', undefined, '.inline-tab')
  await page.getByRole('button', { name: 'Что видит ситтер' }).click()
  await expect(page.getByText('Тестовый корм')).toBeVisible()
})

test('the sections that do not stand at once open in their own row', async ({ page }) => {
  const api = await open(page)
  await openTask(page, 'Созвон по проекту')
  const row = card(page).getByRole('group', { name: 'Раздел' })
  await expect(row.getByRole('button', { name: 'Коты' })).toHaveCount(0)
  await row.getByRole('button', { name: /^Ещё \d/ }).click()
  await row.getByRole('button', { name: 'Коты' }).click()
  await expect.poll(() => posted(api, '/api/tasks/3/cat').length + posted(api, '/api/tasks/3/edit').length).toBe(1)
  expect(api.errors).toEqual([])
})

test('a new tab of a browser that is signed in opens the page, one that is not goes to the login', async ({ page }) => {
  await page.route('https://login.heylark.dev/**', (r) => r.fulfill({ contentType: 'text/html', body: 'вход' }))
  const visits = []
  page.on('framenavigated', (f) => visits.push(f.url()))
  await open(page)
  await expect(page.locator('.app-header')).toBeVisible()
  expect(visits.filter((u) => u.includes('login.heylark.dev'))).toEqual([])
  await page.route('**/api/**', (r) => r.fulfill({ status: 401, json: {} }))
  await page.goto('/nexus')
  await expect(page).toHaveURL(/login\.heylark\.dev\/\?next=.*nexus/)
})
