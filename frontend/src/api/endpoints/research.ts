import { apiClient } from '../client'
import type {
  RsCalendar, RsContributors, RsAssetClasses, RsEconomy, RsStocksTreasuries, RsIndices, RsMonth, RsMonthGrid, RsOutlook, RsProfile, RsSearch, RsSectors, RsTopPerformers, RsWeek,
} from '../types'

/** The asset classes' windows: monthly returns since 2010 or over 3 years, daily ones over 6, 3 or 1 months. */
export type AssetClassPeriod = 'all' | '3y' | '6m' | '3m' | '1m'

/** Market insights: read-only, the same for every signed-in user. */
export const researchApi = {
  thisWeek: () => apiClient.get<RsWeek>('/api/v1/research/this-week').then((r) => r.data),
  indexContributors: (index: string) =>
    apiClient.get<RsContributors>('/api/v1/research/index-contributors', { params: { index } }).then((r) => r.data),
  thisMonth: () => apiClient.get<RsMonth>('/api/v1/research/this-month').then((r) => r.data),
  outlook: (month?: number) =>
    apiClient.get<RsOutlook>('/api/v1/research/outlook', { params: { month } }).then((r) => r.data),
  calendar: (params: { symbol: string; start_year?: number; end_year?: number; stat: 'mean' | 'median' }) =>
    apiClient.get<RsCalendar>('/api/v1/research/calendar', { params }).then((r) => r.data),
  indices: () => apiClient.get<RsIndices>('/api/v1/research/indices').then((r) => r.data),
  economy: () => apiClient.get<RsEconomy>('/api/v1/research/economy').then((r) => r.data),
  assetClasses: (period: AssetClassPeriod) =>
    apiClient.get<RsAssetClasses>('/api/v1/research/asset-classes', { params: { period } }).then((r) => r.data),
  stocksAndTreasuries: () =>
    apiClient.get<RsStocksTreasuries>('/api/v1/research/stocks-and-treasuries').then((r) => r.data),
  monthGrid: (params: { symbol: string; start_year?: number; end_year?: number }) =>
    apiClient.get<RsMonthGrid>('/api/v1/research/month-grid', { params }).then((r) => r.data),
  topPerformers: (params: { month: number; universe: string }) =>
    apiClient.get<RsTopPerformers>('/api/v1/research/top-performers', { params: { ...params, limit: 50 } }).then((r) => r.data),
  sectors: (params: { month: number; universe: string; compare?: string }) =>
    apiClient.get<RsSectors>('/api/v1/research/sectors', { params }).then((r) => r.data),
  search: (q: string) =>
    apiClient.get<RsSearch>('/api/v1/research/securities', { params: { q, limit: 12 } }).then((r) => r.data),
  profile: (symbol: string, month?: number) =>
    apiClient.get<RsProfile>(`/api/v1/research/securities/${encodeURIComponent(symbol)}`, { params: { month } }).then((r) => r.data),
}
