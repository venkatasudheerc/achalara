import { apiClient } from '../client'
import type { TaxCarryoverSet, TaxLosses, TaxReturnPropose, TaxYearResponse, TaxYearSoFar } from '../types'

const base = '/api/v1/portal/tax'

/** `asClient` is a staff preview: it reads; every write needs the client's own sign-in. */
const scope = (asClient?: string) => (asClient ? { as_client: asClient } : {})

export const taxApi = {
  year: (year: number, asClient?: string) =>
    apiClient.get<TaxYearResponse>(`${base}/returns`, { params: { year, ...scope(asClient) } }).then((r) => r.data),
  soFar: (year: number, asClient?: string) =>
    apiClient.get<TaxYearSoFar>(`${base}/so-far`, { params: { year, ...scope(asClient) } }).then((r) => r.data),
  losses: (asClient?: string) =>
    apiClient.get<TaxLosses>(`${base}/losses`, { params: scope(asClient) }).then((r) => r.data),
  propose: (body: TaxReturnPropose) =>
    apiClient.post<TaxYearResponse>(`${base}/returns`, body).then((r) => r.data),
  confirm: (returnId: string) =>
    apiClient.post<TaxYearResponse>(`${base}/returns/${returnId}/confirm`).then((r) => r.data),
  withdraw: (returnId: string) =>
    apiClient.post<TaxYearResponse>(`${base}/returns/${returnId}/withdraw`).then((r) => r.data),
  setCarryover: (body: TaxCarryoverSet) =>
    apiClient.put<TaxYearResponse>(`${base}/carryover`, body).then((r) => r.data),
  clearCarryover: (year: number) =>
    apiClient.delete<TaxYearResponse>(`${base}/carryover`, { params: { year } }).then((r) => r.data),
}
