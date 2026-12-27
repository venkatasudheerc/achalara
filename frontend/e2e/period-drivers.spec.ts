import { test, expect, signedIn, BROKERAGE, NO_HISTORY } from './api'
import type { PortalPerformanceResponse } from '../src/api/types'

// A period's Gain / loss figure says what drove it, on a pointer's rest or a tap,
// and a flat period's says nothing. Every figure is invented.
const row = (start: string, end: string, gain: number, explain: boolean) => ({
  period_start: start, period_end: end, opening_value: 100000, closing_value: 100000 + gain,
  net_flow: 0, flow_in: 0, flow_out: 0, brought: 0, gain, twr_pct: gain / 100000, twr_ytd_pct: null,
  benchmark_return_pct: null, excess_return_pct: null, is_provisional: false, explain,
})

const periods: PortalPerformanceResponse = {
  ...NO_HISTORY,
  periods: [row('2026-12-01', '2026-12-31', -2500, true), row('2026-11-02', '2026-11-30', 90, false)],
}

test('a period says what drove it, asked for once, and a flat one says nothing', async ({ page, api }) => {
  signedIn(api, [BROKERAGE])
    .on('GET /api/v1/portal/performance', periods)
    .on('GET /api/v1/portal/performance/drivers', {
      period_start: '2026-12-01', period_end: '2026-12-31', gain: -2500, explain: true, available: true, reason: null,
      summary: 'Mostly ZZZT.',
      lines: [
        { kind: 'holding', label: 'ZZZT', amount: -3000.4, why: 'fell 12%; 1,000 delivered by assignment at $5.00' },
        { kind: 'income', label: 'Dividends and interest', amount: 500, why: '' },
      ],
      drivers: [],
    })
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=performance`)
  const december = page.getByRole('button', { name: /2,500\.00/ })
  await december.click()
  const tip = page.getByRole('tooltip')
  await expect(tip).toContainText('Mostly ZZZT.')
  await expect(tip).toContainText('−$3,000')
  await expect(tip).toContainText('fell 12%; 1,000 delivered by assignment at $5.00')
  await expect(tip).toContainText('+$500')
  // Closed and opened again: the answer is kept, nothing more is asked.
  await page.keyboard.press('Escape')
  await december.click()
  await expect(page.getByRole('tooltip')).toBeVisible()
  expect(api.count('GET /api/v1/portal/performance/drivers')).toBe(1)
  // November moved too little to explain: its figure is not something to open.
  await expect(page.getByRole('button', { name: /90\.00/ })).toHaveCount(0)
})
