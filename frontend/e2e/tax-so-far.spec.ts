import { test, expect, signedIn, soFar, BROKERAGE, NO_INCOME, NO_SALES } from './api'
import type { TaxYearResponse } from '../src/api/types'

// "This year so far": the accounts on the viewer's return, as the custodians report them.
// Every name and figure is invented.
const YEAR = new Date().getFullYear()

const alone: TaxYearResponse = {
  tax_year: YEAR, can_act: true, spouse: null, joint: null, filing: 'own', waiting_for_you: false,
  can_propose: false, cannot_propose: 'Only spouses file one return, and no spouse is recorded.',
  can_confirm: false, can_withdraw: false,
  accounts: { account_ids: [BROKERAGE.id], visible: 1, hidden: 0 }, carryover: null,
}

const sales = { ...NO_SALES, count: 3, short_term: -120, long_term: 850, disallowed_loss: 40 }
const income = { ...NO_INCOME, qualified_dividends: 60, dividends_unsplit: 15, interest: 5, return_of_capital: 12, kind_not_recorded: 1 }

test('the year so far says what is on record, as the institutions report it', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar({
      sales, income,
      accounts: [{ account_id: BROKERAGE.id, state: 'complete', counted: true, provisional: false, download_from: null, sales, income }],
    }))
  await page.goto('/home/tax')
  await expect(page.getByRole('heading', { name: `${YEAR} so far` })).toBeVisible()
  await expect(page.getByText(
    `So far in ${YEAR}, through Jun 30, ${YEAR}, 3 sales came to a $120.00 short-term loss and a $850.00 long-term gain, and $80.00 came in as dividends and interest.`,
  )).toBeVisible()
  await expect(page.getByRole('rowheader', { name: /Wash-sale losses not allowed/ })).toBeVisible()
  await expect(page.getByRole('rowheader', { name: /Return of capital/ })).toBeVisible()
  // Nothing that was not on record gets a line.
  await expect(page.getByRole('rowheader', { name: /Ordinary dividends/ })).toHaveCount(0)
  await expect(page.getByText('They are not tax owed', { exact: false })).toBeVisible()
  await expect(page.getByText(/stored before their kind was kept/)).toBeVisible()
})

test('an incomplete account is named and left out of the totals', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar({
      left_out: 1, hidden: 1,
      accounts: [{ account_id: BROKERAGE.id, state: 'incomplete', counted: false, provisional: false, download_from: `${YEAR}-03-02`, sales, income }],
    }))
  await page.goto('/home/tax')
  await expect(page.getByText(/is not added in: its record is missing a transaction from Mar 2/)).toBeVisible()
  await expect(page.getByText('1 account on this return is not shared with you, so the figures above leave it out.')).toBeVisible()
})
