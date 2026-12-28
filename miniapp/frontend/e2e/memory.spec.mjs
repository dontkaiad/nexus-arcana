// Memory: a press is seen at once, a refused one comes back, a search can be marked «не то» (#491, part 3).
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const fact = { id: '91', text: 'Тучка любит коробки', category: null, is_current: true }

const open = async (page, rules) => {
  const data = makeData()
  data.memory = { items: [fact], categories: [], trace: 7 }
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))
  const api = await mockApi(page, data, rules)
  const errors = []
  page.on('pageerror', (e) => errors.push(e.message))
  await page.goto('/nexus')
  await expect(page.locator('.plan')).toBeVisible()
  const phone = test.info().project.name === 'phone'
  if (phone) await page.locator('.app-nav').getByText('Мозг').click()
  await page.locator(phone ? '.tile' : '.rail button', { hasText: 'Память' }).click()
  if (phone) await page.getByRole('button', { name: 'Поиск по памяти' }).click()   // the field is behind the lens
  await page.getByPlaceholder('Поиск по памяти').fill('коробки')
  await expect(page.getByText(fact.text)).toBeVisible()
  return { ...api, errors }
}
const sent = (api, path) => api.calls.filter((c) => c.path === path)

test('a refused «неактуально»: the fact comes back and can be sent again', async ({ page }) => {
  const api = await open(page, { 'PATCH /api/memory/91': { status: 500, delay: 600 } })
  await page.locator('.lucide-eye-off').last().click()
  await expect(page.locator('.savemark')).toContainText('сохраняется')
  await expect(page.locator('.savemark')).toContainText('не сохранилось', { timeout: 9000 })
  await expect(page.locator('.savemark').getByRole('button', { name: 'повторить' })).toBeVisible()
  await expect(page.getByText('(неактуально)')).toHaveCount(0)
  expect(api.errors).toEqual([])
})

test('«не то» under a search sends the question once', async ({ page }) => {
  const api = await open(page, {})
  await page.getByText('не то', { exact: true }).click()
  await expect(page.getByText('Записал: не то')).toBeVisible()
  await page.getByText('Записал: не то').click()
  expect(sent(api, '/api/memory/miss')).toHaveLength(1)
  const searches = sent(api, '/api/memory').length
  await page.waitForTimeout(1500)
  expect(sent(api, '/api/memory')).toHaveLength(searches)       // no second search
  await expect(page.getByText('Записал: не то')).toBeVisible()
  expect(api.errors).toEqual([])
})
