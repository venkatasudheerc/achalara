import { test, expect, signedIn, soFar, losses } from './api'
import type { TaxYearResponse } from '../src/api/types'

// Who files together for a year: proposed by one spouse, waiting until the other
// confirms with their own sign-in. Every name and figure is invented.
const YEAR = new Date().getFullYear()

function year(over: Partial<TaxYearResponse> = {}): TaxYearResponse {
  return {
    tax_year: YEAR, can_act: true,
    spouse: { id: 'client-2', first_name: 'Sam', has_login: true },
    joint: null, filing: 'own', waiting_for_you: false,
    can_propose: true, cannot_propose: null, can_confirm: false, can_withdraw: false,
    accounts: { account_ids: ['acct-brokerage'], visible: 1, hidden: 0 },
    carryover: null,
    ...over,
  }
}

const members = (samConfirmed: boolean, youConfirmed: boolean) => [
  { client_id: 'client-1', first_name: 'Pat', confirmed: youConfirmed, is_you: true },
  { client_id: 'client-2', first_name: 'Sam', confirmed: samConfirmed, is_you: false },
]

test('proposing one return waits for the spouse to confirm', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/so-far', soFar())
    .on('GET /api/v1/portal/tax/returns', year())
    .on('POST /api/v1/portal/tax/returns', year({
      joint: { id: 'ret-1', in_force: false, proposed_by_you: true, members: members(false, true) },
      can_propose: false, can_withdraw: true,
    }))
  await page.goto('/home/tax')
  await expect(page.getByText(`Do you and Sam file one return for ${YEAR}?`)).toBeVisible()
  await expect(page.getByText('Loss carried in from')).toBeVisible()
  await expect(page.getByText('Not entered.', { exact: false })).toBeVisible()
  await page.getByRole('button', { name: 'Yes, ask Sam to confirm' }).click()
  await expect(page.getByText(`Waiting for Sam to confirm one return for ${YEAR}.`)).toBeVisible()
  await expect(page.getByRole('button', { name: 'Take back the request' })).toBeVisible()
  expect(api.count('POST /api/v1/portal/tax/returns')).toBe(1)
})

test('the spouse confirms, and the return is one for both', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/so-far', soFar())
    .on('GET /api/v1/portal/tax/returns', year({
      joint: { id: 'ret-1', in_force: false, proposed_by_you: false, members: members(true, false) },
      waiting_for_you: true, can_propose: false, can_confirm: true, can_withdraw: true,
    }))
    .on('POST /api/v1/portal/tax/returns/ret-1/confirm', year({
      joint: { id: 'ret-1', in_force: true, proposed_by_you: false, members: members(true, true) },
      filing: 'joint', can_propose: false, can_withdraw: true,
      accounts: { account_ids: ['acct-brokerage', 'acct-joint'], visible: 2, hidden: 1 },
    }))
  await page.goto('/home/tax')
  await expect(page.getByText(`Sam asked to file one return with you for ${YEAR}.`)).toBeVisible()
  await page.getByRole('button', { name: `We file one return for ${YEAR}` }).click()
  await expect(page.getByText(`You and Sam file one return for ${YEAR}.`)).toBeVisible()
  await expect(page.getByText('1 account on this return is not shared with you', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: 'Stop filing together' })).toBeVisible()
})

test('a staff preview shows the answer with no buttons', async ({ page, api }) => {
  signedIn(api)
    .on('GET /api/v1/portal/tax/losses', losses())
    .on('GET /api/v1/portal/tax/so-far', soFar())
    .on('GET /api/v1/portal/tax/returns', year({
      can_act: false, can_propose: false,
      joint: { id: 'ret-1', in_force: false, proposed_by_you: false, members: members(true, false) },
      waiting_for_you: true,
    }))
  await page.goto('/home/tax')
  await expect(page.getByText(`Sam asked to file one return with you for ${YEAR}.`)).toBeVisible()
  await expect(page.getByText('This is a preview.', { exact: false })).toBeVisible()
  await expect(page.getByRole('button', { name: /file one return|No, we file separately|Enter it/ })).toHaveCount(0)
})
