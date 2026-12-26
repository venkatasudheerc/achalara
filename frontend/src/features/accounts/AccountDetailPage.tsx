import { useState, type FormEvent } from 'react'
import { flushSync } from 'react-dom'
import { useParams, Link, useNavigate } from 'react-router-dom'
import { useAccount, useAccountPositions, useSetCostBasisMethod } from '@/hooks/useAccounts'
import { useSleeves, useCreateSleeve } from '@/hooks/useSleeves'
import { useStrategies } from '@/hooks/useStrategies'
import { useScope, useScopeFollowsPage } from '@/context/ScopeContext'
import { useClient } from '@/hooks/useClients'
import { ShortBadge } from '@/components/ShortBadge'
import { DataTable, type Column } from '@/components/DataTable'
import { ErrorState } from '@/components/ErrorState'
import { SkeletonCard } from '@/components/Skeleton'
import { QueryState } from '@/components/QueryState'
import { formatCurrency } from '@/lib/formatters'
import type { SleeveResponse, AggregatedPosition, CostBasisMethod } from '@/api/types'
import { GainBadge } from '@/components/StatCard'
import { performanceApi } from '@/api/endpoints/performance'
import { ImportDialog } from '@/components/ImportDialog'

export function AccountDetailPage() {
  const { clientId, accountId } = useParams<{ clientId: string; accountId: string }>()
  const navigate = useNavigate()
  const { setAccount, setClient, scope } = useScope()

  const { data: account, isLoading, isError, refetch } = useAccount(clientId!, accountId!)
  const [importing, setImporting] = useState(false)
  const setMethod = useSetCostBasisMethod(clientId!, accountId!)
  const sleevesQuery = useSleeves(clientId!, accountId!)
  const positionsQuery = useAccountPositions(clientId!, accountId!)
  const positions = positionsQuery.data
  const { data: strategies } = useStrategies()
  const createSleeve = useCreateSleeve()
  const { data: client } = useClient(clientId!)
  useScopeFollowsPage(
    client && { id: client.id, name: client.name },
    account && { id: account.id, name: account.name },
  )

  const [showSleeveForm, setShowSleeveForm] = useState(false)
  const [strategyId, setStrategyId] = useState('')
  const [formError, setFormError] = useState('')

  if (isLoading) return <SkeletonCard />
  if (isError || !account) return <ErrorState message="Could not open this account. It may have been removed, or the connection dropped." onRetry={() => refetch()} />

  const handleCreateSleeve = async (e: FormEvent) => {
    e.preventDefault()
    setFormError('')
    try {
      await createSleeve.mutateAsync({ clientId: clientId!, accountId: accountId!, body: { strategy_id: strategyId } })
      setStrategyId('')
      setShowSleeveForm(false)
    } catch (err) {
      setFormError(String(err))
    }
  }

  const sleeveCols: Column<SleeveResponse>[] = [
    { key: 'strategy_name', header: 'Strategy', render: (r) => (
      <Link to={`/app/clients/${clientId}/accounts/${accountId}/sleeves/${r.id}`}
        className="text-pine hover:underline">{r.strategy_name ?? r.strategy_id}</Link>
    )},
    { key: 'actions', header: '', render: (r) => (
      <button
        onClick={() => navigate(`/app/clients/${clientId}/accounts/${accountId}/sleeves/${r.id}`)}
        className="text-xs text-stone hover:text-summit-ink"
      >View →</button>
    )},
  ]

  const posCols: Column<AggregatedPosition>[] = [
    { key: 'symbol', header: 'Symbol', render: (r) => <><span className="font-medium">{r.symbol}</span><ShortBadge quantity={r.quantity} /></>, sortValue: (r) => r.symbol },
    { key: 'quantity', header: 'Qty', render: (r) => r.quantity, sortValue: (r) => r.quantity, numeric: true },
    { key: 'market_value', header: 'Market value', render: (r) => formatCurrency(r.market_value), sortValue: (r) => r.market_value ?? 0, numeric: true },
    { key: 'unrealized_gain', header: 'Unrealised gain', render: (r) => (
      <span className={(r.unrealized_gain ?? 0) >= 0 ? 'text-gain' : 'text-loss'}>
        {formatCurrency(r.unrealized_gain)}
      </span>
    ), sortValue: (r) => r.unrealized_gain ?? 0, numeric: true },
    { key: 'unrealized_gain_pct', header: '% Gain', render: (r) => <GainBadge value={r.unrealized_gain_pct != null ? r.unrealized_gain_pct / 100 : null} />, sortValue: (r) => r.unrealized_gain_pct ?? 0, numeric: true },
  ]

  return (
    <div className="max-w-5xl mx-auto space-y-8">
      <div className="flex flex-wrap items-start justify-between gap-16">
        <div>
          <p className="text-xs text-stone mb-1">
            <Link to="/app/clients" className="hover:text-pine">People</Link>
            {' / '}
            <Link to={`/app/clients/${clientId}`} className="hover:text-pine">{client?.name ?? scope.clientName ?? 'This person'}</Link>
          </p>
          <h1 className="font-display text-3xl text-summit-ink">{account.name}</h1>
          {account.account_number && (
            <p className="text-stone text-sm font-mono mt-1"># {account.account_number}</p>
          )}
        </div>
        <div className="flex flex-wrap items-center gap-2">
          <a
            href={performanceApi.reportUrl(clientId!, accountId!)}
            className="whitespace-nowrap px-3 py-2 text-sm border border-stone/30 text-stone rounded-btn hover:border-pine hover:text-pine transition-colors"
          >
            Download report
          </a>
          <button
            type="button"
            onClick={() => setImporting(true)}
            className="whitespace-nowrap px-3 py-2 text-sm border border-stone/30 text-stone rounded-btn hover:border-pine hover:text-pine transition-colors"
          >
            Update from a file
          </button>
        <button
          onClick={() => { flushSync(() => { setClient(clientId!, scope.clientName ?? ''); setAccount(accountId!, account.name) }); navigate('/app/performance') }}
          className="whitespace-nowrap px-4 py-2 bg-gold text-on-gold text-sm font-medium rounded-btn hover:opacity-90"
        >
          View performance
        </button>
        </div>
      </div>

      <section className="border border-stone/20 rounded-card p-6 flex flex-wrap items-center justify-between gap-16">
        <div className="max-w-xl">
          <h2 className="text-sm font-mono uppercase tracking-wide text-stone">Cost basis method</h2>
          <p className="text-sm text-stone mt-1">
            Which shares a sale closes first. Set it to match the brokerage, so realised gains and cost agree with theirs. A change applies to sales from now on: each sale already made keeps the method it was made with, as at the brokerage.
          </p>
          {setMethod.isError && <p className="text-sm text-loss mt-1">Could not save the method. Try again.</p>}
        </div>
        <select
          aria-label="Cost basis method"
          value={account.cost_basis_method}
          disabled={setMethod.isPending}
          onChange={(e) => setMethod.mutate(e.target.value as CostBasisMethod)}
          className="h-11 px-3 border border-stone/40 rounded-btn bg-surface text-summit-ink text-sm disabled:opacity-50"
        >
          <option value="FIFO">First in, first out</option>
          <option value="MIN_TAX">Minimum tax (losses first)</option>
        </select>
      </section>

      {/* Sleeves */}
      <section className="border border-stone/20 rounded-card p-6">
        <div className="flex items-center justify-between mb-4">
          <h2 className="text-sm font-mono uppercase tracking-wide text-stone">Strategies in this account</h2>
          <button
            onClick={() => setShowSleeveForm(!showSleeveForm)}
            className="text-xs border border-pine text-pine px-3 py-1.5 rounded-btn hover:bg-pine hover:text-on-dark transition-colors"
          >
            + Apply strategy
          </button>
        </div>

        {showSleeveForm && (
          <form onSubmit={handleCreateSleeve} className="mb-4 p-4 bg-mist/30 rounded-btn space-y-3">
            <div>
              <label className="text-xs text-stone block mb-1">Strategy</label>
              <select
                required
                value={strategyId}
                onChange={(e) => setStrategyId(e.target.value)}
                className="w-full border border-stone/30 rounded-btn px-2 py-1.5 text-sm focus:outline-none focus:border-pine"
              >
                <option value="">Select a strategy…</option>
                {strategies?.map((s) => (
                  <option key={s.id} value={s.id}>{s.name}</option>
                ))}
              </select>
            </div>
            {formError && <p className="text-loss text-xs">{formError}</p>}
            <div className="flex gap-2">
              <button type="submit" disabled={createSleeve.isPending}
                className="px-3 py-1.5 bg-pine text-on-dark text-xs rounded-btn disabled:opacity-50">
                {createSleeve.isPending ? 'Creating…' : 'Apply'}
              </button>
              <button type="button" onClick={() => setShowSleeveForm(false)} className="text-stone text-xs">Cancel</button>
            </div>
          </form>
        )}

        <QueryState query={sleevesQuery} error="Could not load this account's strategies.">
          <DataTable
            columns={sleeveCols}
            rows={sleevesQuery.data ?? []}
            getKey={(r) => r.id}
            emptyMessage="No strategy applied yet. Its trades and holdings are kept under a strategy; apply one to see them here."
          />
        </QueryState>
      </section>

      {/* Positions */}
      <section className="border border-stone/20 rounded-card p-6">
        <h2 className="text-sm font-mono uppercase tracking-wide text-stone mb-4">Positions (all strategies)</h2>
        <QueryState query={positionsQuery} error="Could not load the positions.">
        {positions && (
          <>
            <div className="flex gap-6 mb-4 text-sm font-mono">
              <span className="text-stone">Market value: <span className="text-summit-ink">{formatCurrency(positions.total_market_value)}</span></span>
              <span className={`${(positions.total_unrealized_gain ?? 0) >= 0 ? 'text-gain' : 'text-loss'}`}>
                Gain: {formatCurrency(positions.total_unrealized_gain)}
              </span>
            </div>
            <DataTable columns={posCols} rows={positions.positions} getKey={(r) => r.symbol} emptyMessage="No positions." />
          </>
        )}
        </QueryState>
      </section>
      <ImportDialog open={importing} onClose={() => setImporting(false)}
        door={{ kind: 'advisor', clientId: clientId!, accountId: accountId! }} accountName={account.name} />
    </div>
  )
}
