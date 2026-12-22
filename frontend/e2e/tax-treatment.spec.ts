import { test, expect, signedIn, account } from './api'

// About this account says how the account is taxed; a card says nothing about it.
// Every name and figure is invented.
const COLLEGE = account({ id: 'acct-529', name: 'Education Savings Plan', kind: 'kids', tax_treatment: 'tax_free', value: 9000 })
const CARD = account({ id: 'acct-card', name: 'Rewards Card', kind: 'credit_card', owed: true, tax_treatment: null, value: -300 })

test('a 529 is said not to be taxed when used for its purpose', async ({ page, api }) => {
  signedIn(api, [COLLEGE])
  await page.goto(`/home?sel=account%3A${COLLEGE.id}`)
  const about = page.getByRole('region', { name: 'About this account' })
  await expect(about.getByText('Taxed', { exact: true })).toBeVisible()
  await expect(about.getByText('Not taxed when used for its purpose')).toBeVisible()
})

test('a card has no line on tax', async ({ page, api }) => {
  signedIn(api, [CARD])
  await page.goto(`/home?sel=account%3A${CARD.id}`)
  await expect(page.getByRole('region', { name: 'About this account' })).toBeVisible()
  await expect(page.getByText('Taxed', { exact: true })).toHaveCount(0)
})
