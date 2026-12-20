import { createRequire } from 'node:module'
import { resolve } from 'node:path'
import { randomUUID } from 'node:crypto'

const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_PATH ? resolve(process.env.PLAYWRIGHT_PATH) : 'playwright')
const password = process.env.INITIAL_PASSWORD
const url = 'http://127.0.0.1:19800'
if (!password) throw Error('INITIAL_PASSWORD is required')

for (const channel of ['chrome', 'msedge']) {
  const browser = await chromium.launch({ channel, headless: true })
  try {
    const page = await browser.newPage({ locale: 'ru-RU' })
    page.setDefaultTimeout(30000)
    await page.goto(url)
    await page.locator('#login-password').fill(password)
    await page.getByRole('button', { name: 'Войти в Gaze' }).click()
    await page.getByRole('button', { name: 'История', exact: true }).waitFor()
    const login = await page.request.post(url + '/api/auth/sessions', {
      data: { password, client_type: 'windows_agent', collector_id: randomUUID() },
    })
    if (!login.ok()) throw Error('Collector login failed')
    await page.getByRole('button', { name: 'История', exact: true }).click()
    await page.locator('#collector-filter option').nth(1).waitFor({ state: 'attached' })
    await page.locator('#source-filter').selectOption('windows_agent')
    await page.getByRole('button', { name: 'Показать историю' }).click()
    await page.locator('.activity-table tbody tr').first().waitFor()
    await page.getByRole('button', { name: 'Устройства', exact: true }).click()
    await page.getByRole('button', { name: 'Переименовать' }).first().waitFor()
    const collectorName = `Browser smoke ${channel} ${randomUUID().slice(0, 8)}`
    page.once('dialog', dialog => dialog.accept(collectorName))
    await page.getByRole('button', { name: 'Переименовать' }).first().click()
    await page.getByText(collectorName, { exact: true }).waitFor()
    await page.getByRole('button', { name: 'Безопасность', exact: true }).click()
    const next = password + '-changed'
    await page.locator('#current').fill(password)
    await page.locator('#new').fill(next)
    await page.locator('#confirm').fill(next)
    await page.getByRole('button', { name: 'Продолжить' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Нет', exact: true }).click()
    await page.getByText('Пароль успешно изменён').waitFor()
    await page.getByRole('button', { name: 'Выйти', exact: true }).click()
    await page.locator('#login-password').fill(next)
    await page.getByRole('button', { name: 'Войти в Gaze' }).click()
    await page.getByRole('button', { name: 'Безопасность', exact: true }).click()
    await page.locator('#current').fill(next)
    await page.locator('#new').fill(password)
    await page.locator('#confirm').fill(password)
    await page.getByRole('button', { name: 'Продолжить' }).click()
    await page.getByRole('dialog').getByRole('button', { name: 'Да', exact: true }).click()
    await page.locator('#login-password').waitFor()
    await page.locator('#login-password').fill(next)
    await page.getByRole('button', { name: 'Войти в Gaze' }).click()
    await page.getByText('Неверный пароль.', { exact: false }).waitFor()
    await page.locator('#login-password').fill(password)
    await page.getByRole('button', { name: 'Войти в Gaze' }).click()
    await page.getByRole('button', { name: 'EN', exact: true }).click()
    await page.getByRole('button', { name: 'Security', exact: true }).click()
    await page.getByRole('button', { name: 'RU', exact: true }).click()
    await page.getByRole('button', { name: 'Выйти', exact: true }).click()
    console.log(JSON.stringify({ channel, version: browser.version(), result: 'passed' }))
  } finally {
    await browser.close()
  }
}
