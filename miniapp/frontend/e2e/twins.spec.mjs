import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

test.describe.configure({ timeout: 90_000 })
// WebGL without a graphics card: slow, but the same drawing
test.use({ launchOptions: { args: ['--use-gl=angle', '--use-angle=swiftshader', '--enable-unsafe-swiftshader'] } })
const phone = () => test.info().project.name === 'phone'
const says = (page) => page.locator('.twin-says')
const open = async (page, path = '/nexus') => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))       // the plan of the day is another one from midnight till four
  const api = await mockApi(page, makeData(), {}, { twins: true })
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto(path)
  await expect(page.locator('html')).toHaveClass(/with-twins/, { timeout: 40_000 })
  return { ...api, errors }
}

test('Nexus answers a tick, a section and a poke; the page keeps its place beside him', async ({ page }) => {
  const api = await open(page)
  await page.locator('.plan .dr', { hasText: 'Поменять воду' }).first().locator('.ck').click()
  await expect(says(page)).toHaveClass(/on/)
  await expect(says(page)).toHaveText(/Развязал|одним меньше|красота|Есть/)
  // the first «done» of the day brings the golden card
  const gold = page.locator('.streak-veil')
  await expect(gold).toBeVisible()
  await page.keyboard.press('Escape')
  if (await gold.isVisible()) await gold.click({ position: { x: 6, y: 6 } })
  await expect(gold).toHaveCount(0)
  const him = await page.locator('.twin-poke').boundingBox()
  await page.locator('.twin-poke').click({ position: { x: him.width / 2, y: him.height * .12 }, timeout: 15_000 })
  await expect(says(page)).not.toHaveText(/Развязал|одним меньше|Во, красота|Есть!/)
  // nothing of the page lies under the figure on the computer
  if (!phone()) {
    const column = await page.evaluate(() => parseFloat(getComputedStyle(document.documentElement).getPropertyValue('--twin')))
    const card = await page.locator('.desk .topline').boundingBox()
    expect(card.x).toBeGreaterThanOrEqual(column)
    await page.locator('.rail').getByRole('button', { name: /Коты/ }).click()
    await expect(says(page)).toHaveText(/ошки|поглажу/)
  }
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true)
  expect(api.errors).toEqual([])
})

test('a press on the sun hands the day over to Arcana', async ({ page }) => {
  const api = await open(page)
  await page.waitForTimeout(1500)
  await page.locator('.sky-orb').click({ timeout: 20_000 })
  await expect(page.locator('.app-shell-root')).toHaveClass(/night/, { timeout: 20_000 })
  await expect(page.locator('.twin-poke')).toHaveAttribute('aria-label', 'Аркана')
  await expect(page.locator('.app-header h1')).toContainText('Arcana')
  expect(api.errors).toEqual([])
})

test('«back» of the browser changes the side at once, and the right one of the two stands there', async ({ page }) => {
  await open(page)
  const seen = (n) => page.locator('.twins canvas').nth(n).evaluate((el) => +getComputedStyle(el).opacity)
  await expect.poll(() => seen(0), { timeout: 30_000 }).toBeGreaterThan(.5)
  await page.locator('.sky-orb').click({ force: true })
  await expect(page).toHaveURL(/\/arcana$/, { timeout: 30_000 })
  await expect.poll(async () => [await seen(0) < .1, await seen(1) > .5], { timeout: 30_000 }).toEqual([true, true])
  await page.goBack()
  await expect(page).toHaveURL(/\/nexus$/)
  await expect.poll(async () => [await seen(0) > .5, await seen(1) < .1], { timeout: 30_000 }).toEqual([true, true])
  await page.goForward()
  await expect.poll(async () => [await seen(0) < .1, await seen(1) > .5], { timeout: 30_000 }).toEqual([true, true])
})
