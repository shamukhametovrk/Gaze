import { createRequire } from 'node:module'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join, resolve } from 'node:path'

// Install Playwright outside the repository and point PLAYWRIGHT_PATH at its package.
const require = createRequire(import.meta.url)
const { chromium } = require(process.env.PLAYWRIGHT_PATH
  ? resolve(process.env.PLAYWRIGHT_PATH) : 'playwright')
const password = process.env.INITIAL_PASSWORD
if (!password) throw new Error('Set INITIAL_PASSWORD before running.')
const baseURL = process.env.GAZE_URL || 'http://127.0.0.1:19800'
if (!['127.0.0.1','localhost','[::1]'].includes(new URL(baseURL).hostname))
  throw new Error('Use an isolated local benchmark server.')
const profile = await mkdtemp(join(tmpdir(), 'gaze-browser-perf-'))
let context
const samples = { yesterday: [], history: [], historyFromNavigation: [] }
const historyRequest = url => /^\/api(?:\/v1)?\/activity-intervals$/.test(new URL(url).pathname)

try {
  context = await chromium.launchPersistentContext(profile, {
    headless: true, timezoneId: 'UTC', locale: 'ru-RU',
    viewport: { width: 1440, height: 900 },
  })
  const page = context.pages()[0] || await context.newPage()
  page.setDefaultTimeout(120000)
  await page.goto(baseURL, { waitUntil: 'domcontentloaded' })
  await page.locator('#login-password').fill(password)
  await page.getByRole('button', { name: 'Войти в Gaze' }).click()
  await page.locator('.myday .daybar').first().waitFor()

  // Capture the actual click in the browser clock, excluding Playwright actionability waits.
  async function markClick(locator, name) {
    await locator.evaluate((el, key) => {
      el.addEventListener('click', () => { window.__gazePerfMarks ??= {}; window.__gazePerfMarks[key] = performance.now() }, { once: true, capture: true })
    }, name)
  }
  async function renderedElapsed(start, selector) {
    return page.evaluate(async ({start, selector}) => {
      const began = performance.now()
      while (!document.querySelector(selector)) {
        if (performance.now()-began>120000) throw Error('Result timeout')
        await new Promise(resolve=>requestAnimationFrame(resolve))
      }
      await new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))
      return +(performance.now() - window.__gazePerfMarks[start]).toFixed(1)
    }, {start,selector})
  }
  async function daySettled() {
    await page.waitForFunction(() => {
      const el = document.querySelector('.myday')
      return el && (el.querySelector('.daymetrics, [role="alert"]') ||
        el.textContent.includes('За этот день нет активности'))
    })
  }
  await daySettled()
  for (let i = 0; i < 5; i++) {
    if (i) {
      await page.getByRole('button', { name: 'Мой день', exact: true }).click()
      await daySettled()
    }
    const previous = page.getByRole('button', { name: 'Вчера', exact: true })
    await markClick(previous, 'day')
    const date = await page.locator('.myday input[type=date]').inputValue()
    const yesterday = new Date(Date.parse(date + 'T00:00:00Z') - 86400000).toISOString().slice(0, 10)
    const responsePromise = page.waitForResponse(r => {
      if (!historyRequest(r.url())) return false
      return new URL(r.url()).searchParams.get('from')?.startsWith(yesterday)
    })
    await previous.click()
    const response = await responsePromise
    if (!response.ok()) throw new Error('Yesterday request failed: ' + response.status())
    await response.finished()
    // Day loads all pages before mounting the totals.
    samples.yesterday.push(await renderedElapsed('day', '.myday .daymetrics'))

    const history = page.getByRole('button', { name: 'История', exact: true })
    await markClick(history, 'navigation')
    await history.click()
    const search = page.getByRole('button', { name: 'Показать историю' })
    await search.waitFor()
    const from = await page.locator('#date-from').inputValue()
    const to = await page.locator('#date-to').inputValue()
    if (!from || !to) throw new Error('History date range missing')
    await markClick(search, 'history')
    const historyResponse = page.waitForResponse(r => historyRequest(r.url()))
    await search.click()
    const result = await historyResponse
    if (!result.ok()) throw new Error('History request failed: ' + result.status())
    await result.finished()
    const historyMs = await renderedElapsed('history', '.activity-table tbody tr')
    // Both timings end at the same rendered page.
    const navigationMs = await page.evaluate(() => +(performance.now() - window.__gazePerfMarks.navigation).toFixed(1))
    if (await page.locator('.activity-table tbody tr').count() !== 100) {
      throw new Error('Expected 100 history rows')
    }
    samples.history.push(historyMs)
    samples.historyFromNavigation.push(navigationMs)
    console.log(JSON.stringify({ run: i + 1, yesterdayMs: samples.yesterday[i], historyMs, historyFromNavigationMs: navigationMs }))
  }
  for (const [name, values] of Object.entries(samples)) {
    const sorted = [...values].sort((a, b) => a - b)
    console.log(JSON.stringify({ metric: name, unit: 'ms', samples: values, min: sorted[0], median: sorted[2], p50: sorted[2], p95: sorted[4], p99: sorted[4], max: sorted[4] }))
  }
  // Release the web session created by this run.
  const cleanup = await page.request.delete(baseURL + '/api/auth/sessions/current')
  if (cleanup.status() === 404) await page.request.delete(baseURL + '/api/v1/auth/sessions/current')
} finally {
  if (context) await context.close()
  await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
}
