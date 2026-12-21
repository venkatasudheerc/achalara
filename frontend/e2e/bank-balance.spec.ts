import { test, expect, signedIn, CHECKING } from './api'

// A checking account is worth the balance the latest refresh read, and the Dashboard says
// when that was, not the day its record last holds. Every figure is invented.
const READ = { ...CHECKING, value: 2819.5, recorded_value: 2500, as_of: '2026-03-05', balance_at: '2026-03-08T16:30:00Z', source: 'Example Bank' }

test('a bank account says when its balance was read', async ({ page, api }) => {
  signedIn(api, [READ])
  await page.goto(`/home?sel=account%3A${READ.id}`)
  await expect(page.getByRole('heading', { level: 1 })).toContainText('$2,819.50')
  await expect(page.getByText(/Balance as Example Bank reported it on Mar 8, 2026 at/)).toBeVisible()
  await expect(page.getByText(/holdings and cash as/)).toHaveCount(0)
})
