// Zarya's site (#578): the page from the repository in a real browser, the API invented here, no server.
import { expect, test } from '@playwright/test'
import { existsSync, readFileSync, statSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

const WEB = fileURLToPath(new URL('../../backend/booking_web/', import.meta.url))
const ICONS = fileURLToPath(new URL('../public/icons/', import.meta.url))
const SKY = fileURLToPath(new URL('../dist/booking-sky.js', import.meta.url))
const ORIGIN = 'http://booking.test'
const NOW = new Date('2026-12-25T12:00:00+03:00')

// the hours of the design's prototype: what a weekday offers, a few days left empty
const WEEK = { friends: { 2: ['19:00', '20:00', '21:00'], 4: ['19:00', '20:30'], 6: ['13:00', '14:00', '15:00', '17:00', '18:30'], 0: ['14:00', '16:00'] },
  arcana: { 1: ['20:00', '21:30'], 3: ['20:00', '21:00', '22:00'], 5: ['21:00', '22:00'] } }
function slots(ctx) {
  const out = []
  for (let i = 1; i <= 90; i++) {
    const d = new Date(Date.UTC(2026, 11, 25 + i))
    if ((d.getUTCDate() * 7 + d.getUTCMonth()) % 5 === 0) continue
    for (const t of WEEK[ctx][d.getUTCDay()] || []) {
      const start = new Date(`${d.toISOString().slice(0, 10)}T${t}:00+03:00`)
      out.push({ start: start.toISOString(), end: new Date(start.getTime() + 3600e3).toISOString() })
    }
  }
  return out
}
const booked = (token, context, start, note, status = 'confirmed', more = {}) => ({ id: 1, token, status, context, note, hours: 1, kind: '',
  start: new Date(start).toISOString(), end: new Date(new Date(start).getTime() + 3600e3).toISOString(), requester_name: 'Тучка', ...more })

async function open(page, { role = 'guest', tg = null, name = '', mine = [], rules = {}, keys = [], now = NOW, motion = false, sky = false, types = ['Консультация'] } = {}) {
  await page.clock.setFixedTime(now)
  if (motion) await page.emulateMedia({ reducedMotion: 'no-preference' })
  const db = { mine: structuredClone(mine), role, out: false }
  const sent = []
  const fetched = []
  await page.route(/fonts\.(googleapis|gstatic)\.com/, (r) => (process.env.SHOTS ? r.continue() : r.abort()))
  await page.route('https://heylark.dev/analytics.js*', (r) => r.fulfill({ contentType: 'application/javascript', body: '' }))
  await page.route(`${ORIGIN}/**`, async (route) => {
    const req = route.request()
    const url = new URL(req.url())
    const path = url.pathname
    if (path === '/assets/booking-sky.js') return sky ? route.fulfill({ contentType: 'text/javascript', body: readFileSync(SKY) }) : route.fulfill({ status: 404 })
    const file = path === '/' ? `${WEB}index.html` : path.startsWith('/assets/') ? `${WEB}${path.slice(1)}` : path.startsWith('/icons/') ? `${ICONS}${path.slice(7)}` : null
    if (file) {
      if (!existsSync(file)) return route.fulfill({ status: 404 })
      fetched.push({ path, bytes: statSync(file).size })
      const type = { html: 'text/html; charset=utf-8', webp: 'image/webp', png: 'image/png', svg: 'image/svg+xml' }[file.split('.').pop()]
      return route.fulfill({ contentType: type, body: readFileSync(file) })
    }
    const api = path.replace('/api/booking', '')
    const body = req.method() === 'GET' ? null : JSON.parse(req.postData() || 'null')
    const json = (x) => route.fulfill({ json: x })
    if (req.method() !== 'GET') sent.push({ path: api, body })
    const rule = rules[`${req.method()} ${api}`]
    if (db.out && api === '/me') return json({ role: 'guest', tg_id: null })
    if (rule) return route.fulfill({ status: rule, json: {} })
    if (api === '/me') return json({ role: db.role, tg_id: tg, name })
    if (api === '/slots') return json({ slots: slots(url.searchParams.get('context')) })
    if (api === '/meeting-types') return json({ types: types.map((title, i) => ({ id: 31 + i, title, context: 'arcana', active: !title.startsWith('-') })) })
    if (api === '/mine') return json({ bookings: db.mine.filter((b) => ['pending', 'confirmed'].includes(b.status)) })
    if (api === '/book') {
      const made = booked(`tok-${db.mine.length + 1}`, body.context, body.start, body.note, body.context === 'friends' ? 'confirmed' : 'pending', { hours: body.hours })
      db.mine.push(made)
      return json(made)
    }
    const one = api.match(/^\/(?:request\/)?([^/]+)(?:\/(move|note|cancel))?$/)
    const found = one && db.mine.find((b) => b.token === one[1])
    if (!found) return route.fulfill({ status: 404, json: {} })
    if (one[2] === 'cancel') { found.status = 'cancelled_by_requester'; return json(found) }
    if (one[2] === 'note') found.note = body.note
    if (one[2] === 'move') Object.assign(found, { start: body.start, end: new Date(Date.parse(body.start) + found.hours * 3600e3).toISOString() })
    return json(found)
  })
  await page.addInitScript((tokens) => {
    if (tokens.length && !sessionStorage.getItem('seeded')) { sessionStorage.setItem('seeded', '1'); localStorage.setItem('zarya_keys', JSON.stringify(tokens)) }
    window.booked = []
    document.addEventListener('hl:booked', (e) => window.booked.push(e.detail))
  }, keys)
  await page.goto(`${ORIGIN}/`)
  await expect(page.locator('#panel')).toHaveAttribute('aria-busy', 'false')
  return { db, sent, fetched }
}

const say = (page) => page.locator('#says')
const posed = (page) => page.locator('[data-pose]:not(.off)')
const button = (page, name) => page.locator('#panel').getByRole('button', { name, exact: true })
const january = (page) => button(page, 'Следующий месяц').click()
const dayOf = (page, d, free = true) => button(page, `${d} января, ${free ? 'есть окна' : 'окон нет'}`)

// every state is pictured at the widths asked for: the phone at 360 and 390, the computer as the design was drawn
async function shot(page, info, name) {
  if (!process.env.SHOTS) return
  await page.evaluate(async () => { window.scrollTo(0, 0); await document.fonts.ready; await Promise.all([...document.images].filter((i) => i.src).map((i) => i.decode().catch(() => {}))) })
  await page.waitForTimeout(1400)                     // the sky and the pose change over
  const size = page.viewportSize()
  const phone = info.project.name === 'phone'
  for (const width of phone ? [360, 390] : [1360]) {
    await page.setViewportSize({ width, height: phone ? 800 : 880 })
    await page.waitForTimeout(500)
    await page.screenshot({ path: `${process.env.SHOTS}/${name}-${phone ? width : 'mac'}.png`, fullPage: phone })
  }
  await page.setViewportSize(size)
}
test.beforeEach(async ({ page }, info) => { if (info.project.name === 'computer') await page.setViewportSize({ width: 1360, height: 880 }) })

test('a guest asks for a practice: a name and where to answer, then the key waits', async ({ page }, info) => {
  const { sent, fetched } = await open(page)
  await expect(button(page, 'Консультация')).toHaveAttribute('aria-pressed', 'true')
  await expect(say(page)).toHaveText('А, ты по делу… Выбирай вечер, я спрошу Кай.')
  const bytes = fetched.reduce((sum, f) => sum + f.bytes, 0)
  expect(bytes).toBeLessThan(600_000)                 // the fonts take under 100 KB more
  expect(fetched.map((f) => f.path).join()).not.toMatch(/zarya-(give|none|hush|wink)/)
  await january(page)
  await shot(page, info, 'practice-month')
  await dayOf(page, 8).click()
  await expect(say(page)).toHaveText('Пятница, 8 января. Во сколько?')
  await button(page, '21:00').click()
  await expect(say(page)).toHaveText('В 21:00. Войди через Telegram, и я сразу пойму, кто ты.')
  await expect(page.getByLabel('Как тебя зовут')).toHaveCount(0)
  await shot(page, info, 'who')
  await button(page, 'У меня нет Telegram').click()
  await expect(page.getByRole('group', { name: 'Что за практика' })).toHaveCount(0)      // one kind is no choice
  await expect(say(page)).toHaveText('В 21:00. Сначала консультация: без диагностики Кай ни за что не берётся. С чем идёшь?')
  await shot(page, info, 'practice')
  await button(page, 'Попросить ключ').click()
  expect(sent).toHaveLength(0)                        // the name is asked first
  await page.getByLabel('Как тебя зовут').fill('Тучка')
  await page.getByLabel('Куда ответить: телефон или почта').fill('@tuchka_example')
  await page.getByLabel('С чем идёшь').fill('вопрос')
  await button(page, 'Попросить ключ').click()
  await expect(say(page)).toHaveText('Ключ отложила. Кай скажет «да», и он твой.')
  await expect(posed(page)).toHaveAttribute('data-pose', 'hush')
  await expect(page.locator('#panel')).toContainText('Консультация, 21:00 по Москве, ждём ответа Кай')
  await expect(button(page, 'Вернуть ключ')).toBeVisible()
  await expect(page.getByRole('link', { name: 'В календарь' })).toHaveCount(0)
  expect(sent[0].body).toMatchObject({ context: 'arcana', meeting_type_id: 31, requester_name: 'Тучка', requester_contact: '@tuchka_example' })
  expect(await page.evaluate(() => window.booked)).toEqual(['arcana'])
  await shot(page, info, 'wait')
  await page.reload()
  await expect(say(page)).toHaveText('Ключ отложила. Кай скажет «да», и он твой.')
})

test('a friend takes a key, changes the words, moves it and gives it back', async ({ page }, info) => {
  const { sent, db } = await open(page, { role: 'friend', tg: 555001 })
  await expect(button(page, 'Встреча')).toHaveAttribute('aria-pressed', 'true')
  await expect(say(page)).toHaveText('Где висит ключ, там Кай свободна. Выбирай день!')
  await january(page)
  await shot(page, info, 'main')
  await dayOf(page, 9).click()
  await button(page, '13:00').click()
  await expect(page.getByRole('group', { name: 'На сколько часов' }).getByRole('button')).toHaveCount(3)
  await button(page, '15:00').click()
  await expect(page.getByRole('group', { name: 'На сколько часов' }).getByRole('button')).toHaveCount(1)
  await expect(say(page)).toHaveText('В 15:00, хорошо! О чём будете говорить?')
  await shot(page, info, 'time')
  await button(page, 'Взять ключ').click()
  expect(sent).toHaveLength(0)                        // a meeting says what it is for
  await page.getByLabel('О чём встреча').fill('Кофе и планы на год')
  await button(page, 'Взять ключ').click()
  await expect(say(page)).toHaveText('Держи ключ! За день напомню, а потеряешь, так это уже не мой департамент.')
  await expect(posed(page)).toHaveAttribute('data-pose', 'give')
  await expect(page.locator('.jingle')).toHaveCount(2)
  await expect(page.getByRole('heading', { name: 'Суббота, 9 января' })).toBeVisible()
  await expect(page.getByRole('link', { name: 'В календарь' })).toHaveAttribute('href', '/api/booking/request/tok-1/event.ics')
  await shot(page, info, 'key')
  await page.getByLabel(/можно поменять/).fill('Чай')
  await page.getByLabel(/можно поменять/).press('Enter')
  await expect.poll(() => db.mine[0].note).toBe('Чай')
  await button(page, 'Перенести').click()
  await expect(page.locator('#panel')).toContainText('Переносим ключ')
  await dayOf(page, 16).click()
  await button(page, '17:00').click()
  await shot(page, info, 'move')
  await button(page, 'Перенести').click()
  await expect(page.getByRole('heading', { name: 'Суббота, 16 января' })).toBeVisible()
  await button(page, 'Вернуть ключ').click()
  expect(sent.filter((s) => s.path.endsWith('/cancel'))).toHaveLength(0)
  await button(page, 'Точно вернуть?').click()
  await expect(say(page)).toHaveText('Ключ снова на связке, и я не обиделась, ни капельки. Передумаешь, приходи!')
  await expect(posed(page)).toHaveAttribute('data-pose', 'wink')
  await expect(page.locator('.blink')).toHaveCSS('clip-path', 'inset(0px 0px 0px 50%)')      // the open eye still blinks
})

test('several keys: the nearest large, the others in a list', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе'), booked('b', 'arcana', '2027-01-15T21:00:00+03:00', '', 'pending', { kind: 'Расклад' })] })
  await expect(page.getByRole('heading', { name: 'Суббота, 9 января' })).toBeVisible()
  await shot(page, info, 'several')
  await button(page, 'пт, 15 января, 21:00 · Консультация').click()
  await expect(page.getByRole('heading', { name: 'Пятница, 15 января' })).toBeVisible()
  await button(page, 'Взять ещё один ключ').click()
  await button(page, 'Мои ключи').click()
  await expect(page.getByRole('heading', { name: 'Суббота, 9 января' })).toBeVisible()
})

test('a meeting is for friends: a guest is asked to sign in, a stranger how to ask', async ({ page }, info) => {
  await open(page)
  await button(page, 'Встреча').click()
  await expect(say(page)).toHaveText('Встречи для своих. Войди, и я тебя узнаю')
  await expect(page.getByRole('link', { name: 'Войти через Telegram' })).toHaveAttribute('href', /login\.heylark\.dev/)
  await shot(page, info, 'guest-meeting')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { tg: 777 })
  await button(page, 'Встреча').click()
  await expect(say(page)).toHaveText('Встречи для своих. Для этого нужен доступ друга, напиши Кай.')
  await expect(page.getByRole('link', { name: 'Войти через Telegram' })).toHaveCount(0)
  await shot(page, info, 'no-grant')
})

test('a day without hours: an empty palm; a declined request is said once', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001 })
  await january(page)
  await dayOf(page, 6, false).click()
  await expect(say(page)).toContainText('Тут окон нет')
  await expect(posed(page)).toHaveAttribute('data-pose', 'none')
  await shot(page, info, 'none')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { keys: ['old'], mine: [booked('old', 'arcana', '2027-01-08T21:00:00+03:00', '', 'declined')] })
  await expect(say(page)).toHaveText('В этот раз ключ не дала. Выбери другой день.')
  await expect(posed(page)).toHaveAttribute('data-pose', 'sorry')
})

test('a slot just taken and a lost network are said, the words stay', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001, rules: { 'POST /book': 409 } })
  await january(page)
  await dayOf(page, 9).click()
  await button(page, '15:00').click()
  await page.getByLabel('О чём встреча').fill('Прогулка')
  await button(page, 'Взять ключ').click()
  await expect(say(page)).toHaveText('Этот час увели прямо из-под носа! Выбери другой.')
  await shot(page, info, 'taken-409')
  await button(page, '17:00').click()
  await expect(page.getByLabel('О чём встреча')).toHaveValue('Прогулка')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { role: 'friend', tg: 555001, rules: { 'GET /slots': 500 } })
  await expect(say(page)).toContainText('Не достучалась')
  await expect(button(page, 'Попробовать ещё раз')).toBeVisible()
  await shot(page, info, 'offline')
})

test('the kinds offered are the ones switched on', async ({ page }) => {
  await open(page, { types: ['Консультация', '-Чистка', 'Созвон'] })
  await january(page)
  await dayOf(page, 8).click()
  await button(page, '21:00').click()
  await expect(page.getByRole('group', { name: 'Что за практика' }).getByRole('button')).toHaveText(['Консультация', 'Созвон'])
})

test('a sign-in that ran out: the key is shown, its actions ask to sign in', async ({ page }) => {
  await open(page, { keys: ['a'], mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе', 'confirmed', { can_change: false })] })
  await expect(page.getByRole('link', { name: 'Войти через Telegram' })).toBeVisible()
  await expect(button(page, 'Вернуть ключ')).toBeHidden()
  await expect(page.getByLabel(/можно поменять/)).toHaveAttribute('readonly', '')
})

test('a sign-in that runs out on an open page: the link to sign in appears at once', async ({ page }) => {
  const { db } = await open(page, { role: 'friend', tg: 555001, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')], rules: { 'POST /a/cancel': 401 } })
  db.out = true
  await button(page, 'Вернуть ключ').click()
  await button(page, 'Точно вернуть?').click()
  await expect(say(page)).toHaveText('Вход закончился. Войди ещё раз.')
  await expect(page.getByRole('link', { name: 'Войти через Telegram' })).toBeVisible()
  await expect(button(page, 'Вернуть ключ')).toBeHidden()
})

test('a move without a friend’s access can be left', async ({ page }) => {
  await open(page, { role: 'guest', tg: 555001, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')] })
  await button(page, 'Перенести').click()
  await expect(say(page)).toContainText('Встречи для своих')
  await button(page, 'Оставить как было').click()
  await expect(page.getByRole('heading', { name: 'Суббота, 9 января' })).toBeVisible()
})

const LONGEST = ['Ключи обронила, месяц видел, солнце скрало… Тут окон нет.', 'Встречи для своих. Для этого нужен доступ друга, напиши Кай.',
  'Не достучалась. Проверь сеть и попробуй ещё раз.', 'Ключ снова на связке. Передумаешь, приходи!', 'Где висит ключ, там Кай свободна. Выбирай день!',
  'В этот раз ключ не дала. Выбери другой день.', 'На сегодня хватит заявок. Загляни завтра.', 'В 18:30, хорошо! О чём будете говорить?',
  'Встречи для своих. Войди, и я тебя узнаю', 'Ключ отложила. Кай скажет «да», и он твой.', 'Воскресенье, 27 сентября. Во сколько?']

test('the bubble grows under its words: no line crosses the oval or leaves the screen', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001 })
  await page.evaluate(() => document.fonts.ready)
  const widths = info.project.name === 'phone' ? [360, 390] : [1360, 901]
  for (const width of widths) {
    await page.setViewportSize({ width, height: 800 })
    for (const phrase of LONGEST) {
      const bad = await page.evaluate((text) => {
        document.getElementById('says').textContent = text
        window.fitSay()
        const path = document.querySelector('#say path')
        const toPath = path.getScreenCTM().inverse()
        const range = document.createRange()
        range.selectNodeContents(document.getElementById('says'))
        const lines = [...range.getClientRects()]
        const crossing = lines.filter((r) => [[r.left, r.top + 4], [r.right, r.top + 4], [r.left, r.bottom - 4], [r.right, r.bottom - 4]]
          .some(([x, y]) => !path.isPointInFill(new DOMPoint(x, y).matrixTransform(toPath)))).length
        const box = document.getElementById('say').getBoundingClientRect()
        return { crossing, off: box.left < 0 || box.right > innerWidth }
      }, phrase)
      expect(bad, `${width}: ${phrase}`).toEqual({ crossing: 0, off: false })
    }
  }
})

test('the owner sees what a guest sees and one link to her module', async ({ page }) => {
  await open(page, { role: 'admin', tg: 111 })
  await expect(page.getByRole('link', { name: 'Заря в Nexus' })).toHaveAttribute('href', 'https://core.heylark.dev/nexus')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page)
  await expect(page.getByRole('link', { name: 'Заря в Nexus' })).toHaveCount(0)
})

test('only the owner is offered a meeting longer than four hours', async ({ page }) => {
  for (const [role, tg, long] of [['admin', 111, 1], ['friend', 555001, 0]]) {
    await open(page, { role, tg })
    await january(page)
    await dayOf(page, 9).click()
    await button(page, '15:00').click()
    await expect(button(page, '1 ч')).toBeVisible()
    await expect(button(page, '8 ч')).toHaveCount(long)
    await page.unrouteAll({ behavior: 'ignoreErrors' })
  }
})

test('nobody but the owner is shown the link to her module', async ({ page }) => {
  for (const [role, tg] of [['guest', null], ['guest', 555002], ['friend', 555001]]) {
    await open(page, { role, tg })
    await expect(page.locator('.name')).toBeVisible()
    await expect(page.locator('#panel')).toHaveAttribute('aria-busy', 'false')
    await expect(page.getByRole('link', { name: 'Заря в Nexus' })).toHaveCount(0)
    await page.unrouteAll()
  }
})

test('by keyboard alone, the focus stays where it was', async ({ page }) => {
  await open(page, { role: 'friend', tg: 555001 })
  await button(page, 'Следующий месяц').focus()
  await page.keyboard.press('Enter')
  await dayOf(page, 9).focus()
  await page.keyboard.press('Enter')
  await expect(dayOf(page, 9)).toBeFocused()
  await button(page, '15:00').focus()
  await page.keyboard.press('Space')
  await expect(button(page, '15:00')).toBeFocused()
})

test('every target is 44 px and nothing runs off the screen', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001 })
  await january(page)
  await dayOf(page, 9).click()
  await button(page, '15:00').click()
  const bad = await page.evaluate(() => [...document.querySelectorAll('#panel button, #panel a, #panel input')]
    .map((e) => [e.textContent || e.id, e.getBoundingClientRect()])
    .filter(([, r]) => r.width && (r.height < 43.5 || r.width < 38 || r.right > innerWidth + 0.5 || r.left < -0.5)).map(([n, r]) => `${n} ${r.width}x${r.height}`))
  expect(bad).toEqual([])
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth)).toBe(true)
})

test('she breathes, blinks and swings the keys; reduced motion stops all of it', async ({ page }, info) => {
  await open(page, { motion: true })
  const running = () => page.evaluate(() => document.getAnimations().map((a) => a.animationName).filter(Boolean))
  expect(await running()).toEqual(expect.arrayContaining(['br', 'sw', 'cr', 'tw']))
  if (process.env.SHOTS) {
    // the frames of the swing, the clock of every animation held still
    for (const [name, ms] of [['still', 0], ['swing', 2300]]) {
      await page.evaluate((t) => document.getAnimations().forEach((a) => { a.pause(); a.currentTime = t }), ms)
      const box = await page.locator('.body').boundingBox()
      await page.screenshot({ path: `${process.env.SHOTS}/${name}-${info.project.name}.png`, clip: { x: box.x + box.width * 0.2, y: box.y + box.height * 0.1, width: box.width * 0.6, height: box.height * 0.5 } })
    }
  }
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await expect.poll(running).toEqual([])
})

test('she blinks like a person: uneven pauses, a short shut, eyes open in between', async ({ page }) => {
  await page.clock.install({ time: NOW })
  await open(page, { motion: true })
  await page.evaluate(() => {
    window.shuts = []
    const lid = document.querySelector('.blink')
    let was = '0'
    new MutationObserver(() => { const is = lid.style.opacity; if (is !== was) shuts.push([is, Date.now()]); was = is }).observe(lid, { attributes: true })
  })
  await page.clock.install({ time: NOW })
  for (let i = 0; i < 60; i++) await page.clock.runFor(1000)
  await expect(page.locator('.blink')).toHaveCount(1)
  const { count, half } = await page.evaluate(() => ({ count: shuts.filter(([o]) => o === '1').length, half: document.querySelector('.half').style.opacity }))
  expect(count).toBeGreaterThan(5)
  expect(count).toBeLessThan(45)
  expect(['', '0', '1']).toContain(half)
})

test('she stands still with her hips in sight, whatever grows beside her', async ({ page }, info) => {
  const phone = info.project.name === 'phone'
  await open(page, { role: 'friend', tg: 555001 })
  const at = () => page.evaluate(() => {
    const b = document.querySelector('.body').getBoundingClientRect()
    return { top: Math.round(b.top), left: Math.round(b.left), hips: b.top + b.height * .8, feet: b.bottom, scrolled: window.scrollY }
  })
  for (const [width, height] of phone ? [[360, 640], [390, 844]] : [[1280, 640], [1440, 900], [2200, 1300]]) {
    await page.setViewportSize({ width, height })
    await page.reload()
    await expect(page.locator('#panel')).toHaveAttribute('aria-busy', 'false')
    const before = await at()
    const edge = phone ? await page.locator('.panel').evaluate((e) => e.getBoundingClientRect().top + window.scrollY) : height
    expect(before.hips).toBeLessThanOrEqual(edge + 2)                    // nothing covers her down to the hips
    expect(before.feet).toBeGreaterThanOrEqual(phone ? edge : height)    // and where the picture ends is never seen
    await january(page)
    await dayOf(page, 9).click()
    await button(page, '13:00').click()
    await page.evaluate(() => window.scrollTo(0, 99999))
    const after = await at()
    if (phone || height < 700) expect(after.scrolled).toBeGreaterThan(0)
    expect([after.top, after.left]).toEqual([before.top, before.left])
  }
})

test('the living sky lies over the still one, and only when it can be drawn', async ({ page }) => {
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await open(page, { sky: true })
  await expect(page.locator('.live-sky')).toHaveCount(2)
  const webgl = await page.evaluate(() => !!document.createElement('canvas').getContext('webgl'))
  await expect(page.locator('.live-sky').first()).toHaveCSS('opacity', webgl ? '1' : '0')
  await expect(page.locator('.s1')).toBeAttached()                       // the pictures stay under it
  expect(errors).toEqual([])
})

test('she comes alive on the graphics card and keeps her pictures without it', async ({ page }) => {
  test.skip(!existsSync(SKY), 'no built sky (npm run build)')
  await open(page, { role: 'friend', tg: 555001, motion: true, sky: true })
  const can = await page.evaluate(() => !!document.createElement('canvas').getContext('webgl2'))
  const picture = page.locator('.pose[data-pose=base] > img').first()
  if (can) {
    await expect(page.locator('#root')).toHaveClass(/alive/)
    await expect(picture).toHaveCSS('visibility', 'hidden')
  } else await expect(picture).toHaveCSS('visibility', 'visible')
  await open(page, { role: 'friend', tg: 555001, sky: true })
  await page.emulateMedia({ reducedMotion: 'reduce' })
  await page.reload()
  await expect(picture).toHaveCSS('visibility', 'visible')
  await expect(page.locator('canvas.her')).toHaveCount(0)
})

test('the page cannot be pulled past its edge; the crown glows in every pose', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001, motion: true })
  for (const el of ['html', 'body']) await expect(page.locator(el)).toHaveCSS('overscroll-behavior-y', 'none')
  await page.mouse.move(200, 300)
  await page.mouse.wheel(0, -900)
  expect(await page.evaluate(() => scrollY)).toBe(0)
  const spare = await page.evaluate(() => document.documentElement.scrollHeight - innerHeight)
  if (info.project.name === 'computer') expect(spare).toBeLessThanOrEqual(0)
  await expect(page.locator('.crown')).toHaveAttribute('src', /zarya-friend/)
  await open(page, { role: 'friend', tg: 555001, motion: true, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')] })
  await expect(page.locator('[data-pose=give]')).not.toHaveClass(/off/)
  await expect(page.locator('.crown')).toHaveAttribute('src', /zarya-give/)
  expect(await page.locator('.crown').evaluate((el) => !el.closest('[data-pose]'))).toBe(true)
})

// the page is looked at again: what happens when a tab comes back to the front
const lookAgain = (page) => page.evaluate(() => document.dispatchEvent(new Event('visibilitychange')))

test('what Kai decides shows up on the open page, without a reload', async ({ page }) => {
  const { db } = await open(page, { role: 'friend', tg: 555001, mine: [booked('a', 'arcana', '2027-01-09T15:00:00+03:00', '', 'pending', { kind: 'Расклад' })] })
  await expect(posed(page)).toHaveAttribute('data-pose', 'hush')
  db.mine[0].status = 'confirmed'
  await lookAgain(page)
  await expect(say(page)).toContainText('Держи ключ')
  await expect(posed(page)).toHaveAttribute('data-pose', 'give')
  // a page being typed in is left alone
  const topic = page.locator('#topic')
  await topic.fill('новые слова')
  db.mine[0].status = 'cancelled_by_owner'
  await lookAgain(page)
  await page.waitForTimeout(300)
  await expect(topic).toHaveValue('новые слова')
  await topic.blur()
  await expect(say(page)).toHaveText('Записала.')
  await lookAgain(page)
  await expect(say(page)).toContainText('Кай не сможет')
  await expect(posed(page)).toHaveAttribute('data-pose', 'sorry')
  await expect(page.locator('#topic')).toHaveCount(0)
})

test('by itself too: the page asks every 20 seconds while it holds a key', async ({ page }) => {
  test.setTimeout(45_000)
  const { db } = await open(page, { role: 'friend', tg: 555001, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')] })
  db.mine[0].status = 'cancelled_by_owner'
  await expect(say(page)).toContainText('Кай не сможет', { timeout: 25_000 })
})

test('a guest who comes back later is told that Kai called it off; a lost sign-in takes no key away', async ({ page }) => {
  await open(page, { keys: ['old'], mine: [booked('old', 'arcana', '2027-01-08T21:00:00+03:00', '', 'cancelled_by_owner')] })
  await expect(say(page)).toContainText('Кай не сможет в этот раз')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  const { db } = await open(page, { role: 'friend', tg: 555001, mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')] })
  db.out = true
  await lookAgain(page)
  await page.waitForTimeout(300)
  await expect(page.locator('#topic')).toHaveValue('Кофе')
})

test('deep in the night she is nearly asleep under a dark sky; the first choice wakes her and brings the day', async ({ page }) => {
  // her clock is the visitor's: the hour is counted in the browser's own time zone
  const zone = await page.evaluate(() => new Date('2026-12-25T00:00:00Z').getTimezoneOffset())
  const at = (hour) => new Date(Date.UTC(2026, 11, 25, hour, 30) + zone * 60e3)
  await open(page, { role: 'friend', tg: 555001, now: at(3) })
  await expect(posed(page)).toHaveAttribute('data-pose', 'night')
  await expect(say(page)).toContainText('Ночь на дворе')
  await expect(page.locator('#root')).toHaveClass(/pm/)
  await january(page)
  await expect(posed(page)).toHaveAttribute('data-pose', 'base')
  await expect(page.locator('#root')).toHaveClass(/am/)
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { role: 'friend', tg: 555001, now: at(3), mine: [booked('a', 'friends', '2027-01-09T15:00:00+03:00', 'Кофе')] })
  await expect(posed(page)).toHaveAttribute('data-pose', 'give')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { role: 'friend', tg: 555001, now: at(7) })
  await expect(posed(page)).toHaveAttribute('data-pose', 'friend')
})

test('banter is for a friend who comes for a meeting; in «Консультация» and with a stranger she is calm', async ({ page }) => {
  const later = (days, hour = 15) => new Date(Date.parse('2026-12-25T00:00:00+03:00') + days * 864e5 + hour * 3600e3)
  const back = async (now) => { await page.clock.setFixedTime(now); await page.reload(); await expect(page.locator('#panel')).toHaveAttribute('aria-busy', 'false') }
  await open(page, { role: 'friend', tg: 555001 })
  await expect(say(page)).toHaveText('Где висит ключ, там Кай свободна. Выбирай день!')
  await back(later(2))
  await expect(say(page)).toContainText('Опять ты?')
  await button(page, 'Консультация').click()
  await expect(say(page)).toHaveText('А, ты по делу… Выбирай вечер, я спрошу Кай.')
  await back(later(40))
  await expect(say(page)).toContainText('Кай про тебя не спрашивала')
  for (const [day, words] of [[41, 'Ночь на дворе'], [42, 'Ночь на дворе'], [43, 'Третью ночь подряд']]) {
    await back(later(day, 3))
    await expect(say(page)).toContainText(words)
  }
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page, { now: later(44) })
  await expect(say(page)).toHaveText('А, ты по делу… Выбирай вечер, я спрошу Кай.')
})

test('the third look at one day is noticed; one key back and another taken too', async ({ page }) => {
  await open(page, { role: 'friend', tg: 555001 })
  await january(page)
  for (const d of [9, 14, 9, 14, 9]) await dayOf(page, d).click()
  await expect(say(page)).toContainText('Третий раз смотришь')
})

test('a friend is met with a toss of the keys until the first choice; a stranger is not', async ({ page }) => {
  await open(page, { role: 'friend', tg: 555001, motion: true })
  await expect(posed(page)).toHaveAttribute('data-pose', 'friend')
  expect(await page.locator('.bunch').evaluate((el) => el.getAnimations({ subtree: true }).map((a) => a.animationName).sort())).toEqual(['fly', 'lie', 'toss'])
  expect(await page.locator('.hand').evaluate((el) => el.getAnimations().map((a) => a.animationName))).toEqual(['fingers'])
  await button(page, 'Консультация').click()
  await expect(posed(page)).toHaveAttribute('data-pose', 'base')
  await button(page, 'Встреча').click()
  await expect(posed(page)).toHaveAttribute('data-pose', 'friend')
  await january(page)
  await expect(posed(page)).toHaveAttribute('data-pose', 'base')
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await open(page)
  await expect(posed(page)).toHaveAttribute('data-pose', 'base')
})

test('an empty field is asked for by Zarya, not by the browser', async ({ page }, info) => {
  const { sent } = await open(page, { role: 'friend', tg: 555001 })
  await january(page)
  await dayOf(page, 9).click()
  await page.getByRole('group', { name: 'Время' }).getByRole('button').first().click()
  await button(page, 'Взять ключ').click()
  await expect(say(page)).toHaveText('А о чём встреча-то? Напиши хоть пару слов, мне же Кай докладывать.')
  const topic = page.getByLabel('О чём встреча')
  await expect(topic).toBeFocused()
  await expect(topic).toHaveAttribute('aria-invalid', 'true')
  await shot(page, info, 'asked')
  await topic.fill('Кофе')
  await expect(topic).not.toHaveAttribute('aria-invalid', 'true')
  expect(sent).toHaveLength(0)
  await button(page, 'Взять ключ').click()
  await expect.poll(() => sent.length).toBe(1)
  await page.unrouteAll({ behavior: 'ignoreErrors' })
  await page.evaluate(() => localStorage.clear())
  await open(page)
  await january(page)
  await dayOf(page, 8).click()
  await button(page, '21:00').click()
  await button(page, 'У меня нет Telegram').click()
  await button(page, 'Попросить ключ').click()
  await expect(say(page)).toHaveText('А как тебя представить? Без имени ключ не отложу.')
  await page.getByLabel('Как тебя зовут').fill('Тучка')
  await button(page, 'Попросить ключ').click()
  await expect(say(page)).toHaveText('И куда Кай тебе ответит? Оставь телефон или почту.')
  await page.getByLabel('Куда ответить: телефон или почта').fill('@tuchka_example')
  await button(page, 'Попросить ключ').click()
  await expect(say(page)).toHaveText('А с чем идёшь-то? Напиши хоть пару слов, мне же Кай докладывать.')
  await expect(page.getByLabel('С чем идёшь')).toBeFocused()
})

test('a guest who signs in types nothing and finds the hour they chose', async ({ page }) => {
  await open(page)
  await page.route('https://login.heylark.dev/**', (r) => r.fulfill({ contentType: 'text/html', body: 'вход' }))
  await january(page)
  await dayOf(page, 8).click()
  await button(page, '21:00').click()
  await page.getByRole('link', { name: 'Войти через Telegram' }).click()
  await expect(page).toHaveURL(/login\.heylark\.dev/)
  const { sent } = await open(page, { tg: 555003 })
  await expect(say(page)).toHaveText('В 21:00. Сначала консультация: без диагностики Кай ни за что не берётся. С чем идёшь?')
  await expect(page.getByLabel('Как тебя зовут')).toHaveCount(0)
  await page.getByLabel('С чем идёшь').fill('вопрос')
  await button(page, 'Попросить ключ').click()
  await expect.poll(() => sent.length).toBe(1)
  expect(sent[0].body.start).toBe(new Date('2027-01-08T21:00:00+03:00').toISOString())
})

test('one she knows is greeted by name', async ({ page }, info) => {
  await open(page, { role: 'friend', tg: 555001, name: 'Рыжик' })
  await expect(say(page)).toHaveText('Рыжик, привет! Где висит ключ, там Кай свободна. Выбирай день!')
  await shot(page, info, 'named')
  await button(page, 'Консультация').click()
  await expect(say(page)).toHaveText('Рыжик, ты по делу… Выбирай вечер, я спрошу Кай.')
  await button(page, 'Встреча').click()
  await january(page)
  await dayOf(page, 9).click()
  await page.getByRole('group', { name: 'Время' }).getByRole('button').first().click()
  await page.getByLabel('О чём встреча').fill('Кофе')
  await button(page, 'Взять ключ').click()
  await expect(say(page)).toHaveText('Держи ключ, Рыжик! За день напомню, а потеряешь, так это уже не мой департамент.')
})
