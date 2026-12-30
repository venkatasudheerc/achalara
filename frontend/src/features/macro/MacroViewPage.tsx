import { useState, type MouseEvent, type ReactNode } from 'react'
import { flushSync } from 'react-dom'
import { useEconomy, useStocksAndTreasuries } from '@/hooks/useResearch'
import type { RsEconomy, RsEconomyArea, RsEconomyIndicator } from '@/api/types'
import { formatDate } from '@/lib/formatters'
import { ErrorState } from '@/components/ErrorState'
import { Skeleton } from '@/components/Skeleton'
import { HowToRead } from '@/features/research/ui'
import { GrowthInflationTrail, SignalHeatmap, Sparkline, TimeLine, signalLook, useSignalColours } from './charts'
import {
  AREA, AREA_ORDER, SOURCE, UNIT_WORDS, figure, monthEnds, monthYear, nearLine, openingSentence, ordinal,
  percentileYears, period, score, scoreChange, sentence, signalText, takeaway, thresholds, type AreaName,
} from './format'

/** Macro view: the portfolio engine's macro scores, as it publishes them each weekday.
 *  Achalara works none out. Summary first; every figure behind it a scroll or a click away. */

const anchor = (id: string) => `macro-${id}`

function Card({ title, sub, children, foot = SOURCE, id }: {
  title: ReactNode; sub?: ReactNode; children: ReactNode; foot?: ReactNode; id?: string
}) {
  return (
    <section id={id} className="bg-surface border border-stone/25 rounded-[14px] p-[20px] md:p-[24px] flex flex-col gap-[16px] min-w-0 scroll-mt-[80px]">
      <div className="flex flex-col gap-[4px]">
        <h2 className="font-display font-semibold text-[18px] md:text-[20px] leading-snug text-summit-ink">{title}</h2>
        {sub && <p className="text-[14px] text-stone">{sub}</p>}
      </div>
      {children}
      {foot && <p className="border-t border-stone/15 pt-[10px] text-[12px] text-stone">{foot}</p>}
    </section>
  )
}

function SignalTag({ area, i }: { area: AreaName; i: RsEconomyIndicator }) {
  const c = useSignalColours()
  const near = nearLine(i)
  const crossed = near?.words === 'Just crossed'
  return (
    <span className="inline-flex flex-col">
      <span className="inline-flex items-center gap-[6px] whitespace-nowrap text-[14px] text-summit-ink">
        <span aria-hidden className="h-[10px] w-[10px] rounded-[2px]" style={signalLook(c, i.signal)} />
        {signalText(area, i.signal)}
      </span>
      {i.signal_since && !crossed && <span className="text-[12px] text-stone pl-[16px] whitespace-nowrap">since {monthYear(i.signal_since)}</span>}
      {near && (
        <span className="text-[12px] font-medium text-summit-ink pl-[16px] whitespace-nowrap">
          {near.words} <span className="font-mono font-normal text-stone">({figure(near.line, i.unit)})</span>
        </span>
      )}
    </span>
  )
}

/** Where a score sits on the shared −1 to +1 axis: a neutral dot, since a score is not a gain or a loss. */
function Track({ value }: { value: number | null | undefined }) {
  const at = value == null ? null : ((Math.max(-1, Math.min(1, value)) + 1) / 2) * 100
  return (
    <div className="relative h-[24px]" aria-hidden>
      <div className="absolute inset-x-0 top-1/2 h-[4px] -translate-y-1/2 rounded-full bg-stone/15" />
      {[25, 75].map((x) => <div key={x} className="absolute top-1/2 h-[8px] w-px -translate-y-1/2 bg-stone/30" style={{ left: `${x}%` }} />)}
      <div className="absolute left-1/2 top-1/2 h-[14px] w-[2px] -translate-x-1/2 -translate-y-1/2 bg-stone/50" />
      {at != null && (
        <div className="absolute top-1/2 h-[16px] w-[16px] -translate-x-1/2 -translate-y-1/2 rounded-full bg-pine ring-[3px] ring-surface"
          style={{ left: `${at}%` }} />
      )}
    </div>
  )
}

/** Which version of the engine's rules the scores follow, and what that version changed. */
function rulesInUse(data: RsEconomy): string {
  const version = data.rules_version ?? 1
  const since = data.rules_since ? `, in use since ${formatDate(data.rules_since)}` : ''
  const change = data.rules_change && version > 1 ? `: ${data.rules_change}` : ''
  return `Scores from −1 to +1 under the engine's rules, version ${version}${since}${change}. Every month shown is scored under it.`
}

const capital = (w: string | null | undefined) => (w ? w.charAt(0).toUpperCase() + w.slice(1) : 'Not scored')

/** The four areas in one card, every track on the same −1 to +1 axis so their positions compare. */
function Scorecard({ data }: { data: RsEconomy }) {
  const recession = data.in_recession == null ? null
    : `NBER: ${data.in_recession ? 'a recession is' : 'no recession'} on record as of ${monthYear(data.recession_month)}.`
  const grid = 'md:grid md:grid-cols-[190px_72px_104px_minmax(0,1fr)_132px] md:items-center md:gap-x-[16px]'
  const track = 'grid grid-cols-[64px_minmax(0,1fr)_64px] items-center gap-x-[10px]'
  return (
    <Card title="Macro scorecard" sub={rulesInUse(data)} foot={recession}>
      <ul className="flex flex-col">
        {AREA_ORDER.map((name) => {
          const area = data.areas.find((a) => a.area === name)
          if (!area) return null
          return (
            <li key={name} className="border-t border-stone/15 first:border-t-0">
              <a href={`#${anchor(name)}`} aria-label={`${AREA[name].title}: ${score(area.score)}, ${capital(area.word)}`}
                className={`${grid} flex flex-col gap-[8px] py-[14px] px-[4px] -mx-[4px] rounded-[8px] no-underline hover:bg-mist/40`}>
                <span className="flex items-baseline gap-[12px] md:contents">
                  <span className="text-[15px] font-semibold text-summit-ink">{AREA[name].title}</span>
                  <span className="font-mono text-[20px] text-summit-ink md:text-right">{score(area.score)}</span>
                  <span className="text-[15px] text-summit-ink">{capital(area.word)}</span>
                </span>
                <span className={track}>
                  <span className="text-[12px] text-stone text-right">{AREA[name].minus}</span>
                  <Track value={area.score} />
                  <span className="text-[12px] text-stone">{AREA[name].plus}</span>
                </span>
                <span className="text-[12px] text-stone md:text-right">
                  {scoreChange(name, area.score_since, data.history) ?? ''}
                </span>
              </a>
            </li>
          )
        })}
        <li aria-hidden className={`${grid} hidden md:grid pt-[2px]`}>
          <span /><span /><span />
          <span className={track}>
            <span />
            <span className="relative h-[14px] text-[11px] font-mono text-stone">
              <span className="absolute left-0">−1</span>
              <span className="absolute left-1/2 -translate-x-1/2">0</span>
              <span className="absolute right-0">+1</span>
            </span>
            <span />
          </span>
          <span />
        </li>
      </ul>
    </Card>
  )
}

/** A percentile, with its years where the published history is shorter than ten. */
function pct(i: RsEconomyIndicator, day: string): string {
  if (i.percentile == null) return '—'
  const years = percentileYears(i, day)
  return years < 10 ? `${ordinal(i.percentile)} · ${years} yrs` : ordinal(i.percentile)
}

const th = 'px-[10px] py-[8px] text-[12px] font-medium text-stone text-left whitespace-nowrap'
const thNum = `${th} text-right`
const td = 'px-[10px] py-[10px] text-[14px] align-middle'
const tdNum = `${td} text-right font-mono whitespace-nowrap`

function ThresholdCell({ i, area }: { i: RsEconomyIndicator; area: AreaName }) {
  const t = thresholds(i, area)
  return (
    <span className="flex flex-col text-[12px] text-stone font-mono whitespace-nowrap">
      {t.plus && <span>{t.plus}</span>}
      {t.minus && <span>{t.minus}</span>}
    </span>
  )
}

/** The dense table: each indicator's latest figure against a month and a year ago, its place in ten
 *  years, its thresholds, its trend and its signal. On a phone, a block per indicator. */
function IndicatorTable({ data, reveal }: { data: RsEconomy; reveal: Reveal }) {
  const day = data.day ?? data.known_by ?? ''
  return (
    <Card title="The indicators behind the scores"
      sub="Each indicator gives +1, 0 or −1 by its two thresholds; an area's score is the average of its signals. Near the line: within a tenth of the distance between the two thresholds. Open an indicator's name for its chart.">
      <div className="hidden lg:block overflow-x-auto">
        <table className="w-full border-collapse min-w-[1040px]">
          <thead>
            <tr className="border-b border-stone/25">
              <th className={th}>Indicator</th><th className={th}>Period</th>
              <th className={thNum}>Latest</th><th className={thNum}>Month ago</th><th className={thNum}>Year ago</th>
              <th className={thNum}>10-yr percentile</th><th className={th}>Thresholds</th>
              <th className={th}>Last 10 years</th><th className={th}>Signal</th>
            </tr>
          </thead>
          {AREA_ORDER.map((name) => {
            const area = data.areas.find((a) => a.area === name)
            if (!area) return null
            return (
              <tbody key={name}>
                <tr>
                  <th colSpan={9} scope="colgroup" className="text-left pt-[16px] pb-[6px] px-[10px] text-[13px] font-semibold text-summit-ink border-b border-stone/15">
                    {AREA[name].title} <span className="font-mono font-normal text-stone">{score(area.score)}</span>
                  </th>
                </tr>
                {area.indicators.map((i) => (
                  <tr key={i.indicator} className="border-b border-stone/10">
                    <td className={td}>
                      <a href={`#${anchor(i.indicator)}`} onClick={(e) => reveal(e, name, anchor(i.indicator))} className="text-summit-ink hover:text-pine">{sentence(i.describes)}</a>
                      <span className="block text-[12px] text-stone">{UNIT_WORDS[i.unit] ?? i.unit}</span>
                    </td>
                    <td className={`${td} whitespace-nowrap text-stone`}>{period(i.observed, i.indicator)}</td>
                    <td className={`${tdNum} font-semibold`}>{figure(i.value, i.unit)}</td>
                    <td className={`${tdNum} text-stone`}>{figure(i.month_ago, i.unit)}</td>
                    <td className={`${tdNum} text-stone`}>{figure(i.year_ago, i.unit)}</td>
                    <td className={tdNum}>{pct(i, day)}</td>
                    <td className={td}><ThresholdCell i={i} area={name} /></td>
                    <td className={td}><Sparkline indicator={i} latestDay={day} /></td>
                    <td className={td}><SignalTag area={name} i={i} /></td>
                  </tr>
                ))}
              </tbody>
            )
          })}
        </table>
      </div>
      <div className="lg:hidden flex flex-col">
        {AREA_ORDER.map((name) => {
          const area = data.areas.find((a) => a.area === name)
          if (!area) return null
          return (
            <div key={name} className="flex flex-col">
              <h3 className="pt-[12px] pb-[6px] text-[13px] font-semibold text-summit-ink border-b border-stone/20">
                {AREA[name].title} <span className="font-mono font-normal text-stone">{score(area.score)}</span>
              </h3>
              <ul>
                {area.indicators.map((i) => (
                  <li key={i.indicator} className="border-b border-stone/10 py-[12px] flex flex-col gap-[8px]">
                    <div className="flex items-start justify-between gap-[12px]">
                      <a href={`#${anchor(i.indicator)}`} onClick={(e) => reveal(e, name, anchor(i.indicator))} className="text-[14px] text-summit-ink">{sentence(i.describes)}</a>
                      <span className="font-mono text-[15px] font-semibold whitespace-nowrap">{figure(i.value, i.unit)}</span>
                    </div>
                    <div className="flex items-center justify-between gap-[12px]">
                      <SignalTag area={name} i={i} />
                      <Sparkline indicator={i} latestDay={day} />
                    </div>
                    <dl className="grid grid-cols-4 gap-[8px] text-[12px]">
                      {[
                        ['Period', period(i.observed, i.indicator)],
                        ['Month ago', figure(i.month_ago, i.unit)],
                        ['Year ago', figure(i.year_ago, i.unit)],
                        ['10-yr pct.', pct(i, day)],
                      ].map(([k, v]) => (
                        <div key={k} className="flex flex-col"><dt className="text-stone">{k}</dt><dd className="font-mono">{v}</dd></div>
                      ))}
                    </dl>
                    <ThresholdCell i={i} area={name} />
                  </li>
                ))}
              </ul>
            </div>
          )
        })}
      </div>
    </Card>
  )
}

function Figures({ points, format }: { points: { day: string; value?: number | null }[]; format: (v: number) => string }) {
  return (
    <details>
      <summary className="cursor-pointer text-[13px] text-pine">Show the figures</summary>
      <div className="mt-[8px] max-h-[240px] overflow-y-auto">
        <table className="w-full">
          <thead><tr><th className={th}>Published</th><th className={thNum}>Figure</th></tr></thead>
          <tbody>
            {[...points].reverse().map((p) => (
              <tr key={p.day} className="border-t border-stone/15">
                <td className={td}>{formatDate(p.day)}</td>
                <td className={tdNum}>{p.value == null ? '—' : format(p.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

function IndicatorChart({ i, area }: { i: RsEconomyIndicator; area: AreaName }) {
  const format = (v: number) => figure(v, i.unit)
  const t = thresholds(i, area)
  const lines = [
    i.plus_at != null && t.plus && { at: i.plus_at, label: `+1 ${AREA[area].plus}` },
    i.minus_at != null && t.minus && { at: i.minus_at, label: `−1 ${AREA[area].minus}` },
  ].filter(Boolean) as { at: number; label: string }[]
  return (
    <Card id={anchor(i.indicator)} title={takeaway(i, area)}
      sub={`${sentence(i.describes)}. ${UNIT_WORDS[i.unit] ?? i.unit}; latest period ${period(i.observed, i.indicator)}. Dashed: ${[t.plus, t.minus].filter(Boolean).join('; ')}.`}
      foot={<>{i.how ? `${sentence(i.how)}. ` : ''}{SOURCE}</>}>
      <TimeLine points={i.history} lines={lines} format={format}
        label={`${sentence(i.describes)} on each day the engine published, with its thresholds`} />
      <Figures points={i.history} format={format} />
    </Card>
  )
}

function AreaSection({ area, data, open, onToggle }: { area: RsEconomyArea; data: RsEconomy; open: boolean; onToggle: (open: boolean) => void }) {
  const name = area.area as AreaName
  const change = scoreChange(name, area.score_since, data.history)
  const points = data.history.map((d) => ({ day: d.day, value: (d[name] as number | null | undefined) ?? null }))
  return (
    <div id={anchor(name)} className="flex flex-col gap-[16px] scroll-mt-[80px]">
      <h2 className="font-display font-semibold text-[22px] text-summit-ink pt-[8px]">
        {AREA[name].title} <span className="font-mono font-normal text-stone">{score(area.score)}</span>
      </h2>
      <div className="flex flex-col gap-[16px]">
        <Card title={`${AREA[name].title} score ${score(area.score)}${change ? `. ${change}` : ''}`}
          sub={`The average of its indicators' signals, −1 ${AREA[name].minus} to +1 ${AREA[name].plus}.`}>
          <TimeLine points={points} domain={[-1, 1]} format={score}
            lines={[{ at: 0, label: 'between' }]}
            label={`${AREA[name].title} score on each day the engine published, from −1 to +1`} />
        </Card>
      </div>
      <details open={open} onToggle={(e) => onToggle((e.currentTarget as HTMLDetailsElement).open)}>
        <summary className="cursor-pointer text-[14px] text-pine">
          {open ? 'Hide' : 'Show'} the {area.indicators.length} indicator charts
        </summary>
        {open && (
          <div className="mt-[16px] grid grid-cols-1 xl:grid-cols-2 gap-[16px]">
            {area.indicators.map((i) => <IndicatorChart key={i.indicator} i={i} area={name} />)}
          </div>
        )}
      </details>
    </div>
  )
}

const SHORT_AREA: Record<AreaName, string> = { growth: 'Growth', inflation: 'Inflation', policy: 'Policy', conditions: 'Conditions' }

/** Market data's rolling stock-bond correlation: a market fact beside the engine's inflation
 *  reading, since the usual offset between stocks and Treasuries has held less when inflation ran hot. */
function StocksAndTreasuries() {
  const q = useStocksAndTreasuries()
  const data = q.data
  const last = data?.points[data.points.length - 1]
  const day = (month: string) => {
    const [y, m] = month.split('-').map(Number)
    return new Date(Date.UTC(y, m, 0)).toISOString().slice(0, 10)
  }
  const sign = (v: number) => `${v > 0 ? '+' : v < 0 ? '−' : ''}${Math.abs(v).toFixed(2)}`
  return (
    <Card
      title={last?.correlation != null
        ? `Stocks and long-term Treasuries: ${sign(last.correlation)} over the 3 years to ${monthYear(day(last.month))}`
        : 'Stocks and long-term Treasuries'}
      sub="The correlation of SPY's and TLT's monthly total returns over each 36 months. Below 0, Treasuries tended to rise when stocks fell; above 0, the two tended to fall together."
      foot="Source: market data (Webull's adjusted closes; Yahoo's before them), total returns. Describes the past.">
      {q.isLoading ? <Skeleton className="h-[220px] w-full" />
        : q.isError || !data ? <ErrorState message="This chart could not be loaded." onRetry={() => q.refetch()} />
        : (
          <>
            <TimeLine points={data.points.map((p) => ({ day: day(p.month), value: p.correlation }))} domain={[-1, 1]}
              format={sign} lines={[{ at: 0, label: 'unrelated' }]}
              label="Rolling 36-month correlation of US stocks and long-term Treasuries, month by month" />
            <Figures points={data.points.map((p) => ({ day: day(p.month), value: p.correlation }))} format={sign} />
          </>
        )}
    </Card>
  )
}

/** The four area scores at each of the last twelve month ends: the trail's figures, and policy's
 *  and conditions' beside them. */
function ScoresByMonth({ history }: { history: RsEconomy['history'] }) {
  const months = monthEnds(history).slice(-12).reverse()
  return (
    <div className="overflow-x-auto">
      <table className="w-full border-collapse">
        <thead>
          <tr className="border-b border-stone/25">
            <th className={th}>Month end</th>
            {AREA_ORDER.map((a) => <th key={a} className={thNum}>{SHORT_AREA[a]}</th>)}
          </tr>
        </thead>
        <tbody>
          {months.map((d) => (
            <tr key={d.day} className="border-b border-stone/10">
              <td className={`${td} py-[6px] whitespace-nowrap text-stone`}>{monthYear(d.day)}</td>
              {AREA_ORDER.map((a) => <td key={a} className={`${tdNum} py-[6px]`}>{score(d[a] as number | null | undefined)}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  )
}

function Loading() {
  return (
    <div className="flex flex-col gap-[16px]">
      <Skeleton className="h-[40px] w-[280px]" />
      <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-[16px]">
        {AREA_ORDER.map((a) => <Skeleton key={a} className="h-[150px] w-full" />)}
      </div>
      <Skeleton className="h-[420px] w-full" />
    </div>
  )
}

export function MacroViewPage({ header }: { header?: ReactNode }) {
  const q = useEconomy()
  const data = q.data
  const known = data?.known_by
  return (
    <div className="w-full max-w-[1280px] mx-auto flex flex-col gap-[24px]">
      {header}
      <header className="flex flex-wrap items-end justify-between gap-[12px]">
        <div className="flex flex-col gap-[6px] max-w-[760px]">
          <h1 className="font-display font-semibold text-[30px] md:text-[36px] leading-tight text-summit-ink">Macro view</h1>
          <p className="text-[16px] text-stone">
            US growth, inflation, monetary policy and financial conditions, scored by rule. Describes; does not forecast.
          </p>
        </div>
        {known && (
          <p className="text-[13px] text-stone md:text-right">
            Data as of <span className="font-mono text-summit-ink">{formatDate(known)}</span>
            {/* The published time is an instant: shown as the viewer's own day, never its UTC date. */}
            {data?.published_at && <><br />Published {formatDate(data.published_at)}</>}
          </p>
        )}
      </header>
      {q.isLoading ? <Loading />
        : q.isError || !data ? <ErrorState message="The macro view could not be loaded." onRetry={() => q.refetch()} />
        : !data.published ? (
          <Card title="Not published yet" sub="The portfolio engine publishes these scores each weekday evening. None is on file yet." foot={null}>
            <HowToRead notes={data.notes} />
          </Card>
        ) : <Published data={data} />}
    </div>
  )
}

type Reveal = (e: MouseEvent<HTMLAnchorElement>, area: AreaName, id: string) => void

function Published({ data }: { data: RsEconomy }) {
  // The indicator charts start closed: the table already gives each figure. A link to one opens its area first.
  const [open, setOpen] = useState<Set<AreaName>>(new Set())
  const toggle = (name: AreaName, on: boolean) =>
    setOpen((now) => (now.has(name) === on ? now : new Set(on ? [...now, name] : [...now].filter((a) => a !== name))))
  const reveal: Reveal = (e, name, id) => {
    e.preventDefault()
    flushSync(() => toggle(name, true))
    document.getElementById(id)?.scrollIntoView({ behavior: 'smooth', block: 'start' })
  }
  const lead = openingSentence(data.areas)
  const rows = AREA_ORDER.flatMap((name) =>
    (data.areas.find((a) => a.area === name)?.indicators ?? []).map((indicator) => ({ area: name, indicator })))
  return (
    <>
      {lead && <p className="font-display text-[20px] md:text-[24px] leading-snug text-summit-ink">{lead}</p>}
      <Scorecard data={data} />
      <IndicatorTable data={data} reveal={reveal} />
      <Card title="Signals at each month end, the last two years"
        sub="Each row is an indicator, each column a month end, as the engine scored it with what was known then.">
        <SignalHeatmap rows={rows} />
      </Card>
      <Card title="Growth against inflation, the last two years"
        sub="Each dot is a month end: growth's score across, inflation's up. The filled dot is the latest.">
        <div className="grid grid-cols-1 lg:grid-cols-[minmax(0,560px)_minmax(0,1fr)] gap-[24px] items-start">
          <GrowthInflationTrail history={data.history} />
          <ScoresByMonth history={data.history} />
        </div>
      </Card>
      <StocksAndTreasuries />
      {AREA_ORDER.map((name) => {
        const area = data.areas.find((a) => a.area === name)
        return area ? <AreaSection key={name} area={area} data={data} open={open.has(name)} onToggle={(on) => toggle(name, on)} /> : null
      })}
      <HowToRead notes={[...data.notes, `The history starts ${formatDate(data.history[0]?.day)}; each point is scored with only what was published by its day.`]} />
    </>
  )
}

