import type { RsEconomyIndicator } from '@/api/types'

/** Display only: every figure and every signal here is the engine's, as published. */

export type AreaName = 'growth' | 'inflation' | 'policy' | 'conditions'

export const AREA_ORDER: AreaName[] = ['growth', 'inflation', 'policy', 'conditions']

/** Each area's two poles: what +1 and −1 stand for in that area. */
export const AREA: Record<AreaName, { title: string; minus: string; plus: string }> = {
  growth: { title: 'Growth', minus: 'weak', plus: 'strong' },
  inflation: { title: 'Inflation', minus: 'cool', plus: 'hot' },
  policy: { title: 'Monetary policy', minus: 'easy', plus: 'tight' },
  conditions: { title: 'Financial conditions', minus: 'loose', plus: 'stressed' },
}

/** Short names for the heatmap's rows; an indicator not named here shows what it describes. */
const SHORT: Record<string, string> = {
  real_gdp: 'Real GDP', payrolls: 'Payrolls', unemployment_rise: 'Unemployment rise',
  jobless_claims: 'Jobless claims', industrial_production: 'Industrial production',
  core_pce: 'Core PCE', cpi: 'CPI', breakeven_10y: '10-yr breakeven',
  real_policy_rate: 'Real policy rate', funds_change: 'Fed funds, 6-mo change', curve_10y_3m: '10-yr less 3-mo',
  financial_conditions: 'Chicago Fed NFCI', financial_stress: 'St. Louis Fed stress', credit_spread: 'Baa spread vs median',
}

export function shortName(i: Pick<RsEconomyIndicator, 'indicator' | 'describes'>): string {
  return SHORT[i.indicator] ?? i.describes.charAt(0).toUpperCase() + i.describes.slice(1)
}

export function sentence(text: string): string {
  return text.charAt(0).toUpperCase() + text.slice(1)
}

/** What a figure is measured in, for a chart's subtitle and the table. */
export const UNIT_WORDS: Record<string, string> = {
  pct: 'Per cent',
  pp: 'Percentage points',
  k: 'Thousands of jobs a month',
  index: 'Index, 0 is the long-run average',
}

export function figure(value: number | null | undefined, unit: string): string {
  if (value == null) return '—'
  const sign = value < 0 ? '−' : ''
  if (unit === 'pct') return `${sign}${Math.abs(value).toFixed(2)}%`
  if (unit === 'pp') return `${value > 0 ? '+' : sign}${Math.abs(value).toFixed(2)}`
  if (unit === 'k') return `${sign}${Math.round(Math.abs(value)).toLocaleString('en-US')}k`
  return `${sign}${Math.abs(value).toFixed(2)}`
}

export function score(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(2)}`
}

export function signalText(area: AreaName, signal: number | null | undefined): string {
  if (signal == null) return 'No figure'
  if (signal > 0) return `+1 ${AREA[area].plus}`
  if (signal < 0) return `−1 ${AREA[area].minus}`
  return '0 between'
}

export function monthYear(day: string | null | undefined): string {
  if (!day) return '—'
  return new Date(`${day}T00:00:00`).toLocaleDateString('en-US', { month: 'short', year: 'numeric' })
}

/** The period a figure covers: a quarter for GDP-like quarterly figures, else the month. */
export function period(observed: string | null | undefined, indicator: string): string {
  if (!observed) return '—'
  if (indicator === 'real_gdp') {
    const d = new Date(`${observed}T00:00:00`)
    return `Q${Math.floor(d.getMonth() / 3) + 1} ${d.getFullYear()}`
  }
  return monthYear(observed)
}

export function ordinal(n: number | null | undefined): string {
  if (n == null) return '—'
  const tail = n % 100 >= 11 && n % 100 <= 13 ? 'th' : ({ 1: 'st', 2: 'nd', 3: 'rd' } as Record<number, string>)[n % 10] ?? 'th'
  return `${n}${tail}`
}

/** The two thresholds in words, from which side is +1 (`up`). */
export function thresholds(i: RsEconomyIndicator, area: AreaName): { plus?: string; minus?: string } {
  const up = i.up !== false
  return {
    plus: i.plus_at != null ? `+1 ${AREA[area].plus} ${up ? '≥' : '≤'} ${figure(i.plus_at, i.unit)}` : undefined,
    minus: i.minus_at != null ? `−1 ${AREA[area].minus} ${up ? '≤' : '≥'} ${figure(i.minus_at, i.unit)}` : undefined,
  }
}

/** A chart's title states where the latest figure stands against its thresholds. */
export function takeaway(i: RsEconomyIndicator, area: AreaName): string {
  const name = shortName(i)
  const now = figure(i.value, i.unit)
  if (i.value == null) return `${name}: no figure published`
  if (i.signal != null && i.signal > 0) return `${name} at ${now}, past its +1 line (${AREA[area].plus})`
  if (i.signal != null && i.signal < 0) return `${name} at ${now}, past its −1 line (${AREA[area].minus})`
  return `${name} at ${now}, between its two lines`
}

/** The last published point of each calendar month, oldest first. */
export function monthEnds<T extends { day: string }>(points: T[]): T[] {
  const byMonth = new Map<string, T>()
  for (const p of points) byMonth.set(p.day.slice(0, 7), p)
  return [...byMonth.values()]
}

export const SOURCE =
  'Source: BEA, BLS, Federal Reserve, Chicago Fed and St. Louis Fed via FRED; Moody’s. Scores: the portfolio engine’s rules.'
