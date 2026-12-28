// Notifications of the computer: the real worker (public/sw.js) in a real browser; only the push service and the server are stand-ins.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

// the headless shell of CI has no notifications: the whole Chromium has them
if (process.env.CI) test.use({ channel: 'chromium' })
test.beforeEach(() => test.skip(test.info().project.name === 'phone', 'the phone keeps Telegram'))

// `page.route` does not see the worker's own requests: the context does
const open = async (page, context, { allowed = true, path = '/nexus' } = {}) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))       // the plan of the day is another one from midnight till four
  if (allowed) await context.grantPermissions(['notifications'])
  const calls = []
  let status = 200
  await context.route('**/api/push/{shown,seen,act}', (route) => {
    calls.push([route.request().url().split('/').pop(), route.request().postDataJSON()])
    return route.fulfill({ status, json: { ok: true } })
  })
  await page.addInitScript(() => {
    const sub = { endpoint: 'https://fcm.googleapis.com/fcm/send/made-up', options: {}, unsubscribe: async () => true, toJSON: () => ({ endpoint: 'https://fcm.googleapis.com/fcm/send/made-up', keys: { p256dh: 'p', auth: 'a' } }) }
    PushManager.prototype.subscribe = async () => sub
    PushManager.prototype.getSubscription = async () => null
  })
  const api = await mockApi(page, makeData(), {}, { desk: true })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(path)
  await expect(page.locator('.plan')).toBeVisible()
  return { ...api, calls, errors, fail: () => { status = 500 } }
}
const worker = async (context) => context.serviceWorkers()[0] || context.waitForEvent('serviceworker')
const push = async (context, data) => {
  const w = await worker(context)
  await w.evaluate((d) => { self.dispatchEvent(new PushEvent('push', { data: JSON.stringify(d) })) }, { card: 'a1b2c3d4e5f6', asked: false, body: 'Напоминание', ...data })
  await expect.poll(() => shown(context)).toContain(data.title)
}
const shown = async (context) => (await worker(context)).evaluate(async () => (await self.registration.getNotifications()).map((n) => n.title))
const press = async (context, action = '') => (await worker(context)).evaluate(async (a) => {
  const [notification] = await self.registration.getNotifications()
  self.dispatchEvent(new NotificationEvent('notificationclick', { notification, action: a }))
}, action)

test('a press on the notification opens the card in the tab that is already there', async ({ page, context }) => {
  const api = await open(page, context)
  await push(context, { id: '2', title: 'Собрать статью' })
  await expect.poll(() => api.calls).toEqual([['shown', { id: '2', card: 'a1b2c3d4e5f6' }]])
  await press(context)
  await expect(page.locator('.panel h2')).toHaveText('Собрать статью')
  await expect.poll(() => api.calls.map((c) => c[0])).toEqual(['shown', 'seen'])
  expect(context.pages()).toHaveLength(1)
  expect(await shown(context)).toEqual([])
  expect(api.errors).toEqual([])
})

test('the section under the card stays; a thing outside today is asked for', async ({ page, context }) => {
  const api = await open(page, context)
  await page.locator('.rail').getByRole('button', { name: /Память/ }).click()
  await push(context, { id: '77', title: 'Давнее дело' })
  await press(context)
  await expect(page.locator('.sheet .task-card')).toBeVisible()
  await expect(page.locator('.section-card h2').first()).toHaveText('Память')
  expect(api.errors).toEqual([])
})

test('a button in the notification moves nothing on the page, only the plan is read again', async ({ page, context }) => {
  const api = await open(page, context)
  await push(context, { id: '2', title: 'Собрать статью' })
  const read = page.waitForRequest((r) => r.url().includes('/api/day'))
  await press(context, 'hour')
  await read
  expect(api.calls.at(-1)).toEqual(['act', { id: '2', act: 'hour' }])
  await expect(page.locator('.task-card')).toHaveCount(0)
})

test('a press that was not saved brings the notification back', async ({ page, context }) => {
  const api = await open(page, context)
  await push(context, { id: '2', title: 'Собрать статью' })
  api.fail()
  await press(context, 'done')
  await expect.poll(async () => (await worker(context)).evaluate(async () => (await self.registration.getNotifications())[0]?.body)).toMatch(/Не сохранилось/)
})

test('an unfinished subtask is not lost: the other card waits', async ({ page, context }) => {
  await open(page, context)
  await page.locator('.plan .dr', { hasText: 'Созвон по проекту' }).first().locator('.grow').click()
  const input = page.getByRole('textbox', { name: 'Добавить подзадачу' })
  await input.fill('спросить про')
  await push(context, { id: '2', title: 'Собрать статью' })
  await press(context)
  await expect(page.locator('.toast')).toContainText('Собрать статью')
  await expect(input).toHaveValue('спросить про')
  await page.locator('.toast').getByRole('button', { name: 'Открыть' }).click()
  await expect(page.locator('.panel h2')).toHaveText('Собрать статью')
})

test('a new line half written on top stays when a card opens', async ({ page, context }) => {
  await open(page, context)
  await page.locator('.line input').fill('купить ёлку')
  await push(context, { id: '2', title: 'Собрать статью' })
  await press(context)
  await expect(page.locator('.panel h2')).toHaveText('Собрать статью')
  await expect(page.locator('.line input')).toHaveValue('купить ёлку')
})

test('opened by a notification with no tab: the card is there, the address is clean', async ({ page, context }) => {
  await open(page, context, { path: '/nexus?task=2' })
  await expect(page.locator('.panel h2')).toHaveText('Собрать статью')
  await expect(page).toHaveURL(/\/nexus$/)
})

test('ticked on the page, the notification leaves', async ({ page, context }) => {
  await open(page, context)
  await push(context, { id: '2', title: 'Собрать статью' })
  await page.locator('.plan .dr', { hasText: 'Собрать статью' }).first().locator('.ck').click()
  await expect.poll(() => shown(context)).toEqual([])
})

test('the offer: «Не надо» hides it for good and leaves a way back in the menu', async ({ page, context }) => {
  await page.addInitScript(() => { Object.defineProperty(Notification, 'permission', { get: () => 'default' }); Notification.requestPermission = async () => 'denied' })
  await open(page, context, { allowed: false })
  await expect(page.locator('.waiting')).toContainText('Показывать напоминания на этом компьютере?')
  await page.locator('.waiting').getByRole('button', { name: 'Не надо' }).click()
  await expect(page.locator('.waiting')).not.toContainText('на этом компьютере')
  await page.reload()
  await page.locator('.rail').getByRole('button', { name: 'Включить уведомления' }).click()
  await expect(page.locator('.toast')).toContainText('Chrome не разрешил')
})
