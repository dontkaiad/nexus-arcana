// «Записать расход?» after «done» (#657): the question, its two answers, «Отменить» and the cross fit a 360 px phone.
import { expect, test } from '@playwright/test'
import { makeData, mockApi } from './mock.mjs'

const open = async (page, amount) => {
  await page.clock.setFixedTime(new Date('2026-12-23T18:00:00+03:00'))       // the plan of the day is another one from midnight till four
  const api = await mockApi(page, makeData())
  const sent = []
  await page.route('**/api/tasks/1/done', (route) => route.fulfill({ json: {
    ok: true, undo: 'token-of-the-done', ask_expense: { amount, cycle: 'once', task_id: '1' } } }))
  await page.route('**/api/tasks/1/expense', (route) => {
    const body = JSON.parse(route.request().postData())
    sent.push(body)
    return route.fulfill({ json: { ok: true, expense: body.write ? { amount, description: 'оплата' } : null } })
  })
  await page.goto('/nexus')
  await page.locator('.plan').getByText('Поменять воду').locator('xpath=ancestor::*[.//*[contains(@class,"ck")]][1]').locator('.ck').click()
  return { ...api, sent, toast: page.locator('.toast') }
}

// inside the screen, big enough for a finger, and nothing lies over its middle
const reachable = (button) => button.evaluate((el) => {
  const r = el.getBoundingClientRect()
  const at = document.elementFromPoint(r.x + r.width / 2, r.y + r.height / 2)
  return r.left >= 0 && r.right <= window.innerWidth && r.bottom <= window.innerHeight && r.width >= 40 && r.height >= 40 && el.contains(at)
})

for (const amount of [500, 123456.5]) {
  test(`the question about ${amount} fits and all four buttons can be pressed`, async ({ page }) => {
    const { toast, sent } = await open(page, amount)
    await expect(toast).toContainText('Записать расход')
    await page.screenshot({ path: `test-results/expense-${amount}-${test.info().project.name}.png` })
    const buttons = toast.getByRole('button')
    await expect(buttons).toHaveCount(4)
    for (const name of ['Да', 'Нет', 'Отменить', 'Закрыть']) {
      const button = toast.getByRole('button', { name, exact: true })
      expect(await reachable(button), name).toBe(true)
    }
    const text = await toast.locator('span').first().boundingBox()
    expect(text.width, 'the question is not squeezed into a column').toBeGreaterThan(150)
    await page.waitForTimeout(6500)                  // it waits for an answer, unlike a plain notice
    await toast.getByRole('button', { name: 'Да', exact: true }).click()
    await expect(toast).toContainText('записан')
    expect(sent).toEqual([{ cycle: 'once', write: true }])
  })
}
