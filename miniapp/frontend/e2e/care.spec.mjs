// The steps of a module in its section (ADR-0063): invented routines only.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const step = (id, title, done = false, situational = false) => ({ id, title, done, situational })
const item = (id, title, part, steps) => ({ id: `routine-${id}`, kind: 'steps', title, part, time: null, steps, actions: ['done', 'undo'], link: '/atelier.html#/' })
const care = (extra = {}) => ({ day: '2026-12-23', part: 'evening', modules: [{
  module: 'atelier', title: 'Уход', link_title: 'Ателье', url: '/atelier.html', available: true, generated_at: '2026-12-23T14:00:00+00:00',
  items: [
    item(1, 'Утреннее умывание', 'morning', [step('1', 'Умыться', true), step('2', 'Крем', true)]),
    item(2, 'Перед сном', 'evening', [step('1', 'Снять макияж', true), step('2', 'Умыться'), step('3', 'Крем'), step('4', 'Крем для рук, если сохнут', false, true)]),
    item(3, 'Маска', 'any', [step('1', 'Маска для волос')]),
  ], ...extra }] })

const open = async (page, extra, rules) => {
  await page.clock.setFixedTime(new Date('2026-12-23T19:00:00+03:00'))
  const data = { ...makeData(), modules: care(extra) }
  const api = await mockApi(page, data, rules)
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  await expect(page.locator('.module-steps')).toHaveCount(0)       // the day itself is free of it
  if (page.viewportSize().width >= 1100) await page.locator('.rail').getByRole('button', { name: 'Ателье' }).click()
  else {
    await page.locator('.app-nav button').nth(1).click()
    await page.getByRole('button', { name: /Ателье/ }).click()
  }
  await expect(page.locator('.module-steps')).toBeVisible()
  return api
}
const card = (page) => page.locator('.module-steps')

test('the part of the day that is now is open, a tick is sent and taken back', async ({ page }, info) => {
  const api = await open(page)
  await expect(card(page).getByRole('button', { name: 'Утро · готово' })).toHaveAttribute('aria-expanded', 'false')
  await expect(card(page).getByRole('button', { name: 'Вечер · 1 из 3' })).toHaveAttribute('aria-expanded', 'true')
  await expect(card(page).getByRole('button', { name: 'По графику · 0 из 1' })).toBeVisible()
  if (process.env.SHOTS) {
    await card(page).scrollIntoViewIfNeeded()
    await page.screenshot({ path: `${process.env.SHOTS}/today-care-${info.project.name}.png` })
  }
  const box = card(page).getByRole('button', { name: 'Крем', exact: true }).first()
  await box.click()
  await expect(card(page).getByRole('button', { name: 'Вечер · 2 из 3' })).toBeVisible()
  await page.waitForTimeout(600)
  await box.click()
  await expect(card(page).getByRole('button', { name: 'Вечер · 1 из 3' })).toBeVisible()
  await expect.poll(() => api.calls.map((c) => c.body.action)).toEqual(['done', 'undo'])
})

test('a silent module keeps the last steps and the tick waits', async ({ page }) => {
  await open(page, { available: false }, { 'POST /api/today/modules': { status: 424 } })
  await expect(card(page)).toContainText('Ателье не отвечает, это на 17:00')
  await card(page).getByRole('button', { name: 'Крем', exact: true }).first().click()
  await expect(card(page).getByRole('button', { name: 'Вечер · 2 из 3' })).toBeVisible()
  await expect(page.getByRole('button', { name: /Не отправлено|1/ }).first()).toBeVisible()
})

test('the menu says what of the care still hangs, and a tick takes one off', async ({ page }) => {
  await open(page)
  const wide = page.viewportSize().width >= 1100
  if (!wide) { await page.goBack() }
  const place = page.locator(wide ? '.rail button' : '.tile', { hasText: 'Ателье' })
  await expect(place).toContainText('вечер 2, график 1')
  if (!wide) return
  await expect(place.locator('small')).toHaveText('3')
  await card(page).getByRole('button', { name: 'Крем', exact: true }).first().click()
  await expect(place).toContainText('вечер 1, график 1')
  await expect(place.locator('small')).toHaveText('2')
})
