import { useState } from 'react'
import { useAssetClasses } from '@/hooks/useResearch'
import type { RsAssetClasses } from '@/api/types'
import type { AssetClassPeriod } from '@/api/endpoints/research'
import { ErrorState } from '@/components/ErrorState'
import { useSignalColours } from '@/features/macro/charts'
import { Box, HowToRead, Loading, Pct, Section, Segmented, notFound, td, tdNum, th, thNum, unavailable } from './ui'

/** How the 19 asset classes have moved together, from market data. Describes the past:
 *  which classes have moved as one and which apart, never what to hold. */

type Period = AssetClassPeriod

/** The long windows read monthly returns; 6, 3 and 1 months read daily ones (the answer's `frequency`). */
const PERIODS: { value: Period; label: string }[] = [
  { value: 'all', label: 'Since 2010' },
  { value: '3y', label: '3 years' },
  { value: '6m', label: '6 months' },
  { value: '3m', label: '3 months' },
  { value: '1m', label: '1 month' },
]

function corr(value: number | null | undefined): string {
  if (value == null) return '—'
  const shown = Math.abs(value) < 0.005 ? 0 : value
  return `${shown < 0 ? '−' : ''}${Math.abs(shown).toFixed(2)}`
}

/** Plain words for how closely two classes moved, by the size of their correlation. */
function together(value: number): string {
  if (value >= 0.8) return 'moved closely together'
  if (value >= 0.5) return 'mostly moved together'
  if (value >= 0.2) return 'moved somewhat together'
  if (value > -0.2) return 'moved largely independently'
  return 'tended to move in opposite directions'
}

function monthYear(month: string): string {
  return new Date(`${month}-01T00:00:00`).toLocaleDateString('en-US', { month: 'short', year: 'numeric' })
}

function dayMonth(day: string, year = false): string {
  return new Date(`${day}T00:00:00`).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(year ? { year: 'numeric' } : {}) })
}

/** What the figures are measured over, and for a short window how large a figure luck alone can give. */
function measuredOver(data: RsAssetClasses): string {
  const band = data.chance_band.toFixed(2)
  const chance = (span: string) => `Over ${span}, a figure between −${band} and +${band} could be chance alone; figures beyond it show a clear link.`
  if (data.frequency !== 'daily') {
    const over = `Correlations of monthly total returns over ${data.months} months, ${monthYear(data.first_month)} to ${monthYear(data.last_month)}.`
    // Since 2010 the band is narrow (±0.14) and says little; over 3 years it is wide enough to matter.
    return data.period === '3y' ? `${over} ${chance(`${data.months} months`)}` : over
  }
  return `Correlations of daily total returns over ${data.observations} trading days, ${dayMonth(data.start)} to ${dayMonth(data.end, true)}. `
    + chance(`${data.observations} trading days`)
}

/** The answer in one line, from the stocks' own average; the cross-class figures go beneath it. */
function headline(data: RsAssetClasses): string {
  const stocks = data.between.find((p) => p.a === 'stocks' && p.b === 'stocks')
  return stocks
    ? `Stocks ${together(stocks.average)} (${corr(stocks.average)} on average)`
    : 'How the asset classes moved together'
}

/** US large cap against long-term Treasuries and gold, the two figures most asked of this grid. */
function against(data: RsAssetClasses): string {
  const at = new Map(data.classes.map((c, k) => [c.symbol, k]))
  const cell = (b: string) => {
    const i = at.get('SPY'), j = at.get(b)
    return i == null || j == null ? null : data.matrix[i][j]
  }
  const parts = [['long-term Treasuries', cell('TLT')], ['gold', cell('GLD')]]
    .filter(([, v]) => v != null)
    .map(([name, v]) => `${name} ${corr(v as number)}`)
  return parts.length ? `With US large cap: ${parts.join(', ')}. ` : ''
}

function CorrelationGrid({ data }: { data: RsAssetClasses }) {
  const c = useSignalColours()
  const [hover, setHover] = useState<string | null>(null)
  const classes = data.classes
  // In a short window a figure inside the chance band is faded: luck alone could give it.
  // It is judged as shown (two places), so a square reading the band's own figure is not faded.
  const band = data.frequency === 'daily' ? data.chance_band : null
  const byChance = (v: number | null | undefined) =>
    band != null && v != null && Math.round(Math.abs(v) * 100) < Math.round(band * 100)
  const fill = (v: number | null | undefined) => {
    if (v == null) return 'transparent'
    const share = Math.round(Math.min(1, Math.abs(v)) * (byChance(v) ? 25 : 100))
    return `color-mix(in oklab, ${v >= 0 ? c.plus : c.minus} ${share}%, ${c.zero})`
  }
  const familyStart = (k: number) => k > 0 && classes[k].family !== classes[k - 1].family
  return (
    <div className="flex flex-col gap-[12px]">
      <div className="min-h-[22px] text-[13px] text-summit-ink" aria-live="polite">
        {hover ?? <span className="text-stone">Point at a square for the pair and its figure.</span>}
      </div>
      <div className="overflow-x-auto">
        <table className="border-separate" style={{ borderSpacing: 2 }}>
          <thead>
            <tr>
              <th className="sticky left-0 z-[1] bg-surface" />
              {classes.slice(0, -1).map((col, k) => (
                <th key={col.symbol} scope="col" title={col.label}
                  className={`px-0 pb-[6px] align-bottom text-[11px] font-medium text-stone font-mono w-[40px] min-w-[40px] ${familyStart(k) ? 'pl-[6px]' : ''}`}>
                  {col.symbol}
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {classes.map((row, i) => i === 0 ? null : [
              familyStart(i) && <tr key={`${row.family}-gap`} aria-hidden><td className="h-[6px]" colSpan={classes.length} /></tr>,
              <tr key={row.symbol}>
                <th scope="row" className="sticky left-0 z-[1] bg-surface pr-[12px] text-left text-[13px] font-normal text-summit-ink whitespace-nowrap">
                  <span className="hidden md:inline">{row.label} </span>
                  <span className="font-mono text-[11px] text-stone" title={row.label}>{row.symbol}</span>
                </th>
                {classes.slice(0, -1).map((col, j) => {
                  const v = data.matrix[i][j]
                  const shown = j < i  // each pair once, below the diagonal
                  const words = `${row.label} and ${col.label}: ${corr(v)}${byChance(v) ? ', could be chance' : ''}`
                  return (
                    <td key={col.symbol} className={`p-0 ${familyStart(j) ? 'pl-[6px]' : ''}`}>
                      {shown ? (
                        <div tabIndex={0} aria-label={words} onMouseEnter={() => setHover(words)} onFocus={() => setHover(words)}
                          onMouseLeave={() => setHover(null)} onBlur={() => setHover(null)}
                          className="h-[28px] w-[40px] rounded-[4px] flex items-center justify-center font-mono text-[11px] leading-none"
                          style={{ background: fill(v), color: v != null && Math.abs(v) >= 0.55 && !byChance(v) ? c.on : c.ink }}>
                          {corr(v)}
                        </div>
                      ) : <div className="h-[28px] w-[40px]" />}
                    </td>
                  )
                })}
              </tr>,
            ])}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap items-center gap-x-[16px] gap-y-[6px] text-[13px] text-stone">
        <span className="inline-flex items-center gap-[6px]">
          <span className="h-[14px] w-[28px] rounded-[3px]" style={{ background: `linear-gradient(90deg, ${c.minus}, ${c.zero}, ${c.plus})` }} />
          −1 moved opposite · 0 unrelated · +1 moved together
        </span>
        {band != null && (
          <span className="inline-flex items-center gap-[6px]">
            <span className="h-[14px] w-[14px] rounded-[3px]" style={{ background: `color-mix(in oklab, ${c.plus} 10%, ${c.zero})` }} />
            Faded: between −{band.toFixed(2)} and +{band.toFixed(2)}, could be chance
          </span>
        )}
      </div>
    </div>
  )
}

export function AssetClassesTab() {
  const [period, setPeriod] = useState<Period>('all')
  const q = useAssetClasses(period)
  const data = q.data
  const daily = data?.frequency === 'daily'
  return (
    <div className="flex flex-col gap-[24px]">
      <Segmented label="Period" value={period} onChange={setPeriod} options={PERIODS} />
      {q.isLoading ? <Section title="Loading…"><Loading rows={10} /></Section>
        : notFound(q.error) ? <Section title="Not enough history yet" sub={period.endsWith('m') ? "Too few days on which every class's fund has a close." : "Fewer than 12 months that every class's fund has on file."} />
        : q.isError || !data ? <ErrorState message={unavailable(q.error)} onRetry={() => q.refetch()} />
        : (
          <div className={`flex flex-col gap-[24px] ${q.isFetching ? 'opacity-70 transition-opacity' : ''}`}>
            <Section title={headline(data)}
              sub={`${against(data)}${measuredOver(data)} Each class is held through one fund.`}>
              <CorrelationGrid data={data} />
              <HowToRead notes={data.notes} />
            </Section>
            <Section title="Each class on its own"
              sub={daily
                ? `Return over the same ${data.observations} trading days, and volatility as a yearly rate, from daily total returns.`
                : `Yearly return and volatility over the same ${data.months} months, from monthly total returns.`}>
              <Box minWidth={640}>
                <thead><tr className="border-b border-stone/20">
                  <th className={th}>Class</th><th className={th}>Fund</th>
                  <th className={thNum}>{daily ? 'Return' : 'Yearly return'}</th><th className={thNum}>Volatility</th><th className={thNum}>History from</th>
                </tr></thead>
                <tbody>
                  {data.families.map((f) => [
                    <tr key={f.family}><th colSpan={5} scope="colgroup" className="px-[12px] pt-[14px] pb-[4px] text-left text-[13px] font-semibold text-summit-ink">{f.label}</th></tr>,
                    ...data.classes.filter((c) => c.family === f.family).map((c) => (
                      <tr key={c.symbol} className="border-t border-stone/10">
                        <td className={td}>{c.label}</td>
                        <td className={`${td} font-mono text-[14px] text-stone`}>{c.symbol}</td>
                        <td className={tdNum}><Pct value={daily ? c.period_return : c.annual_return} decimals={1} /></td>
                        <td className={tdNum}>{(c.volatility * 100).toFixed(1)}%</td>
                        <td className={`${tdNum} text-stone`}>{monthYear(c.first_month)}</td>
                      </tr>
                    )),
                  ])}
                </tbody>
              </Box>
            </Section>
          </div>
        )}
    </div>
  )
}
