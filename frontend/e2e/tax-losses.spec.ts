import { test, expect, signedIn, soFar, losses, BROKERAGE } from './api'
import type { TaxYearResponse } from '../src/api/types'

// "Losses you can use": holdings at a loss on this year's return and the dates the
// wash-sale rule reads against. Every name and figure is invented.
const YEAR = new Date().getFullYear()

const alone: TaxYearResponse = {
  tax_year: YEAR, can_act: true, spouse: null, joint: null, filing: 'own', waiting_for_you: false,
  can_propose: false, cannot_propose: 'Only spouses file one return, and no spouse is recorded.',
  can_confirm: false, can_withdraw: false,
  accounts: { account_ids: [BROKERAGE.id], visible: 1, hidden: 0 }, carryover: null,
}
const mine = { account_id: BROKERAGE.id, account_name: BROKERAGE.name, last_four: BROKERAGE.number_last4 ?? null, owner: null }

test('holdings at a loss, with the dates to know, and no advice', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar())
    .on('GET /api/v1/portal/tax/losses', losses({
      short_term_loss: -300, long_term_loss: -200, carried: 75,
      holdings: [{
        ...mine, symbol: 'ZZZT', quantity: 50, price: 20, price_source: 'live', cost: 1500, value: 1000, loss: -500,
        short_term_loss: -300, long_term_loss: -200, turns_long_term_on: `${YEAR + 1}-02-01`, custodian_cost: 1550,
        bought_recently: { ...mine, symbol: 'ZZZT', date: `${YEAR}-12-10`, quantity: 10, until: `${YEAR + 1}-01-09` },
      }],
      recent_loss_sales: [{
        ...mine, symbol: 'QQQT', date: `${YEAR}-12-05`, loss: -50, until: `${YEAR + 1}-01-04`,
        bought_since: [{ account_id: 'acct-roth', account_name: 'Roth IRA', last_four: '1111', owner: null, symbol: 'QQQT', date: `${YEAR}-12-15`, quantity: 3 }],
      }],
    }))
  await page.goto('/home/tax')
  await expect(page.getByRole('heading', { name: 'Losses you can use' })).toBeVisible()
  await expect(page.getByText('Today, one holding is worth $500.00 less than it cost: $300.00 short-term and $200.00 long-term.')).toBeVisible()
  await expect(page.getByText(/A purchase of QQQT up to Jan 4, \d{4}, in any account of yours or on this return, would be read as a wash sale/)).toBeVisible()
  await expect(page.getByText(/The custodian of the sale does not see a purchase in another account; the rule counts it/)).toBeVisible()
  await expect(page.getByText(/A sale of ZZZT at a loss up to Jan 9, \d{4} would be read against that purchase/)).toBeVisible()
  await expect(page.getByText('The custodian states its cost as $1,550.00; the lots here add up to $1,500.00.')).toBeVisible()
  await expect(page.getByText('It is not advice on what to sell or buy.', { exact: false })).toBeVisible()
})

test('last year has no losses section', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar())
    .on('GET /api/v1/portal/tax/losses', losses())
  await page.goto('/home/tax')
  await page.getByRole('button', { name: String(YEAR - 1) }).click()
  await expect(page.getByRole('heading', { name: 'Losses you can use' })).toHaveCount(0)
})
