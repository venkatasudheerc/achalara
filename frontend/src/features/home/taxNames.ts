import type { TaxYearAccount } from '@/api/types'
import { useAccountName } from '@/features/portal/ui'
import { shortAccountName } from '@/lib/formatters'

/** What the Tax page's answers say about an account: enough to name it, never its number. */
export type TaxAccountName = Pick<TaxYearAccount, 'account_id' | 'account_name' | 'last_four' | 'owner'>

/**
 * An account's name on the Tax page. A spouse's account on a joint return may not be in the
 * viewer's own list, so the answer names it: with its owner's first name unless the name
 * already holds it, and its last four.
 */
export function useTaxAccountLabel() {
  const named = useAccountName()
  return (a: TaxAccountName) => {
    if (!a.owner) return named(a.account_id, a.account_name)
    const short = shortAccountName(a.account_name)
    const label = short.toLowerCase().includes(a.owner.toLowerCase()) ? short : `${a.owner}'s ${short}`
    return a.last_four ? `${label} ··${a.last_four}` : label
  }
}
