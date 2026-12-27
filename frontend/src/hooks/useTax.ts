import { useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { taxApi } from '@/api/endpoints/tax'
import type { TaxCarryoverSet, TaxYearResponse } from '@/api/types'
import { usePreviewClient } from './usePortal'

const key = (year: number, asClient?: string) => ['portal', 'tax', year, asClient] as const

/** Who the viewer files with for the year, the accounts on the return and the carried loss. */
export function useTaxYear(year: number) {
  const asClient = usePreviewClient()
  return useQuery({ queryKey: key(year, asClient), queryFn: () => taxApi.year(year, asClient) })
}

/** What the accounts on the viewer's return have recorded for the year, as the custodians report it. */
export function useTaxSoFar(year: number) {
  const asClient = usePreviewClient()
  return useQuery({ queryKey: ['portal', 'tax', 'so-far', year, asClient], queryFn: () => taxApi.soFar(year, asClient) })
}

/** What the accounts on this year's return hold at a loss today, and the wash-sale watch. */
export function useTaxLosses() {
  const asClient = usePreviewClient()
  return useQuery({ queryKey: ['portal', 'tax', 'losses', asClient], queryFn: () => taxApi.losses(asClient) })
}

/**
 * Propose, confirm or withdraw a joint return, and enter or clear the carried loss.
 * Never sent from a preview: the server refuses it, and the screen shows no buttons there.
 */
export function useTaxChanges(year: number) {
  const qc = useQueryClient()
  const asClient = usePreviewClient()
  const onSuccess = (data: TaxYearResponse) => qc.setQueryData(key(year, asClient), data)
  return {
    propose: useMutation({ mutationFn: (partnerId: string) => taxApi.propose({ tax_year: year, partner_id: partnerId }), onSuccess }),
    confirm: useMutation({ mutationFn: (returnId: string) => taxApi.confirm(returnId), onSuccess }),
    withdraw: useMutation({ mutationFn: (returnId: string) => taxApi.withdraw(returnId), onSuccess }),
    setCarryover: useMutation({ mutationFn: (body: Omit<TaxCarryoverSet, 'tax_year'>) => taxApi.setCarryover({ ...body, tax_year: year }), onSuccess }),
    clearCarryover: useMutation({ mutationFn: () => taxApi.clearCarryover(year), onSuccess }),
  }
}
