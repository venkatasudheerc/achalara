import { keepPreviousData, useMutation, useQuery, useQueryClient } from '@tanstack/react-query'
import { useSearchParams } from 'react-router-dom'
import type { LotMethod, RelativeCreate } from '@/api/types'
import {
  portalApi,
  type PerformanceFilters, type PortalScope, type PositionFilters, type RealizedFilters, type ActivityFilters,
} from '@/api/endpoints/portal'

/**
 * The client an admin or advisor is previewing (`?as=<clientId>` on any portal URL),
 * or undefined for a client looking at their own portal.
 */
export function usePreviewClient(): string | undefined {
  const [params] = useSearchParams()
  return params.get('as') ?? undefined
}

export function usePortalAccounts() {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'accounts', asClient],
    queryFn: () => portalApi.accounts(asClient),
    staleTime: 5 * 60_000,
  })
}

/** Where the viewer's figures come from: their Plaid logins, and others' feeding accounts in view. */
export function usePortalConnections() {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'connections', asClient],
    queryFn: () => portalApi.connections(asClient),
  })
}

/** Next best actions and insights. Supplementary: a failure leaves the Dashboard as it is. */
export function usePortalInsights(filters: PortalScope) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'insights', as_client, filters],
    queryFn: () => portalApi.insights({ ...filters, as_client }),
    placeholderData: keepPreviousData,
    // Live prices feed some of them, so they follow the page's own clock.
    refetchInterval: 5 * 60_000,
    refetchOnWindowFocus: true,
  })
}

/** What is behind an account's record health. Asked for only when the viewer opens the details. */
export function useRecordGaps(accountId: string, enabled: boolean) {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'record-gaps', accountId, asClient],
    queryFn: () => portalApi.recordGaps(accountId, asClient),
    enabled,
  })
}

export function usePortalHome(filters: PortalScope) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'home', as_client, filters],
    queryFn: () => portalApi.home({ ...filters, as_client }),
    placeholderData: keepPreviousData,
    // Value and the day's change are live, so the page keeps itself current.
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  })
}

export function usePortalOverview(filters: PortalScope) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'overview', as_client, filters],
    queryFn: () => portalApi.overview({ ...filters, as_client }),
    placeholderData: keepPreviousData,
  })
}

export function usePortalPositions(filters: PositionFilters) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'positions', as_client, filters],
    queryFn: () => portalApi.positions({ ...filters, as_client }),
    placeholderData: keepPreviousData,
    // Prices here are live, so the page keeps itself current while it is open.
    refetchInterval: 60_000,
    refetchOnWindowFocus: true,
  })
}

export function usePortalActivity(filters: ActivityFilters) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'activity', as_client, filters],
    queryFn: () => portalApi.activity({ ...filters, as_client }),
    placeholderData: keepPreviousData,
  })
}

export function usePortalRealized(filters: RealizedFilters) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'realized', as_client, filters],
    queryFn: () => portalApi.realized({ ...filters, as_client }),
    placeholderData: keepPreviousData,
  })
}

export function usePortalPerformance(filters: PerformanceFilters, enabled = true) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'performance', as_client, filters],
    queryFn: () => portalApi.performance({ ...filters, as_client }),
    placeholderData: keepPreviousData,
    enabled,
  })
}

/**
 * What drove one period's gain or loss. Asked for only once a row's figure is opened
 * (`enabled`), and kept: opening the same row again asks nothing until the page reloads.
 */
export function usePeriodDrivers(scope: PortalScope, start: string, end: string, enabled: boolean) {
  const as_client = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'period-drivers', as_client, scope, start, end],
    queryFn: () => portalApi.periodDrivers({ ...scope, as_client, start_date: start, end_date: end }),
    enabled,
    staleTime: Infinity,
  })
}

/** The client's own named groups of accounts. */
export function usePortalGroups() {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'groups', asClient],
    queryFn: () => portalApi.groups(asClient),
    staleTime: 5 * 60_000,
  })
}

/** Create, rename, refill or delete a group; the list is fetched again after each. */
export function useGroupChanges() {
  const qc = useQueryClient()
  // In a preview the changes are the previewed client's, as the list is.
  const asClient = usePreviewClient()
  const refresh = () => qc.invalidateQueries({ queryKey: ['portal', 'groups'] })
  return {
    create: useMutation({
      mutationFn: (v: { name: string; accountIds?: string[] }) => portalApi.createGroup(v.name, v.accountIds, asClient),
      onSuccess: refresh,
    }),
    rename: useMutation({
      mutationFn: (v: { id: string; name: string }) => portalApi.updateGroup(v.id, { name: v.name }, asClient),
      onSuccess: refresh,
    }),
    setAccounts: useMutation({
      mutationFn: (v: { id: string; accountIds: string[] }) => portalApi.setGroupAccounts(v.id, v.accountIds, asClient),
      onSuccess: refresh,
    }),
    remove: useMutation({ mutationFn: (id: string) => portalApi.deleteGroup(id, asClient), onSuccess: refresh }),
  }
}

/** Which lots one sale of the viewer's own account closed, as the brokerage's lot
 * details say. The sale's lots are matched again, so the realised lists refresh. */
export function useSetSaleLotMethod() {
  const asClient = usePreviewClient()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { accountId: string; saleId: string; method: LotMethod }) =>
      portalApi.setSaleLotMethod(v.accountId, v.saleId, v.method, asClient),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ['portal', 'realized'] })
      qc.invalidateQueries({ queryKey: ['portal', 'home'] })
    },
  })
}

/** Give one of the viewer's own accounts a name of their own, or clear it. */
export function useRenameAccount() {
  const asClient = usePreviewClient()
  const qc = useQueryClient()
  return useMutation({
    mutationFn: (v: { accountId: string; displayName: string }) =>
      portalApi.renameAccount(v.accountId, v.displayName, asClient),
    onSuccess: () => qc.invalidateQueries({ queryKey: ['portal', 'accounts'] }),
  })
}

/** The viewer's spouse and minors, with whether each has a login. */
export function usePortalRelatives(enabled = true) {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'relatives', asClient],
    queryFn: () => portalApi.relatives(asClient),
    enabled,
  })
}

/** Add a spouse or a minor; invite one to sign in. */
export function useRelativeChanges() {
  const asClient = usePreviewClient()
  const qc = useQueryClient()
  // A new relative changes which accounts are in view as well as the list.
  const refresh = () => qc.invalidateQueries({ queryKey: ['portal'] })
  return {
    add: useMutation({
      mutationFn: (body: RelativeCreate) => portalApi.addRelative(body, asClient),
      onSuccess: refresh,
    }),
    invite: useMutation({
      mutationFn: (v: { relativeId: string; email?: string }) => portalApi.inviteRelative(v.relativeId, v.email, asClient),
      onSuccess: () => qc.invalidateQueries({ queryKey: ['portal', 'relatives'] }),
    }),
  }
}

/** Everyone connected to the viewer, and who sees what. */
export function usePortalPeople(enabled = true) {
  const asClient = usePreviewClient()
  return useQuery({ queryKey: ['portal', 'people', asClient], queryFn: () => portalApi.people(asClient), enabled })
}

/** One account's owners and who else sees it. */
export function useAccountSharing(accountId: string | null) {
  const asClient = usePreviewClient()
  return useQuery({
    queryKey: ['portal', 'sharing', asClient, accountId],
    queryFn: () => portalApi.sharing(accountId as string, asClient),
    enabled: !!accountId,
  })
}

/** Share, stop sharing, change owner, hold for a minor, hand over, stop seeing. Each refreshes what depends on it. */
export function useSharingChanges() {
  const asClient = usePreviewClient()
  const qc = useQueryClient()
  // Who sees what changes the accounts in view as well as the sharing lists.
  const refresh = () => qc.invalidateQueries({ queryKey: ['portal'] })
  return {
    share: useMutation({ mutationFn: (v: { accountId: string; personId?: string; advisor?: boolean }) =>
      portalApi.share(v.accountId, v, asClient), onSuccess: refresh }),
    unshare: useMutation({ mutationFn: (v: { accountId: string; personId?: string; advisor?: boolean }) =>
      portalApi.unshare(v.accountId, v, asClient), onSuccess: refresh }),
    setOwners: useMutation({ mutationFn: (v: { accountId: string; ownerIds: string[]; keepView: boolean }) =>
      portalApi.setOwners(v.accountId, v.ownerIds, v.keepView, asClient), onSuccess: refresh }),
    holdFor: useMutation({ mutationFn: (v: { accountId: string; minorId: string | null }) =>
      portalApi.holdFor(v.accountId, v.minorId, asClient), onSuccess: refresh }),
    handOver: useMutation({ mutationFn: (v: { accountId: string; keepView: boolean }) =>
      portalApi.handOver(v.accountId, v.keepView, asClient), onSuccess: refresh }),
    stopSeeing: useMutation({ mutationFn: (accountId: string) => portalApi.stopSeeing(accountId, asClient), onSuccess: refresh }),
    makePrivate: useMutation({ mutationFn: () => portalApi.makePrivate(asClient), onSuccess: refresh }),
    dismissNotice: useMutation({ mutationFn: () => portalApi.dismissNotice(asClient), onSuccess: refresh }),
  }
}
