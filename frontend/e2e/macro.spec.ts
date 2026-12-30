import type { Route } from '@playwright/test'
import type { MeResponse, RsAssetClasses, RsEconomy, RsStocksTreasuries } from '../src/api/types'
import type { Page } from '@playwright/test'
import { test, expect, signedIn, ME, type Api } from './api'

const ADMIN: MeResponse = { ...ME, id: 'user-admin', name: 'Admin', email: 'admin@example.com', role: 'admin', client_id: null }

// Everything here is invented: figures, days and scores.

// A viewer in New York: the engine's evening run at 00:45 UTC is still the day before there.
test.use({ timezoneId: 'America/New_York' })

/** Market patterns is not under test: its cards answer "unavailable", which the page shows calmly. */
function marketsUnavailable(api: Api) {
  for (const path of ['this-week', 'this-month', 'outlook', 'indices', 'index-contributors', 'sectors', 'top-performers']) {
    api.on(`GET /api/v1/research/${path}`, async (route: Route) => {
      await route.fulfill({ status: 503, json: { detail: 'Market data could not be read.' } })
    })
  }
}

/** the Research menu: in the top bar on a laptop, in the bottom bar on a phone. */
async function openResearch(page: Page, choice: 'Markets' | 'Macro view') {
  const bars = page.getByRole('navigation', { name: 'Site' })
  await bars.getByRole('button', { name: 'Research' }).locator('visible=true').click()
  await page.getByRole('link', { name: new RegExp(`^${choice}`) }).locator('visible=true').click()
}

const indicator = (name: string, describes: string, value: number, signal: number, plus: number, minus: number) => ({
  indicator: name, describes, value, unit: 'pct', observed: '2026-11-01', how: `${describes}, invented`,
  signal, rule: `+1 at or above ${plus}; -1 at or below ${minus}; else 0`, plus_at: plus, minus_at: minus, up: true,
  month_ago: value - 0.1, year_ago: value - 0.5, percentile: 60, signal_since: '2026-11-30',
  history: [
    { day: '2026-10-31', value: value - 0.3, signal: 0 },
    { day: '2026-11-30', value: value - 0.1, signal },
    { day: '2026-12-28', value, signal },
  ],
})

const area = (name: string, score: number, word: string, indicators: ReturnType<typeof indicator>[], counts: [number, number, number]) => ({
  area: name, score, word, score_since: '2026-11-30', plus: counts[0], zero: counts[1], minus: counts[2], indicators,
})

const PUBLISHED: RsEconomy = {
  published: true,
  day: '2026-12-28',
  published_at: '2026-12-29T00:45:00Z',
  known_by: '2026-12-28',
  areas: [
    area('growth', 0, 'mixed', [indicator('real_gdp', 'real GDP growth over a year', 2.4, 0, 2.5, 1.0)], [0, 1, 0]),
    area('inflation', 1, 'hot', [indicator('core_pce', 'core PCE inflation over a year', 3.4, 1, 3.0, 2.0)], [1, 0, 0]),
    area('policy', 0, 'neutral', [], [0, 0, 0]),
    area('conditions', -1, 'loose', [], [0, 0, 0]),
  ],
  recession_month: '2026-11-01',
  in_recession: false,
  rules_version: 2,
  rules_since: '2026-12-30',
  rules_change: 'an invented change of rule',
  history: [
    { day: '2026-10-31', growth: 0.5, inflation: 0, policy: 0, conditions: -0.5 },
    { day: '2026-11-30', growth: 0, inflation: 1, policy: 0, conditions: -1 },
    { day: '2026-12-28', growth: 0, inflation: 1, policy: 0, conditions: -1 },
  ],
  notes: ['The portfolio engine works these scores out; this page only shows them.'],
}

const STOCKS_BONDS: RsStocksTreasuries = {
  stocks: 'SPY', treasuries: 'TLT', window_months: 36, basis: 'total',
  points: [
    { month: '2026-09', correlation: -0.2 },
    { month: '2026-10', correlation: 0.1 },
    { month: '2026-11', correlation: 0.3 },
  ],
  notes: ['Invented note.'],
}

test('Macro view opens from the Research menu, the summary first and every figure behind it', async ({ page, api }) => {
  signedIn(api)
  marketsUnavailable(api)
  api.on('GET /api/v1/research/economy', PUBLISHED).on('GET /api/v1/research/stocks-and-treasuries', STOCKS_BONDS)
  await page.goto('/home/research')
  // Market patterns no longer carries the economy.
  await expect(page.getByRole('tab', { name: 'Economy' })).toHaveCount(0)
  await openResearch(page, 'Macro view')
  await expect(page).toHaveURL(/\/home\/research\/macro$/)

  await expect(page.getByRole('heading', { name: 'Macro view', level: 1 })).toBeVisible()
  // One sentence first, in the engine's words, the areas furthest from 0 first.
  await expect(page.getByText('Inflation is hot, financial conditions are loose, growth is mixed and monetary policy is neutral.')).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Macro scorecard' })).toBeVisible()
  await expect(page.getByText('NBER: no recession on record as of Nov 2026.')).toBeVisible()
  await expect(page.getByText(/under the engine's rules, version 2, in use since .*2026: an invented change of rule\. Every month shown is scored under it\./)).toBeVisible()
  await expect(page.getByText(/Published Dec 28, 2026/)).toBeVisible()  // 00:45 UTC on the 29th
  const inflation = page.getByRole('link', { name: 'Inflation: +1.00, Hot' })
  await expect(inflation).toContainText('Unchanged since Nov 2026')

  // The table: latest, a month and a year ago, the percentile and the signal.
  const table = page.getByRole('heading', { name: 'The indicators behind the scores' }).locator('..').locator('..')
  await expect(table.getByText('3.40%').locator('visible=true').first()).toBeVisible()
  await expect(table.getByText('2.90%').locator('visible=true').first()).toBeVisible()
  await expect(table.getByText('+1 hot').locator('visible=true').first()).toBeVisible()
  // Real GDP at 2.40% sits within a tenth of the distance between its lines (2.50 and 1.00).
  await expect(table.getByText('Near the line').locator('visible=true').first()).toBeVisible()

  // Each indicator has its own chart, closed until asked for; the table's link opens it.
  const chart = page.getByRole('heading', { name: 'Core PCE at 3.40%, past its +1 line (hot)' })
  await expect(chart).toHaveCount(0)
  await table.getByRole('link', { name: 'Core PCE inflation over a year' }).locator('visible=true').click()
  await expect(chart).toBeVisible()
  await expect(page.getByRole('img', { name: /Core PCE inflation over a year on each day/ })).toBeVisible()
  await chart.locator('..').locator('..').getByText('Show the figures').click()
  await expect(page.getByRole('cell', { name: '3.40%' }).first()).toBeVisible()
  await expect(page.getByRole('img', { name: /Growth score against inflation score/ })).toBeVisible()
  await expect(page.getByRole('heading', { name: 'Stocks and long-term Treasuries: +0.30 over the 3 years to Nov 2026' })).toBeVisible()
})

test('staff open Macro view from its own menu item', async ({ page, api }) => {
  api.on('GET /api/v1/auth/me', ADMIN).on('GET /api/v1/clients/', []).on('GET /api/v1/research/economy', PUBLISHED).on('GET /api/v1/research/stocks-and-treasuries', STOCKS_BONDS)
  await page.goto('/app/macro')
  await expect(page.getByRole('heading', { name: 'Macro view', level: 1 })).toBeVisible()
})

test('with nothing published Macro view says so', async ({ page, api }) => {
  signedIn(api)
  api.on('GET /api/v1/research/economy', { published: false, day: null, published_at: null, known_by: null, areas: [], recession_month: null, in_recession: null, rules_version: null, rules_since: null, rules_change: null, history: [], notes: ['Invented note.'] })
  await page.goto('/home/research/macro')
  await expect(page.getByRole('heading', { name: 'Not published yet' })).toBeVisible()
})

test('a staff preview stays a preview when moving between the two Research pages', async ({ page, api }) => {
  signedIn(api)
  marketsUnavailable(api)
  api.on('GET /api/v1/auth/me', ADMIN).on('GET /api/v1/research/economy', PUBLISHED).on('GET /api/v1/research/stocks-and-treasuries', STOCKS_BONDS)
  await page.goto('/home/research?as=client-1')
  await openResearch(page, 'Macro view')
  await expect(page).toHaveURL(/\/home\/research\/macro\?as=client-1$/)
  await expect(page.getByRole('heading', { name: 'Macro view', level: 1 })).toBeVisible()
  await openResearch(page, 'Markets')
  await expect(page).toHaveURL(/\/home\/research\?as=client-1$/)
})

const ASSETS: RsAssetClasses = {
  period: 'all', frequency: 'monthly', observations: 197, start: '2010-07-01', end: '2026-11-30', chance_band: 0.14,
  first_month: '2010-07', last_month: '2026-11', months: 197, basis: 'total',
  families: [{ family: 'stocks', label: 'Stocks' }, { family: 'bonds', label: 'Bonds' }],
  classes: [
    { symbol: 'SPY', label: 'US large cap', family: 'stocks', period_return: 1.2, annual_return: 0.1, volatility: 0.15, first_month: '1993-02', dividends_missed: [] },
    { symbol: 'EFA', label: 'International developed', family: 'stocks', period_return: 0.4, annual_return: 0.05, volatility: 0.16, first_month: '2001-09', dividends_missed: [2023, 2024] },
    { symbol: 'TLT', label: 'Long-term Treasuries', family: 'bonds', period_return: 0.2, annual_return: 0.03, volatility: 0.14, first_month: '2002-08', dividends_missed: [] },
  ],
  matrix: [[1, 0.8, -0.1], [0.8, 1, 0], [-0.1, 0, 1]],
  between: [{ a: 'stocks', b: 'stocks', average: 0.8 }, { a: 'stocks', b: 'bonds', average: -0.05 }],
  notes: ['Invented note.'],
}

/** The same classes over one month of daily returns: invented figures. */
const ASSETS_MONTH: RsAssetClasses = {
  ...ASSETS, period: '1m', frequency: 'daily', observations: 21, start: '2026-11-25', end: '2026-12-24',
  chance_band: 0.43, first_month: '2026-11', last_month: '2026-12', months: 1,
  classes: ASSETS.classes.map((c) => ({ ...c, period_return: 0.02, annual_return: null, dividends_missed: [] })),
  matrix: [[1, 0.9, -0.6], [0.9, 1, -0.4], [-0.6, -0.4, 1]],
  between: [{ a: 'stocks', b: 'stocks', average: 0.9 }, { a: 'stocks', b: 'bonds', average: -0.5 }],
}

test('Markets shows how the asset classes moved together, the answer first', async ({ page, api }) => {
  signedIn(api)
  marketsUnavailable(api)
  api.on('GET /api/v1/research/asset-classes', (route) =>
    new URL(route.request().url()).searchParams.get('period') === '1m' ? ASSETS_MONTH : ASSETS)
  await page.goto('/home/research')
  await page.getByRole('tab', { name: 'Asset classes' }).click()
  await expect(page.getByRole('heading', { name: 'Stocks moved closely together (0.80 on average)' })).toBeVisible()
  await expect(page.getByText('With US large cap: long-term Treasuries −0.10. Based on monthly returns, Jul 2010 to Nov 2026.', { exact: true })).toBeVisible()
  await expect(page.getByLabel('International developed and US large cap: 0.80')).toBeVisible()
  await expect(page.getByRole('cell', { name: 'Long-term Treasuries', exact: true })).toBeVisible()
  // A fund whose closing prices miss dividends in the period is marked, and said under the table.
  const low = "* Known to be low: the closing prices of EFA (2023 and 2024) miss some of the fund's dividends in those years, as the fund companies' own figures show. Their correlations use the same prices."
  await expect(page.getByText(low, { exact: true })).toBeVisible()
  await expect(page.getByLabel('known to be low, see the note below')).toHaveCount(1)

  // A short window reads daily returns and says how large a figure chance alone can give.
  await page.getByRole('button', { name: '1 month' }).click()
  await expect(page.getByText('With US large cap: long-term Treasuries −0.60. Based on daily returns, 25 Nov to 24 Dec 2026.', { exact: true })).toBeVisible()
  await expect(page.getByText('Faded: too weak to tell from chance over this period')).toBeVisible()
  await page.getByText('How to read this').click()
  await expect(page.getByText("Correlations change over time, and small differences between figures don't mean much, especially over short periods.")).toBeVisible()
  await expect(page.getByLabel('Long-term Treasuries and International developed: −0.40, could be chance')).toBeVisible()
  await expect(page.getByLabel('Long-term Treasuries and US large cap: −0.60', { exact: true })).toBeVisible()
  await expect(page.getByRole('columnheader', { name: 'Return', exact: true })).toBeVisible()
  await expect(page.getByText(low, { exact: true })).toHaveCount(0)  // none of those years in the month
})
