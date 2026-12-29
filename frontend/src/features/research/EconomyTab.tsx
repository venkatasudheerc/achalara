import { useEffect, useMemo, useRef, useState, type MouseEvent } from 'react'
import { useEconomy } from '@/hooks/useResearch'
import type { RsEconomyArea, RsEconomyDay, RsEconomyIndicator } from '@/api/types'
import { useChartColours } from '@/context/ThemeContext'
import { formatDate } from '@/lib/formatters'
import { ErrorState } from '@/components/ErrorState'
import { HowToRead, Loading, Section, td, tdNum, th, thNum } from './ui'

/** The engine's macro scores, as it publishes them each weekday: Achalara shows them and
 *  works none out. Summary first (four areas); each area's indicators a click away. */

type AreaName = 'growth' | 'inflation' | 'policy' | 'conditions'

const AREA: Record<AreaName, { title: string; low: string; high: string }> = {
  growth: { title: 'Growth', low: 'weak', high: 'strong' },
  inflation: { title: 'Inflation', low: 'cool', high: 'hot' },
  policy: { title: 'Monetary policy', low: 'easy', high: 'tight' },
  conditions: { title: 'Financial conditions', low: 'loose', high: 'stressed' },
}

function monthYear(day: string | null | undefined): string {
  if (!day) return '—'
  const d = new Date(`${day}T00:00:00`)
  return d.toLocaleDateString('en-US', { month: 'short', year: 'numeric' })
}

function figure(value: number | null | undefined, unit: string): string {
  if (value == null) return '—'
  if (unit === 'pct') return `${value.toFixed(2)}%`
  if (unit === 'pp') return `${value >= 0 ? '+' : '−'}${Math.abs(value).toFixed(2)} pt`
  if (unit === 'k') return `${Math.round(value).toLocaleString('en-US')}k`
  return value.toFixed(2)
}

function score(value: number | null | undefined): string {
  if (value == null) return '—'
  return `${value > 0 ? '+' : value < 0 ? '−' : ''}${Math.abs(value).toFixed(2)}`
}

function signalWord(area: AreaName, signal: number | null | undefined): string {
  if (signal == null) return 'no figure'
  if (signal > 0) return `+1 ${AREA[area].high}`
  if (signal < 0) return `−1 ${AREA[area].low}`
  return '0 between'
}

/** Where a score sits between its two poles, -1 to +1, on a neutral track: a score is not
 *  a gain or a loss, so it wears neither colour. */
function Meter({ value, area }: { value: number | null | undefined; area: AreaName }) {
  const colours = useChartColours()
  const at = value == null ? null : ((Math.max(-1, Math.min(1, value)) + 1) / 2) * 100
  return (
    <div className="flex flex-col gap-[6px]" aria-hidden>
      <div className="relative h-[8px] rounded-full bg-stone/15">
        <div className="absolute left-1/2 top-[-3px] h-[14px] w-[2px] bg-stone/40" />
        {at != null && (
          <div className="absolute top-1/2 h-[14px] w-[14px] -translate-x-1/2 -translate-y-1/2 rounded-full border-[2px] border-surface"
            style={{ left: `${at}%`, background: colours.primary }} />
        )}
      </div>
      <div className="flex justify-between text-[12px] text-stone">
        <span>{AREA[area].low}</span><span>{AREA[area].high}</span>
      </div>
    </div>
  )
}

type Point = { day: string; value: number | null }

/** One series over time with its two threshold lines, and a crosshair on hover. */
function HistoryLine({ points, lines, label, format, domain }: {
  points: Point[]; lines: { at: number; label: string }[]; label: string
  format: (v: number) => string; domain?: [number, number]
}) {
  const colours = useChartColours()
  const [hover, setHover] = useState<number | null>(null)
  // Drawn at the width it has, at a fixed height, so text stays its own size on any screen.
  const box = useRef<HTMLDivElement>(null)
  const [W, setW] = useState(640)
  useEffect(() => {
    if (!box.current) return
    const watch = new ResizeObserver(([e]) => setW(Math.max(280, Math.round(e.contentRect.width))))
    watch.observe(box.current)
    return () => watch.disconnect()
  }, [])
  const shown = points.filter((p) => p.value != null) as { day: string; value: number }[]
  const H = 200, L = 52, R = 12, T = 12, B = 28
  const values = [...shown.map((p) => p.value), ...lines.map((l) => l.at)]
  const [lo, hi] = domain ?? [Math.min(...values), Math.max(...values)]
  const pad = (hi - lo || 1) * 0.08
  const y0 = domain ? lo : lo - pad, y1 = domain ? hi : hi + pad
  const x = (i: number) => L + (shown.length < 2 ? 0 : (i / (shown.length - 1)) * (W - L - R))
  const y = (v: number) => T + ((y1 - v) / (y1 - y0 || 1)) * (H - T - B)
  if (shown.length < 2) return <p ref={box} className="text-[14px] text-stone">Not enough published days to draw a line yet.</p>
  const path = shown.map((p, i) => `${i ? 'L' : 'M'}${x(i).toFixed(1)},${y(p.value).toFixed(1)}`).join('')
  const years = [...new Set(shown.map((p) => p.day.slice(0, 4)))]
  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const box = e.currentTarget.getBoundingClientRect()
    const at = ((e.clientX - box.left) / box.width) * W
    const i = Math.round(((at - L) / (W - L - R)) * (shown.length - 1))
    setHover(Math.max(0, Math.min(shown.length - 1, i)))
  }
  const h = hover != null ? shown[hover] : null
  return (
    <div className="relative" ref={box}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img" aria-label={label}
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {lines.map((l) => (
          <g key={l.label}>
            <line x1={L} x2={W - R} y1={y(l.at)} y2={y(l.at)} stroke={colours.zero} strokeWidth={1} strokeDasharray="4 4" />
            <text x={L + 6} y={y(l.at) - 5} fontSize={11} fill={colours.axis}
              stroke="rgb(var(--surface))" strokeWidth={3} paintOrder="stroke">{l.label}</text>
          </g>
        ))}
        {[y0, y1].map((v) => (
          <text key={v} x={L - 8} y={y(v) + 4} textAnchor="end" fontSize={11} fill={colours.axis}>{format(v)}</text>
        ))}
        {years.filter((_, i) => i % Math.ceil(years.length / 6) === 0).map((yr) => {
          const i = shown.findIndex((p) => p.day.startsWith(yr))
          return <text key={yr} x={x(i)} y={H - 8} textAnchor="middle" fontSize={11} fill={colours.axis}>{yr}</text>
        })}
        <path d={path} fill="none" stroke={colours.primary} strokeWidth={2} strokeLinejoin="round" />
        {h && (
          <g>
            <line x1={x(hover!)} x2={x(hover!)} y1={T} y2={H - B} stroke={colours.axis} strokeWidth={1} />
            <circle cx={x(hover!)} cy={y(h.value)} r={4} fill={colours.primary} stroke="rgb(var(--surface))" strokeWidth={2} />
          </g>
        )}
      </svg>
      {h && (
        <div className="pointer-events-none absolute top-0 right-0 rounded-[8px] border border-stone/25 bg-surface px-[10px] py-[6px] text-[13px] shadow-sm">
          <span className="text-stone">{formatDate(h.day)}</span>{' '}
          <span className="font-mono">{format(h.value)}</span>
        </div>
      )}
    </div>
  )
}

function Figures({ rows, format }: { rows: Point[]; format: (v: number) => string }) {
  return (
    <details>
      <summary className="cursor-pointer text-[14px] text-pine">Show the figures</summary>
      <div className="mt-[8px] max-h-[260px] overflow-y-auto">
        <table className="w-full">
          <thead><tr><th className={th}>Published</th><th className={thNum}>Figure</th></tr></thead>
          <tbody>
            {[...rows].reverse().map((r) => (
              <tr key={r.day} className="border-t border-stone/15">
                <td className={td}>{formatDate(r.day)}</td>
                <td className={tdNum}>{r.value == null ? '—' : format(r.value)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </details>
  )
}

function IndicatorRow({ indicator, area }: { indicator: RsEconomyIndicator; area: AreaName }) {
  const [open, setOpen] = useState(false)
  const format = (v: number) => figure(v, indicator.unit)
  const lines = [
    indicator.plus_at != null && { at: indicator.plus_at, label: `+1 ${AREA[area].high}: ${format(indicator.plus_at)}` },
    indicator.minus_at != null && { at: indicator.minus_at, label: `−1 ${AREA[area].low}: ${format(indicator.minus_at)}` },
  ].filter(Boolean) as { at: number; label: string }[]
  const points = indicator.history.map((p) => ({ day: p.day, value: p.value ?? null }))
  return (
    <li className="border-t border-stone/15">
      <button type="button" onClick={() => setOpen(!open)} aria-expanded={open}
        className="w-full text-left py-[12px] px-[4px] hover:bg-mist/50 grid grid-cols-[1fr_auto] md:grid-cols-[1fr_110px_100px_130px] gap-x-[16px] gap-y-[4px] items-baseline">
        <span className="text-[15px] text-summit-ink">
          <span className="text-stone mr-[6px]">{open ? '▾' : '▸'}</span>{indicator.describes}
        </span>
        <span className="font-mono text-[15px] text-right">{figure(indicator.value, indicator.unit)}</span>
        <span className="text-[14px] text-stone md:text-[15px] col-start-1 md:col-start-auto pl-[18px] md:pl-0">
          {monthYear(indicator.observed)}
        </span>
        <span className="text-[14px] md:text-[15px] text-right md:text-left">{signalWord(area, indicator.signal)}</span>
      </button>
      {open && (
        <div className="flex flex-col gap-[12px] px-[4px] pb-[20px]">
          <p className="text-[14px] text-stone">{indicator.how}. Rule: {indicator.rule}.</p>
          <HistoryLine points={points} lines={lines} format={format}
            label={`${indicator.describes} on each day the engine published, with its two thresholds`} />
          <Figures rows={points} format={format} />
        </div>
      )}
    </li>
  )
}

function AreaDetail({ area, history }: { area: RsEconomyArea; history: RsEconomyDay[] }) {
  const name = area.area as AreaName
  const points = history.map((d) => ({ day: d.day, value: (d[name] as number | null | undefined) ?? null }))
  const shown = area.indicators.filter((i) => i.signal != null).length
  return (
    <Section
      title={`${AREA[name].title}: ${area.word ?? 'no score'} (${score(area.score)})`}
      sub={`The average of ${shown} of its ${area.indicators.length} indicators' signals. Open an indicator to see how it moved.`}>
      <HistoryLine points={points} domain={[-1, 1]} format={score}
        lines={[{ at: 0.5, label: AREA[name].high }, { at: -0.5, label: AREA[name].low }]}
        label={`${AREA[name].title} score on each day the engine published, from −1 to +1`} />
      <div>
        <div className="hidden md:grid grid-cols-[1fr_110px_100px_130px] gap-x-[16px] px-[4px] pb-[8px] text-[13px] font-medium text-stone">
          <span>Indicator</span><span className="text-right">Figure</span><span>Period</span><span>Signal</span>
        </div>
        <ul>{area.indicators.map((i) => <IndicatorRow key={i.indicator} indicator={i} area={name} />)}</ul>
      </div>
    </Section>
  )
}

export function EconomyTab() {
  const q = useEconomy()
  const [open, setOpen] = useState<AreaName | null>(null)
  const areas = useMemo(() => new Map((q.data?.areas ?? []).map((a) => [a.area as AreaName, a])), [q.data])
  if (q.isLoading) return <Loading rows={6} />
  if (q.isError || !q.data) return <ErrorState message="The economy page could not be loaded." onRetry={() => q.refetch()} />
  const data = q.data
  if (!data.published) {
    return (
      <Section title="Not published yet" sub="The portfolio engine publishes these scores each weekday evening. None is on file yet.">
        <HowToRead notes={data.notes} />
      </Section>
    )
  }
  const said = (Object.keys(AREA) as AreaName[])
    .map((n) => `${AREA[n].title.toLowerCase()} ${areas.get(n)?.word ?? 'not scored'}`)
    .join(', ')
  const detail = open ? areas.get(open) : undefined
  return (
    <div className="flex flex-col gap-[24px]">
      <Section
        title="Where the economy stands"
        sub={`As known on ${formatDate(data.known_by)}: ${said}.${data.in_recession != null
          ? ` ${data.in_recession ? 'An official recession is on record' : 'No official recession on record'} for ${monthYear(data.recession_month)}.` : ''}`}>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-4 gap-[16px]">
          {(Object.keys(AREA) as AreaName[]).map((n) => {
            const a = areas.get(n)
            const chosen = open === n
            return (
              <button key={n} type="button" onClick={() => setOpen(chosen ? null : n)} aria-expanded={chosen}
                className={`text-left rounded-[12px] border p-[18px] flex flex-col gap-[14px] transition-colors ${chosen ? 'border-pine bg-mist/60' : 'border-stone/25 hover:border-stone/50'}`}>
                <div className="flex items-baseline justify-between gap-[8px]">
                  <span className="text-[15px] text-stone">{AREA[n].title}</span>
                  <span className="font-mono text-[14px] text-stone">{score(a?.score)}</span>
                </div>
                <span className="font-display text-[28px] leading-none text-summit-ink capitalize">{a?.word ?? 'not scored'}</span>
                <Meter value={a?.score} area={n} />
                <span className="text-[13px] text-pine">{chosen ? 'Hide the indicators' : `See its ${a?.indicators.length ?? 0} indicators`}</span>
              </button>
            )
          })}
        </div>
        <HowToRead notes={[...data.notes, `Published ${formatDate(data.day)}; the history starts ${formatDate(data.history[0]?.day)}.`]} />
      </Section>
      {detail && <AreaDetail area={detail} history={data.history} />}
    </div>
  )
}
