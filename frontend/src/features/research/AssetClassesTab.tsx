import { useState } from 'react'
import { useAssetClasses } from '@/hooks/useResearch'
import type { RsAssetClasses } from '@/api/types'
import type { AssetClassPeriod } from '@/api/endpoints/research'
import { ErrorState } from '@/components/ErrorState'
import { useTheme } from '@/context/ThemeContext'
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

/** What the figures are based on, in a few words: the kind of returns and the dates. */
function basedOn(data: RsAssetClasses): string {
  return data.frequency === 'daily'
    ? `Based on daily returns, ${dayMonth(data.start)} to ${dayMonth(data.end, true)}.`
    : `Based on monthly returns, ${monthYear(data.first_month)} to ${monthYear(data.last_month)}.`
}

/** "How to read this" on this tab: one plain sentence. The answer's own notes stay in the API. */
const READING = ["Correlations change over time, and small differences between figures don't mean much, especially over short periods."]

/** Funds whose closing prices miss some dividends in years of the period (`dividends_missed`):
 *  their returns are known to be low, said under the table until the prices are corrected. */
function lowReturns(data: RsAssetClasses): string | null {
  const low = data.classes.filter((c) => c.dividends_missed.length > 0)
  if (low.length === 0) return null
  const list = (items: string[]) => items.length < 2 ? items.join('') : `${items.slice(0, -1).join(', ')} and ${items[items.length - 1]}`
  const funds = low.map((c) => `${c.symbol} (${list(c.dividends_missed.map(String))})`)
  return `* Known to be low: the closing prices of ${list(funds)} miss some of the ${low.length === 1 ? "fund's" : "funds'"} dividends in those years, as the fund companies' own figures show. Their correlations use the same prices.`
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

/** Six steps, one per band of the headline's words: blue for together, pink for opposite, never
 *  gain or loss. A figure takes the first step whose lower bound it reaches. */
type Step = { from: number; words: string; fill: string; ink: string }
const STEP_WORDS = ['Closely together (0.8+)', 'Mostly together', 'Somewhat together', 'Largely independent', 'Somewhat opposite', 'Opposite (below −0.5)']
const STEP_FROM = [0.8, 0.5, 0.2, -0.2, -0.5, -Infinity]
const STEP_COLOURS = {
  dark: [['#6E9BFF', '#0E1020'], ['#3A62C9', '#FFFFFF'], ['#2A437F', '#E6EBFA'], ['#262532', '#B9B7C8'], ['#64305D', '#F6E8F1'], ['#C0559F', '#FFFFFF']],
  light: [['#2350B8', '#FFFFFF'], ['#5F86DA', '#FFFFFF'], ['#C9D7F5', '#1B1A26'], ['#F1F0F5', '#6E6C7E'], ['#EFCBE2', '#1B1A26'], ['#A8327E', '#FFFFFF']],
}

function useSteps(): Step[] {
  const colours = STEP_COLOURS[useTheme().theme === 'dark' ? 'dark' : 'light']
  return colours.map(([fill, ink], k) => ({ from: STEP_FROM[k], words: STEP_WORDS[k], fill, ink }))
}

function CorrelationGrid({ data }: { data: RsAssetClasses }) {
  const steps = useSteps()
  const neutral = steps[3]
  const [hover, setHover] = useState<string | null>(null)
  const classes = data.classes
  // In a short window a figure inside the chance band is faded: luck alone could give it.
  // It is judged as shown (two places), so a square reading the band's own figure is not faded.
  const band = data.frequency === 'daily' ? data.chance_band : null
  const byChance = (v: number | null | undefined) =>
    band != null && v != null && Math.round(Math.abs(v) * 100) < Math.round(band * 100)
  // A faded square keeps a trace of its step's colour and the neutral step's figure colour.
  const faded = (fill: string) => `color-mix(in oklab, ${fill} 30%, ${neutral.fill})`
  const look = (v: number | null | undefined) => {
    if (v == null) return { background: 'transparent' }
    const step = steps.find((s) => v >= s.from) ?? neutral
    return byChance(v) ? { background: faded(step.fill), color: neutral.ink } : { background: step.fill, color: step.ink }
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
                          style={look(v)}>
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
        {steps.map((s) => (
          <span key={s.words} className="inline-flex items-center gap-[6px]">
            <span className="h-[14px] w-[22px] rounded-[3px]" style={{ background: s.fill }} />
            {s.words}
          </span>
        ))}
        {band != null && (
          <span className="inline-flex items-center gap-[6px]">
            <span className="h-[14px] w-[22px] rounded-[3px]" style={{ background: faded(steps[1].fill) }} />
            Faded: too weak to tell from chance over this period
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
              sub={`${against(data)}${basedOn(data)}`}>
              <CorrelationGrid data={data} />
              <HowToRead notes={READING} />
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
                        <td className={tdNum}>
                          <Pct value={daily ? c.period_return : c.annual_return} decimals={1} />
                          {/* Every row keeps the slot, so the figures stay aligned. */}
                          <span className="inline-block w-[8px] text-left text-stone">
                            {c.dividends_missed.length > 0 && <span aria-label="known to be low, see the note below">*</span>}
                          </span>
                        </td>
                        <td className={tdNum}>{(c.volatility * 100).toFixed(1)}%</td>
                        <td className={`${tdNum} text-stone`}>{monthYear(c.first_month)}</td>
                      </tr>
                    )),
                  ])}
                </tbody>
              </Box>
              {lowReturns(data) && <p className="mt-[12px] text-[13px] leading-[20px] text-stone">{lowReturns(data)}</p>}
            </Section>
          </div>
        )}
    </div>
  )
}
