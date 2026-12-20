import { useCallback, useMemo, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import type { AccountGroup, AccountKind, PortalAccount } from '@/api/types'
import { shortAccountName } from '@/lib/formatters'

/** The kinds of account, in the order they are listed, with their names and colour classes. */
export const KINDS: { kind: AccountKind; label: string; plural: string; text: string; bg: string; dot: string }[] = [
  { kind: 'cash', label: 'Cash', plural: 'cash accounts', text: 'text-k-cash', bg: 'bg-k-cash-bg', dot: 'bg-k-cash' },
  { kind: 'taxable', label: 'Taxable', plural: 'taxable accounts', text: 'text-k-taxable', bg: 'bg-k-taxable-bg', dot: 'bg-k-taxable' },
  { kind: 'retirement', label: 'Retirement', plural: 'retirement accounts', text: 'text-k-retire', bg: 'bg-k-retire-bg', dot: 'bg-k-retire' },
  { kind: 'kids', label: 'Kids', plural: 'accounts for the kids', text: 'text-k-kids', bg: 'bg-k-kids-bg', dot: 'bg-k-kids' },
  { kind: 'checking', label: 'Checking', plural: 'checking accounts', text: 'text-k-bank', bg: 'bg-k-bank-bg', dot: 'bg-k-bank' },
  { kind: 'savings', label: 'Savings', plural: 'savings accounts', text: 'text-k-bank', bg: 'bg-k-bank-bg', dot: 'bg-k-bank' },
  { kind: 'credit_card', label: 'Credit cards', plural: 'credit cards', text: 'text-k-owed', bg: 'bg-k-owed-bg', dot: 'bg-k-owed' },
  { kind: 'mortgage', label: 'Mortgage', plural: 'mortgages', text: 'text-k-owed', bg: 'bg-k-owed-bg', dot: 'bg-k-owed' },
  { kind: 'car_loan', label: 'Car loan', plural: 'car loans', text: 'text-k-owed', bg: 'bg-k-owed-bg', dot: 'bg-k-owed' },
  { kind: 'loan', label: 'Loan', plural: 'loans', text: 'text-k-owed', bg: 'bg-k-owed-bg', dot: 'bg-k-owed' },
]
/** Kinds that hold investments: holdings, trades, cost basis and returns apply. */
export const INVESTED: AccountKind[] = ['taxable', 'retirement', 'kids']
export const kindOf = (kind: AccountKind) => KINDS.find((k) => k.kind === kind) ?? KINDS[1]

/**
 * Assets, what is owed, and net worth of the accounts given. A card or loan is a
 * liability (``owed``), stored as a negative value, so net worth is the plain sum.
 * It covers the linked accounts only: nothing else is known.
 */
export function netWorth(accounts: PortalAccount[]): { assets: number; owed: number; net: number } {
  const sum = (list: PortalAccount[]) => list.reduce((t, a) => t + (a.value ?? 0), 0)
  const assets = sum(accounts.filter((a) => !a.owed))
  const owed = -sum(accounts.filter((a) => a.owed))
  return { assets, owed, net: assets - owed }
}

export type GroupBy = 'person' | 'kind' | 'mine'

/** The views of the chosen accounts, as tabs. */
export const VIEWS = [
  { value: 'dashboard', label: 'Dashboard' },
  { value: 'accounts', label: 'Accounts' },
  { value: 'holdings', label: 'Holdings' },
  { value: 'transactions', label: 'Transactions' },
  { value: 'performance', label: 'Performance' },
  { value: 'cost-basis', label: 'Cost basis' },
  { value: 'income', label: 'Income' },
  { value: 'analysis', label: 'Analysis' },
] as const
export type View = (typeof VIEWS)[number]['value']

/** A selection: every account, one person's, one kind, one of my groups, or one account. */
export type Selection =
  | { type: 'all' }
  | { type: 'owner' | 'kind' | 'group' | 'account'; id: string }

/** A selection as written in the address (`account:<id>`, `kind:cash`, `all`). */
export function parse(sel: string | null | undefined): Selection {
  if (!sel || sel === 'all') return { type: 'all' }
  const [type, ...rest] = sel.split(':')
  const id = rest.join(':')
  if (id && (type === 'owner' || type === 'kind' || type === 'group' || type === 'account')) return { type, id }
  return { type: 'all' }
}
export const selectionKey = (s: Selection) => (s.type === 'all' ? 'all' : `${s.type}:${s.id}`)

/**
 * What is chosen and which view is open, kept in the address (`?sel=…&view=…`)
 * so a reload or a shared link opens the same page, and every view sees the
 * same choice. Other parameters (an advisor's `as`) are kept.
 */
export function useHomeSelection() {
  const [params, setParams] = useSearchParams()
  const selection = useMemo(() => parse(params.get('sel')), [params])
  const viewParam = params.get('view')
  const view: View = VIEWS.some((v) => v.value === viewParam) ? (viewParam as View) : 'dashboard'

  const update = useCallback((changes: Record<string, string | null>) => {
    setParams((current) => {
      const next = new URLSearchParams(current)
      for (const [k, v] of Object.entries(changes)) {
        if (v == null) next.delete(k)
        else next.set(k, v)
      }
      return next
    })
  }, [setParams])

  return {
    selection, view,
    select: (s: Selection) => update({ sel: s.type === 'all' ? null : selectionKey(s) }),
    setView: (v: View) => update({ view: v === 'dashboard' ? null : v }),
    /** Choose accounts and a view in one step (a nudge's button). */
    go: (s: Selection, v: View = 'dashboard') =>
      update({ sel: s.type === 'all' ? null : selectionKey(s), view: v === 'dashboard' ? null : v }),
  }
}

/** The accounts a selection stands for. A group or account no longer there falls back to all. */
export function resolveSelection(selection: Selection, accounts: PortalAccount[], groups: AccountGroup[]) {
  const pick = (test: (a: PortalAccount) => boolean) => accounts.filter(test)
  switch (selection.type) {
    case 'owner': return pick((a) => a.client_id === selection.id)
    case 'kind': return pick((a) => a.kind === selection.id)
    case 'account': return pick((a) => a.id === selection.id)
    case 'group': {
      const group = groups.find((g) => g.id === selection.id)
      return group ? pick((a) => group.account_ids.includes(a.id)) : accounts
    }
    default: return accounts
  }
}

/** How the account list is grouped, remembered on this device. */
export function useGroupBy(): [GroupBy, (g: GroupBy) => void] {
  const [groupBy, set] = useState<GroupBy>(() => {
    try {
      const saved = localStorage.getItem('achalara-group-by')
      if (saved === 'person' || saved === 'kind' || saved === 'mine') return saved
    } catch {
      // Not remembered; start from the default.
    }
    return 'person'
  })
  const choose = (g: GroupBy) => {
    set(g)
    try {
      localStorage.setItem('achalara-group-by', g)
    } catch {
      // The choice still applies for this visit.
    }
  }
  return [groupBy, choose]
}

/**
 * An account's name: the owner's own name for it when they gave one ("Pat's
 * trading account"), else the custodian's, shortened ("Roth IRA Brokerage").
 */
export const accountName = (a: { name: string; display_name?: string | null }): string =>
  a.display_name || shortAccountName(a.name)

/**
 * Whose a shared account is, to put beside its name: the owner's first name, or
 * null when the name already says it ("Pat Cash Plus" needs no "Pat's"), so the
 * name is never shown twice.
 */
export const ownerToShow = (a: {
  name: string; display_name?: string | null; shared?: boolean; owner_name?: string | null
}): string | null => {
  if (!a.shared || !a.owner_name) return null
  const first = a.owner_name.trim().split(/\s+/)[0]
  if (!first) return null
  const escaped = first.replace(/[.*+?^${}()|[\]\\]/g, '\\$&')
  return new RegExp(`(^|[^\\p{L}])${escaped}($|[^\\p{L}])`, 'iu').test(accountName(a)) ? null : first
}

/** The custodian's name, shown small beneath an owner's own name; null when none was given. */
export const custodianName = (a: { name: string; display_name?: string | null }): string | null =>
  a.display_name ? shortAccountName(a.name) : null
