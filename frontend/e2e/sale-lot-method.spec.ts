import type { PortalClosedLot, PortalHomeResponse, PortalRealizedResponse } from '../src/api/types'
import { test, expect, signedIn, BROKERAGE } from './api'

// The Cost basis tab says which lots each sale closed, and the owner can correct
// it from the brokerage's lot details. Every name and figure is invented.
function lot(over: Partial<PortalClosedLot> = {}): PortalClosedLot {
  return {
    account_id: BROKERAGE.id, account_name: BROKERAGE.name, shared: false, sleeve_id: 'sleeve-1',
    strategy_id: 'strategy-1', strategy_name: 'Stocks', symbol: 'XYZ', security_type: 'stock',
    event: null, opened_at: '2026-01-05', closed_at: '2026-10-20', days_held: 288, term: 'short',
    quantity: 5, multiplier: 1, entry_price: 100, exit_price: 110, cost: 500, proceeds: 550,
    disallowed_loss: 0, short_term_gain: 50, long_term_gain: 0, realized_gain: 50, realized_gain_pct: 0.1,
    adjustments: [], wash_rule: null, sale_id: 'sale-1', lot_method: 'FIFO',
    lot_method_set_by: null, lot_method_set_at: null,
    ...over,
  }
}

function realized(positions: PortalClosedLot[]): PortalRealizedResponse {
  return {
    count: positions.length, net_realized: 50, short_term: 50, long_term: 0, gains: 50, losses: 0,
    cost: 500, proceeds: 550, disallowed_loss: 0, dividends: 0, interest: 0, margin_interest: 0,
    years: [2026], periods: [],
    accounts: [{
      account_id: BROKERAGE.id, account_name: BROKERAGE.name, shared: positions[0].shared, count: 1,
      short_term: 50, long_term: 0, realized: 50, disallowed_loss: 0, dividends: 0, interest: 0, margin_interest: 0,
      sleeves: [],
    }],
    positions,
  }
}

// The cost basis page reads only a little of Home; the rest is not asked for here.
const HOME = { as_of: '2026-11-13', total_value: 1000 } as PortalHomeResponse

test('the owner changes which lots a sale closed', async ({ page, api }) => {
  let sent: unknown = null
  signedIn(api)
    .on('GET /api/v1/portal/home', HOME)
    .on('GET /api/v1/portal/realized', realized([lot()]))
    .on(`PUT /api/v1/portal/accounts/${BROKERAGE.id}/sales/sale-1/lot-method`, (route) => {
      sent = route.request().postDataJSON()
      return route.fulfill({
        json: { sale_id: 'sale-1', lot_method: 'MIN_TAX', lot_method_set_by: 'Pat', lot_method_set_at: '2026-12-26T10:00:00Z' },
      })
    })
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=cost-basis`)
  const method = page.getByLabel('Lots this XYZ sale closed')
  await expect(method).toHaveValue('FIFO')
  await method.selectOption('MIN_TAX')
  await expect.poll(() => sent).toEqual({ method: 'MIN_TAX' })
})

test('a shared account says the method and offers no change', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/home', HOME)
    .on('GET /api/v1/portal/realized', realized([lot({
      shared: true, lot_method: 'MIN_TAX', lot_method_set_by: 'Sam', lot_method_set_at: '2026-12-20T10:00:00Z',
    })]))
  await page.goto(`/home?sel=account%3A${BROKERAGE.id}&view=cost-basis`)
  await expect(page.getByText(/Minimum tax · set by Sam/)).toBeVisible()
  await expect(page.getByLabel('Lots this XYZ sale closed')).toHaveCount(0)
})
