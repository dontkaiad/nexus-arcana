// «Запись», the owner's side of booking (#577). Invented people and hours; the API is a stateful mock.
import { expect, test } from '@playwright/test'
import { mockApi } from './mock.mjs'

const NOW = new Date('2026-12-25T12:00:00+03:00')
const win = (id, context, weekday, start, end, more = {}) => ({ id, context, weekday, specific_date: null, start_time: start, end_time: end,
  tz: 'Europe/Moscow', slot_minutes: 60, min_notice_hours: 12, max_advance_days: 60, buffer_before_min: 0, buffer_after_min: 0, active: true, ...more })
const booking = (id, name, status, start, note, context = 'friends', more = {}) => ({ id, token: `tok-${id}`, status, context, start, end: start, requester_name: name, note, hours: 1, contact: '', meeting_type_id: null, ...more })

async function open(page, rules, more = [], side = 'nexus') {
  await page.clock.setFixedTime(NOW)
  const api = await mockApi(page, undefined, rules)
  const db = {
    windows: [win(1, 'friends', 1, '19:00', '22:00'), win(2, 'friends', 3, '19:00', '21:00'), win(3, 'friends', 5, '13:00', '19:00'), win(4, 'friends', 6, '14:00', '17:00'),
      win(5, 'arcana', 0, '20:00', '22:00'), win(6, 'arcana', 2, '20:00', '23:00'), win(7, 'arcana', 4, '21:00', '23:00'), ...more],
    requests: [booking(11, 'Тучка', 'pending', '2027-01-08T18:00:00+00:00', 'Полгода всё валится из рук', 'arcana', { contact: '@tuchka_example' }),
      booking(12, 'Пончик', 'confirmed', '2026-12-26T12:00:00+00:00', 'Кофе и планы на год'),
      booking(13, 'Рыжик', 'confirmed', '2026-12-29T17:00:00+00:00', 'Созвон')],
    blocks: [{ id: 21, start_at: '2027-01-02T00:00:00+03:00', end_at: '2027-01-05T23:59:00+03:00', reason: 'в отъезде' }],
    types: [{ id: 31, context: 'arcana', slug: 'practice-consult', title: 'Консультация', duration_min: 60, active: true }],
  }
  const sent = []
  let id = 100
  await page.route('**/api/booking/**', async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname.replace('/api/booking', '')
    const method = req.method()
    const body = method === 'GET' ? null : JSON.parse(req.postData() || 'null')
    const json = (x) => route.fulfill({ json: x })
    if (method !== 'GET') sent.push(`${method} ${path}`)
    const rule = Object.entries(rules || {}).find(([k]) => `${method} ${path}`.startsWith(k))?.[1]
    if (rule) return route.fulfill({ status: rule.status, json: {} })
    const table = { '/availability': 'windows', '/blocks': 'blocks', '/meeting-types': 'types' }
    const [, base, row] = path.match(/^(\/[a-z-]+)(?:\/(\d+))?$/) || []
    if (table[base]) {
      const list = db[table[base]]
      if (method === 'GET') return json({ [table[base]]: list })
      if (method === 'DELETE') { db[table[base]] = list.filter((x) => x.id !== Number(row)); return json({ deleted: true }) }
      const fields = base === '/blocks' ? { start_at: body.start, end_at: body.end, reason: body.reason } : body
      if (method === 'PATCH') { Object.assign(list.find((x) => x.id === Number(row)), fields); return json({}) }
      const made = base === '/availability' ? win(++id, fields.context, fields.weekday ?? null, fields.start_time, fields.end_time, fields) : { id: ++id, ...fields }
      list.push({ ...made, id })
      return json(made)
    }
    if (path === '/requests') return json({ requests: db.requests })
    const decide = path.match(/^\/requests\/(\d+)\/(confirm|decline)$/)
    if (decide) {
      const r = db.requests.find((x) => x.id === Number(decide[1]))
      if (decide[2] === 'confirm') r.status = 'confirmed'
      else db.requests = db.requests.filter((x) => x !== r)
      return json({ ...r, zarya_dm_sent: true })
    }
    if (path === '/history') return json({ bookings: [...db.requests, booking(9, 'Пончик', 'cancelled_by_requester', '2026-12-12T12:00:00+00:00', 'Прогулка')] })
    if (path === '/calendar') return json({ events: [{ start: '2026-12-26T12:00:00+00:00', end: '2026-12-26T13:00:00+00:00', title: 'Кофе с Пончиком', kind: 'booking', side: 'friends' },
      { start: '2027-01-08T18:00:00+00:00', end: '2027-01-08T19:00:00+00:00', title: 'Тучка', kind: 'booking', side: 'arcana' }] })
    if (/\/cancel$/.test(path)) { db.requests = db.requests.filter((x) => `/${x.token}/cancel` !== path); return json({}) }
    if (/^\/\d+\/reschedule$/.test(path)) { db.requests.find((x) => `/${x.id}/reschedule` === path).start = body.start; return json({}) }
    return route.fulfill({ status: 404, json: {} })
  })
  await page.goto(`/${side}`)
  if (page.viewportSize().width >= 1100) await page.locator('.rail').getByRole('button', { name: 'Заря' }).click()
  else {
    await page.locator('.app-nav button').nth(1).click()
    await page.getByRole('button', { name: /Заря/ }).click()
  }
  await expect(page.getByRole('region', { name: 'Когда ключи висят' })).toBeVisible()
  return { api, db, sent }
}

const shot = async (page, info, name) => {
  if (!process.env.SHOTS) return
  // the screen scrolls inside the app, so the window is made tall for the picture; the phone at both its widths
  const size = page.viewportSize()
  const phone = info.project.name === 'phone'
  for (const width of phone ? [360, 390] : [size.width]) {
    await page.setViewportSize({ width, height: phone ? 2000 : 1500 })
    await page.screenshot({ path: `${process.env.SHOTS}/owner-${name}-${phone ? width : 'mac'}.png` })
  }
  await page.setViewportSize(size)
}
const week = (page) => page.getByRole('region', { name: 'Когда ключи висят' })
const cell = (page, name) => week(page).getByRole('button', { name, exact: true })
const day = async (page, d) => { if (page.viewportSize().width < 1100) await week(page).getByRole('group', { name: 'День недели' }).getByRole('button', { name: d }).click() }
const times = (db) => db.windows.filter((w) => w.weekday !== null).map((w) => `${w.context[0]}${w.weekday} ${w.start_time}-${w.end_time}`).sort()

test('a request is answered with a key', async ({ page }, info) => {
  const { sent } = await open(page, undefined, [], 'arcana')
  const asking = page.getByRole('region', { name: 'Просят ключ' })
  await expect(asking).toContainText('Тучка')
  await expect(asking).toContainText('@tuchka_example')
  await expect(asking).toContainText('21:00')
  await shot(page, info, 'section')
  await asking.getByRole('button', { name: 'Дать ключ' }).click()
  await expect(asking.getByRole('status')).toContainText('Ключ отдан: Тучка')
  expect(sent).toContain('POST /requests/11/confirm')
  await expect(page.getByRole('region', { name: 'Уже с ключом' })).toContainText('Тучка')
})

test('a given key is moved, and cancelled only on the second press', async ({ page }, info) => {
  const { sent, db } = await open(page)
  const given = page.getByRole('region', { name: 'Уже с ключом' })
  await given.getByRole('button', { name: /Пончик/ }).click()
  await shot(page, info, 'given-open')
  await given.getByLabel('Время').fill('17:00')
  await given.getByRole('button', { name: 'Перенести' }).click()
  await expect.poll(() => db.requests.find((r) => r.id === 12).start).toBe('2026-12-26T17:00:00+03:00')
  await given.getByRole('button', { name: /Рыжик/ }).click()
  await given.getByRole('button', { name: 'Отменить запись' }).click()
  expect(sent).not.toContain('POST /tok-13/cancel')
  await given.getByRole('button', { name: 'Точно отменить?' }).click()
  await expect(given).not.toContainText('Рыжик')
})

test('a tap paints an hour beside a window, one tap takes it back', async ({ page }, info) => {
  const { db } = await open(page)
  const before = times(db)
  await day(page, 'вт')
  await cell(page, 'вт 18:00, закрыто').click()
  await expect(cell(page, 'вт 18:00, встреча')).toBeVisible()
  await expect.poll(() => times(db)).toContain('f1 18:00-22:00')
  await week(page).getByRole('button', { name: 'Отменить' }).click()
  await expect.poll(() => times(db)).toEqual(before)
  await expect(cell(page, 'вт 18:00, закрыто')).toBeVisible()
  await shot(page, info, 'week')
})

test('a drag over the hours is one window; the same colour clears the middle', async ({ page }, info) => {
  const { db, sent } = await open(page)
  await day(page, 'пн')
  await week(page).getByRole('button', { name: 'Консультация', exact: true }).click()
  const from = cell(page, 'пн 15:00, закрыто')
  await from.evaluate((el) => el.scrollIntoView({ block: 'center' }))      // clear of the phone's bar
  const a = await from.boundingBox()
  const b = await cell(page, 'пн 17:00, закрыто').boundingBox()
  if (info.project.name === 'phone') {
    // the same pointer events a thumb sends
    const touch = await page.context().newCDPSession(page)
    const point = (box) => [{ x: box.x + box.width / 2, y: box.y + box.height / 2 }]
    await touch.send('Input.dispatchTouchEvent', { type: 'touchStart', touchPoints: point(a) })
    for (let i = 1; i <= 8; i++) await touch.send('Input.dispatchTouchEvent', { type: 'touchMove', touchPoints: [{ x: a.x + a.width / 2, y: a.y + a.height / 2 + ((b.y - a.y) * i) / 8 }] })
    await touch.send('Input.dispatchTouchEvent', { type: 'touchEnd', touchPoints: [] })
  } else {
    await page.mouse.move(a.x + a.width / 2, a.y + a.height / 2)
    await page.mouse.down()
    await page.mouse.move(b.x + b.width / 2, b.y + b.height / 2, { steps: 8 })
    await page.mouse.up()
  }
  await expect.poll(() => times(db)).toContain('a0 15:00-18:00')
  expect(sent.filter((s) => s.startsWith('POST /availability'))).toHaveLength(1)
  await cell(page, 'пн 16:00, консультация').click()
  await expect.poll(() => times(db)).toEqual(expect.arrayContaining(['a0 15:00-16:00', 'a0 17:00-18:00']))
})

test('a window with minutes is shown as it is and left alone', async ({ page }) => {
  const { sent } = await open(page, undefined, [win(8, 'friends', 0, '14:30', '16:00')])
  await day(page, 'пн')
  await expect(week(page)).toContainText('пн 14:30–16:00')
  await cell(page, 'пн 15:00, окно не по часам').click()
  await expect(week(page).getByRole('status')).toContainText('не трогаю')
  expect(sent).toEqual([])
})

test('a one-off window and days away are added and listed', async ({ page }, info) => {
  const { db } = await open(page)
  await week(page).getByRole('button', { name: 'Меня не будет' }).click()
  const one = page.getByRole('form', { name: 'Разовое окно' })
  await one.getByLabel('День').fill('2027-01-09')
  await one.getByRole('button', { name: 'Повесить ключ' }).click()
  await expect(page.getByText(/только сб, 9 января, 14:00–18:00/)).toBeVisible()
  const away = page.getByRole('form', { name: 'Меня не будет' })
  await away.getByLabel('С дня').fill('2027-02-01')
  await away.getByLabel('Почему').fill('выходные')
  await away.getByRole('button', { name: 'Отметить' }).click()
  await expect(page.getByText('1 февраля, выходные')).toBeVisible()
  expect(db.blocks.at(-1).start_at).toBe('2027-02-01T00:00:00+03:00')
  await shot(page, info, 'dates')
})

test('types, history and what is busy open from the bottom', async ({ page }, info) => {
  const { sent } = await open(page)
  await page.getByRole('button', { name: 'Типы встреч' }).click()
  await page.getByRole('form', { name: 'Тип встречи' }).getByLabel('Название').fill('Кофе')
  await page.getByRole('form', { name: 'Тип встречи' }).getByRole('button', { name: 'Добавить' }).click()
  await expect(page.getByText('Кофе, 60 мин')).toBeVisible()
  await page.getByRole('button', { name: 'История' }).click()
  await expect(page.getByText('отменил гость')).toBeVisible()
  await page.getByRole('button', { name: 'Что занято' }).click()
  await expect(page.getByText('Кофе с Пончиком')).toBeVisible()
  expect(sent).toEqual(['POST /meeting-types'])
  await shot(page, info, 'bottom')
})

test('a refused save says so and shows the week as it is', async ({ page }) => {
  await open(page, { 'POST /availability': { status: 500 } })
  await day(page, 'пн')
  await cell(page, 'пн 13:00, закрыто').click()
  await expect(page.getByText('Окна не сохранились')).toBeVisible()
  await expect(cell(page, 'пн 13:00, закрыто')).toBeVisible()
})

test('nothing runs off a narrow screen', async ({ page }, info) => {
  if (info.project.name !== 'phone') test.skip()
  await open(page)
  const over = await page.evaluate(() => [...document.querySelectorAll('.bk *')].filter((e) => e.getBoundingClientRect().right > window.innerWidth + 1).length)
  expect(over).toBe(0)
})

test('Nexus says only that a request waits, and leads to it in Arcana', async ({ page }, info) => {
  await open(page)
  await expect(page.getByRole('region', { name: 'Просят ключ' })).toHaveCount(0)
  await expect(page.locator('.bk')).not.toContainText('Тучка')
  await page.getByRole('button', { name: 'Что занято' }).click()
  await expect(page.locator('.bk')).toContainText('занято')
  await expect(page.locator('.bk')).not.toContainText('Тучка')
  await shot(page, info, 'nexus')
  await page.getByRole('button', { name: 'В Аркане ждёт заявка' }).click()
  await expect(page.getByRole('region', { name: 'Просят ключ' })).toContainText('Тучка')
  await expect(page).toHaveURL(/\/arcana$/)
  await expect(page.getByRole('region', { name: 'Уже с ключом' })).not.toContainText('Пончик')
  await expect(week(page).getByRole('button', { name: 'Консультация', exact: true })).toHaveAttribute('aria-pressed', 'true')
  await page.getByRole('button', { name: 'Что занято' }).click()
  await expect(page.locator('.bk')).not.toContainText('Кофе с Пончиком')
  await shot(page, info, 'arcana')
})
