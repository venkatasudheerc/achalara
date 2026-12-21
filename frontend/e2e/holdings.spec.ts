import { test, expect, signedIn, BROKERAGE } from './api'
import type { PortalHomeResponse, PortalPosition, PortalPositionsResponse } from '../src/api/types'

function holding(over: Partial<PortalPosition> & Pick<PortalPosition, 'symbol'>): PortalPosition {
  return {
    account_id: BROKERAGE.id, account_name: BROKERAGE.name, shared: false, sleeve_id: 'sleeve-1',
    strategy_id: 'strategy-1', strategy_name: 'Stocks', security_type: 'stock', name: null,
    quantity: 10, is_short: false, avg_cost: 5, multiplier: 1, price: 6, price_source: 'live',
    day_change: 0.1, day_change_pct: 0.02, cost_basis: 50, market_value: 60, unrealized_gain: 10,
    unrealized_gain_pct: 20, sector_group: 'sector', sector: 'Information Technology', sector_code: 'IT',
    ...over,
  }
}

const POSITIONS: PortalPositionsResponse = {
  as_of: '2026-11-13', live_prices_at: null, count: 3, unpriced_count: 0,
  total_market_value: 120, total_cost_basis: 100, total_unrealized_gain: 20, total_unrealized_gain_pct: 20,
  options: null,
  account_balances: [],
  positions: [
    holding({ symbol: 'AAA', name: 'EXAMPLE HOLDINGS CORP /DE/' }),
    holding({ symbol: 'BBB' }),
    holding({ symbol: '#EXAMPLE TARGET 2050 TRUST', sector_group: 'fund', sector: null, sector_code: null }),
  ],
}

// The holdings page reads only a few of Home's figures; the rest are not asked for here.
const HOME = { as_of: '2026-11-13', total_value: 120 } as PortalHomeResponse

test('a holding says what it is called, or its type while no name is known', async ({ page, api }) => {
  signedIn(api).on('GET /api/v1/portal/positions', POSITIONS).on('GET /api/v1/portal/home', HOME)
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=holdings`)
  await page.getByRole('button', { name: 'Expand all' }).click()
  const aaa = page.getByRole('row').filter({ hasText: 'AAA' })
  await expect(aaa.getByText('Example Holdings')).toBeVisible()
  await expect(aaa.getByText('Stock', { exact: true })).toHaveCount(0)
  await expect(page.getByRole('row').filter({ hasText: 'BBB' }).getByText('Stock', { exact: true })).toBeVisible()
})

test('a holding with no ticker is shown by its name, not by the mark it is kept under', async ({ page, api }) => {
  signedIn(api).on('GET /api/v1/portal/positions', POSITIONS).on('GET /api/v1/portal/home', HOME)
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=holdings`)
  await page.getByRole('button', { name: 'Expand all' }).click()
  const row = page.getByRole('row').filter({ hasText: 'Example Target 2050 Trust' })
  await expect(row).toBeVisible()
  await expect(page.getByText('#EXAMPLE TARGET 2050 TRUST')).toHaveCount(0)
})

test('an option contract is priced on its own, and its gain counts the premium received', async ({ page, api }) => {
  // A written put the custodian lists at its own price: value -300, premium received 400.
  const put = holding({
    symbol: 'ZZZ270115P00010000', security_type: 'option', name: null, sleeve_id: 'sleeve-2',
    strategy_id: 'strategy-2', strategy_name: 'Options', quantity: -2, is_short: true, multiplier: 100,
    avg_cost: 2, price: 1.5, price_source: 'custodian', day_change: null, day_change_pct: null,
    cost_basis: -400, market_value: -300, unrealized_gain: 100, unrealized_gain_pct: 0.25,
    sector_group: null, sector: null, sector_code: null,
  })
  const positions = { ...POSITIONS, count: 4, positions: [...POSITIONS.positions, put] }
  signedIn(api).on('GET /api/v1/portal/positions', positions).on('GET /api/v1/portal/home', HOME)
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=holdings`)
  await page.getByRole('button', { name: 'Expand all' }).click()
  const row = page.getByRole('row').filter({ hasText: 'ZZZ $10 put' })
  await expect(row.getByText('-$300.00')).toBeVisible()
  await expect(row.getByText('$100.00')).toBeVisible()
  await expect(row.getByText('$1.50')).toBeVisible()
  await expect(page.getByText('Priced by the custodian as a group')).toHaveCount(0)
})

test('a mutual fund is called one, and the type filter offers funds', async ({ page, api }) => {
  const fund = holding({ symbol: 'ZZIDX', name: null, security_type: 'fund', sector_group: 'fund', sector: null, sector_code: null })
  signedIn(api).on('GET /api/v1/portal/positions', { ...POSITIONS, positions: [fund] }).on('GET /api/v1/portal/home', HOME)
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=holdings`)
  await page.getByRole('button', { name: 'Expand all' }).click()
  await expect(page.getByRole('row').filter({ hasText: 'ZZIDX' }).getByText('Mutual fund', { exact: true })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Mutual funds', exact: true })).toBeVisible()
})
