import { keepPreviousData, useQuery } from '@tanstack/react-query'
import { researchApi, type AssetClassPeriod } from '@/api/endpoints/research'

// Market data changes once a night, so answers are kept for ten minutes.
const FRESH = 10 * 60_000

export function useResearchWeek() {
  return useQuery({ queryKey: ['research', 'week'], queryFn: researchApi.thisWeek, staleTime: FRESH })
}

export function useIndexContributors(index: string) {
  return useQuery({
    queryKey: ['research', 'contributors', index], queryFn: () => researchApi.indexContributors(index),
    staleTime: FRESH, retry: false, placeholderData: keepPreviousData,
  })
}

export function useResearchMonth() {
  return useQuery({ queryKey: ['research', 'month'], queryFn: researchApi.thisMonth, staleTime: FRESH })
}

export function useResearchOutlook(month?: number) {
  return useQuery({ queryKey: ['research', 'outlook', month], queryFn: () => researchApi.outlook(month), staleTime: FRESH })
}

export function useCalendarGrid(params: { symbol: string; start_year?: number; end_year?: number; stat: 'mean' | 'median' }) {
  return useQuery({
    queryKey: ['research', 'calendar', params], queryFn: () => researchApi.calendar(params),
    staleTime: FRESH, placeholderData: keepPreviousData, enabled: params.symbol.length > 0,
  })
}

/** Every index on file, US and Indian; it changes only when an index is added. */
/** The engine's published macro scores; it publishes each weekday evening. */
/** How the 18 asset classes have moved together: monthly figures, so an hour is fresh enough. */
export function useAssetClasses(period: AssetClassPeriod) {
  return useQuery({ queryKey: ['research', 'asset-classes', period], queryFn: () => researchApi.assetClasses(period), staleTime: 60 * 60_000 })
}

export function useStocksAndTreasuries() {
  return useQuery({ queryKey: ['research', 'stocks-and-treasuries'], queryFn: researchApi.stocksAndTreasuries, staleTime: 60 * 60_000 })
}

export function useEconomy() {
  return useQuery({ queryKey: ['research', 'economy'], queryFn: researchApi.economy, staleTime: 60 * 60_000 })
}

export function useIndices() {
  return useQuery({ queryKey: ['research', 'indices'], queryFn: researchApi.indices, staleTime: 24 * 60 * 60_000 })
}

export function useMonthGrid(params: { symbol: string; start_year?: number; end_year?: number }) {
  return useQuery({
    queryKey: ['research', 'month-grid', params], queryFn: () => researchApi.monthGrid(params),
    staleTime: FRESH, placeholderData: keepPreviousData, enabled: params.symbol.length > 0,
  })
}

export function useTopPerformers(params: { month: number; universe: string }) {
  return useQuery({ queryKey: ['research', 'top', params], queryFn: () => researchApi.topPerformers(params), staleTime: FRESH, placeholderData: keepPreviousData })
}

export function useSectorScorecard(params: { month: number; universe: string; compare?: string }) {
  return useQuery({ queryKey: ['research', 'sectors', params], queryFn: () => researchApi.sectors(params), staleTime: FRESH, placeholderData: keepPreviousData })
}

export function useSecuritySearch(q: string) {
  return useQuery({ queryKey: ['research', 'search', q], queryFn: () => researchApi.search(q), staleTime: FRESH, enabled: q.trim().length > 0 })
}

export function useSecurityProfile(symbol: string | null, month?: number) {
  return useQuery({
    queryKey: ['research', 'profile', symbol, month], queryFn: () => researchApi.profile(symbol as string, month),
    staleTime: FRESH, enabled: Boolean(symbol),
  })
}
