import { test, expect, signedIn, account, CHECKING } from './api'
import type { PortalActivityResponse } from '../src/api/types'

// Invented: a posted balance of $2,000, a $250 deposit and a $12.40 charge waiting to post.
const WAITING = account({
  ...CHECKING, value: 2000, recorded_value: 2000, cash: 2000,
  available: 2237.6, pending: { money_in: 250, money_out: 12.4, count: 2 },
})

const ACTIVITY: PortalActivityResponse = {
  total: 0, trades: 0, bought: 0, sold: 0, money_in: 0, money_out: 0, income: 0, charges: 0,
  skip: 0, limit: 50, net_invested: 0,
  accounts: [{ account_id: WAITING.id, account_name: WAITING.name, shared: false, total: 0, trades: 0,
    bought: 0, sold: 0, money_in: 0, money_out: 0, income: 0, charges: 0, pending: 2 }],
  rows: [],
  pending: [
    { id: 'p-1', account_id: WAITING.id, account_name: WAITING.name, shared: false, date: '2026-03-02', amount: 250, detail: 'Payroll' },
    { id: 'p-2', account_id: WAITING.id, account_name: WAITING.name, shared: false, date: '2026-03-02', amount: -12.4, detail: 'Corner Cafe' },
  ],
}

test('what is pending is said beside the balance and listed first in Transactions, in no total', async ({ page, api }) => {
  signedIn(api, [WAITING]).on('GET /api/v1/portal/activity', ACTIVITY)
  await page.goto(`/home?sel=account:${WAITING.id}`)

  // The balance stays the posted one; what is waiting is said apart, with what can be spent now.
  await expect(page.getByRole('heading', { level: 1 })).toContainText('$2,000.00')
  await expect(page.getByText(/\$250\.00 coming in and \$12\.40 going out, not in this balance until the 2 transactions post/)).toBeVisible()
  await expect(page.getByText('Available to spend now:')).toContainText('$2,237.60')

  await page.getByRole('tab', { name: 'Transactions' }).click()
  await expect(page.getByText('2 pending')).toBeVisible()
  const rows = page.getByRole('row').filter({ hasText: 'Pending' })
  await expect(rows).toHaveCount(2)
  await expect(rows.filter({ hasText: 'Payroll' })).toContainText('+$250.00')
  await expect(rows.filter({ hasText: 'Corner Cafe' })).toContainText('$12.40')
})

test('with nothing pending the Dashboard says nothing about it', async ({ page, api }) => {
  signedIn(api, [CHECKING])
  await page.goto(`/home?sel=account:${CHECKING.id}`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('$12,000.50')
  await expect(page.getByText('Pending', { exact: true })).toHaveCount(0)
})
