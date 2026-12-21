import { test, expect, signedIn, account } from './api'
import type { PortalHomeResponse, PortalPositionsResponse } from '../src/api/types'

// A 401(k) whose institution sent its total a day newer than its holdings: the total is the
// account's value, and the difference is said, never folded into a holding. All invented.
const PLAN = account({
  id: 'acct-plan', name: 'Example 401(k) Plan', number_last4: '7070', kind: 'retirement',
  institution: 'Example Brokerage', value: 5300, recorded_value: 5000, cash: 0, as_of: '2026-03-02',
  not_in_holdings: 300, source: 'Example Brokerage',
})

const POSITIONS: PortalPositionsResponse = {
  as_of: '2026-03-02', live_prices_at: null, count: 1, unpriced_count: 0,
  total_market_value: 5000, total_cost_basis: 4500, total_unrealized_gain: 500, total_unrealized_gain_pct: 11.1,
  options: null,
  account_balances: [{ account_id: PLAN.id, as_of: '2026-03-02', cash_value: 0, options_value: null, options_cost: null, not_in_holdings: 300 }],
  positions: [{
    account_id: PLAN.id, account_name: PLAN.name, shared: false, sleeve_id: 'sleeve-f', strategy_id: 'strategy-f',
    strategy_name: 'Mutual funds', security_type: 'other', name: 'Example Index Fund', symbol: 'ZZIDX',
    quantity: 50, is_short: false, avg_cost: 90, multiplier: 1, price: 100, price_source: 'custodian',
    day_change: null, day_change_pct: null, cost_basis: 4500, market_value: 5000, unrealized_gain: 500,
    unrealized_gain_pct: 11.1, sector_group: 'fund', sector: null, sector_code: null,
  }],
}
const HOME = { as_of: '2026-03-02', total_value: 5300 } as PortalHomeResponse

test('the Dashboard says how much of a plan’s total its holdings do not list yet', async ({ page, api }) => {
  signedIn(api, [PLAN])
  await page.goto(`/home?sel=account%3A${PLAN.id}`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('$5,300.00')
  await expect(page.getByText(/Includes \$300\.00 from Example Brokerage’s newer total/)).toBeVisible()
})

test('the Holdings tile lists the difference on its own line, so it adds up to the total', async ({ page, api }) => {
  signedIn(api, [PLAN]).on('GET /api/v1/portal/positions', POSITIONS).on('GET /api/v1/portal/home', HOME)
  await page.goto(`/home?sel=account%3A${PLAN.id}&view=holdings`)
  await page.getByRole('button', { name: 'Expand all' }).click()
  await expect(page.getByText('Not yet in the holdings')).toBeVisible()
  // The tile's own header button (the rail on a laptop names the account too).
  await expect(page.getByRole('button', { name: /Example 401\(k\) Plan/, expanded: true })).toContainText('$5,300.00')
})

test('Analysis says a newer total is not spread over the funds', async ({ page, api }) => {
  signedIn(api, [PLAN]).on('GET /api/v1/portal/positions', POSITIONS)
  await page.goto(`/home?sel=account%3A${PLAN.id}&view=analysis`)
  await expect(page.getByText(/\$300\.00 of a newer total is not listed fund by fund yet/)).toBeVisible()
})
