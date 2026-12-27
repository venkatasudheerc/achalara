import { test, expect, signedIn, soFar, losses, BROKERAGE, NO_INCOME, NO_SALES } from './api'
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

const mine = { account_id: BROKERAGE.id, account_name: BROKERAGE.name, last_four: BROKERAGE.number_last4 ?? null, owner: null }
const sales = { ...NO_SALES, count: 3, short_term: -120, long_term: 850, disallowed_loss: 40 }
const income = { ...NO_INCOME, qualified_dividends: 60, dividends_unsplit: 15, interest: 5, return_of_capital: 12, kind_not_recorded: 1 }

test('the year so far says what is on record, as the institutions report it', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar({
      sales, income,
      accounts: [{ ...mine, state: 'complete', counted: true, provisional: false, download_from: null, sales, income }],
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
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/returns', alone)
    .on('GET /api/v1/portal/tax/so-far', soFar({
      left_out: 1, hidden: 1,
      accounts: [{ ...mine, state: 'incomplete', counted: false, provisional: false, download_from: `${YEAR}-03-02`, sales, income }],
    }))
  await page.goto('/home/tax')
  await expect(page.getByText(/is not added in: its record is missing a transaction from Mar 2/)).toBeVisible()
  await expect(page.getByText('1 account on this return is not shared with you, so the figures above leave it out.')).toBeVisible()
})

test('on a joint return each sees the other\'s accounts, named as theirs', async ({ page, api }) => {
  const joint: TaxYearResponse = {
    ...alone, spouse: { id: 'client-2', first_name: 'Sam', has_login: true }, cannot_propose: null,
    joint: { id: 'ret-1', in_force: true, proposed_by_you: true, members: [
      { client_id: 'client-1', first_name: 'Pat', confirmed: true, is_you: true },
      { client_id: 'client-2', first_name: 'Sam', confirmed: true, is_you: false },
    ] },
    filing: 'joint', can_withdraw: true,
    accounts: { account_ids: [BROKERAGE.id, 'acct-sam'], visible: 2, hidden: 0 },
  }
  const samSales = { ...NO_SALES, count: 2, short_term: 300 }
  signedIn(api)
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/returns', joint)
    .on('GET /api/v1/portal/tax/so-far', soFar({
      sales: { ...NO_SALES, count: 5, short_term: 180, long_term: 850, disallowed_loss: 40 }, income,
      accounts: [
        { ...mine, state: 'complete', counted: true, provisional: false, download_from: null, sales, income },
        // Sam's own account: not shared with Pat, so not in Pat's list of accounts.
        { account_id: 'acct-sam', account_name: 'Sam Example — Brokerage Account', last_four: '7788', owner: 'Sam',
          state: 'complete', counted: true, provisional: false, download_from: null, sales: samSales, income: { ...NO_INCOME } },
      ],
    }))
  await page.goto('/home/tax')
  await expect(page.getByText("Nothing else about Sam's accounts is shared", { exact: false })).toBeVisible()
  await expect(page.getByText("Sam's Brokerage ··7788").locator('visible=true').first()).toBeVisible()
  await expect(page.getByText(/5 sales came to a \$180\.00 short-term gain/)).toBeVisible()
})
