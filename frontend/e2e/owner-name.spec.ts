import { test, expect, signedIn, account, CHECKING } from './api'

// Invented: two accounts Robin shares with the viewer, one whose own name already says whose it is.
const NAMED = account({
  ...CHECKING, id: 'acc-robin-cash', name: 'ROBIN CASH PLUS', display_name: 'Robin Cash Plus',
  number_last4: '4321', shared: true, owner_name: 'Robin Example', value: 800, recorded_value: 800, cash: 800,
})
const PLAIN = account({
  ...CHECKING, id: 'acc-robin-chk', name: 'Everyday Checking', display_name: null,
  number_last4: '8765', shared: true, owner_name: 'Robin Example', value: 1200, recorded_value: 1200, cash: 1200,
})

test('a shared account whose name says whose it is is not named twice', async ({ page, api }) => {
  signedIn(api, [NAMED, PLAIN])

  await page.goto(`/home?sel=account:${NAMED.id}`)
  const heading = page.getByRole('heading', { level: 1 })
  await expect(heading).toContainText('Robin Cash Plus is worth')
  await expect(heading).not.toContainText('Robin’s Robin')

  // An account whose name does not say whose it is keeps its owner's name.
  await page.goto(`/home?sel=account:${PLAIN.id}`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('Robin’s Everyday Checking is worth')
})
