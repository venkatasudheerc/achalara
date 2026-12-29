import type { Route } from '@playwright/test'
import type { RsEconomy } from '../src/api/types'
import { test, expect, signedIn, type Api } from './api'

// Everything here is invented: figures, days and scores.

/** The rest of Research is not under test: its cards answer "unavailable", which the page shows calmly. */
function restUnavailable(api: Api) {
  for (const path of ['this-week', 'this-month', 'outlook', 'indices', 'index-contributors', 'sectors', 'top-performers']) {
    api.on(`GET /api/v1/research/${path}`, async (route: Route) => {
      await route.fulfill({ status: 503, json: { detail: 'Market data could not be read.' } })
    })
  }
}

const indicator = (name: string, describes: string, value: number, signal: number, plus: number, minus: number) => ({
  indicator: name, describes, value, unit: 'pct', observed: '2026-11-01', how: `${describes}, invented`,
  signal, rule: `+1 at or above ${plus}; -1 at or below ${minus}; else 0`, plus_at: plus, minus_at: minus, up: true,
  history: [
    { day: '2026-10-31', value: value - 0.3, signal: 0 },
    { day: '2026-11-30', value: value - 0.1, signal },
    { day: '2026-12-28', value, signal },
  ],
})

const PUBLISHED: RsEconomy = {
  published: true,
  day: '2026-12-28',
  published_at: '2026-12-29T00:45:00Z',
  known_by: '2026-12-28',
  areas: [
    { area: 'growth', score: 0.2, word: 'mixed', indicators: [indicator('real_gdp', 'real GDP growth over a year', 2.3, 0, 2.5, 1.0)] },
    { area: 'inflation', score: 0.67, word: 'hot', indicators: [indicator('core_pce', 'core PCE inflation over a year', 3.4, 1, 3.0, 2.0)] },
    { area: 'policy', score: 0, word: 'neutral', indicators: [] },
    { area: 'conditions', score: -0.67, word: 'loose', indicators: [] },
  ],
  recession_month: '2026-11-01',
  in_recession: false,
  history: [
    { day: '2026-10-31', growth: 0.4, inflation: 0.33, policy: 0, conditions: -0.33 },
    { day: '2026-11-30', growth: 0.2, inflation: 0.67, policy: 0, conditions: -0.67 },
    { day: '2026-12-28', growth: 0.2, inflation: 0.67, policy: 0, conditions: -0.67 },
  ],
  notes: ['The portfolio engine works these scores out; this page only shows them.'],
}

test('the Economy view shows the four areas first, and an area and an indicator a click away', async ({ page, api }) => {
  signedIn(api)
  restUnavailable(api)
  api.on('GET /api/v1/research/economy', PUBLISHED)
  await page.goto('/home/research')
  await page.getByRole('tab', { name: 'Economy' }).click()

  await expect(page.getByRole('heading', { name: 'Where the economy stands' })).toBeVisible()
  await expect(page.getByText(/growth mixed, inflation hot, monetary policy neutral, financial conditions loose/)).toBeVisible()
  await expect(page.getByText(/No official recession on record/)).toBeVisible()

  await page.getByRole('button', { name: /^Inflation/ }).click()
  await expect(page.getByRole('heading', { name: 'Inflation: hot (+0.67)' })).toBeVisible()
  await page.getByRole('button', { name: /core PCE inflation over a year/ }).click()
  await expect(page.getByText(/Rule: \+1 at or above 3; -1 at or below 2; else 0/)).toBeVisible()
  await expect(page.getByRole('img', { name: /core PCE inflation over a year on each day/ })).toBeVisible()
  await page.getByText('Show the figures').click()
  await expect(page.getByRole('cell', { name: '3.40%' })).toBeVisible()
})

test('with nothing published the Economy view says so', async ({ page, api }) => {
  signedIn(api)
  restUnavailable(api)
  api.on('GET /api/v1/research/economy', { published: false, day: null, published_at: null, known_by: null, areas: [], recession_month: null, in_recession: null, history: [], notes: ['Invented note.'] })
  await page.goto('/home/research')
  await page.getByRole('tab', { name: 'Economy' }).click()
  await expect(page.getByRole('heading', { name: 'Not published yet' })).toBeVisible()
})
