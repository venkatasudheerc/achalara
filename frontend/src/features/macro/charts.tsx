import { useEffect, useRef, useState, type MouseEvent } from 'react'
import type { RsEconomyDay, RsEconomyIndicator } from '@/api/types'
import { useChartColours, useTheme } from '@/context/ThemeContext'
import { formatDate } from '@/lib/formatters'
import { AREA, monthEnds, monthYear, score, shortName, signalText, type AreaName } from './format'

/** The two poles of a signal: neither gain nor loss, since +1 is "hot" as often as "strong".
 *  Validated against the new look's surfaces (white, #1A1925), light and dark. */
/** A signal's look, in neutral tones: +1 strong, hot, tight and stressed are not alike, so no hue
 *  stands for a direction. +1 is a filled square, −1 an outlined one, 0 a faint one; each carries its glyph. */
export function useSignalColours() {
  const dark = useTheme().theme === 'dark'
  return dark
    ? { mark: '#B9B7C8', zero: '#3A3850', ink: '#F1F0F7', on: '#14131C' }
    : { mark: '#5B5970', zero: '#E4E2EC', ink: '#1B1A26', on: '#FFFFFF' }
}

export function signalLook(c: ReturnType<typeof useSignalColours>, s: number | null | undefined) {
  if (s == null) return { background: 'transparent', color: c.ink, border: `1px dashed ${c.zero}` }
  if (s > 0) return { background: c.mark, color: c.on, border: `1.5px solid ${c.mark}` }
  if (s < 0) return { background: 'transparent', color: c.ink, border: `1.5px solid ${c.mark}` }
  return { background: c.zero, color: c.ink, border: `1.5px solid ${c.zero}` }
}

/** The width a chart has, so it is drawn at its own size and its text never scales. */
function useWidth(min = 260) {
  const box = useRef<HTMLDivElement>(null)
  const [width, setWidth] = useState(560)
  useEffect(() => {
    if (!box.current) return
    const watch = new ResizeObserver(([e]) => setWidth(Math.max(min, Math.round(e.contentRect.width))))
    watch.observe(box.current)
    return () => watch.disconnect()
  }, [min])
  return { box, width }
}

const ms = (day: string) => Date.parse(`${day}T00:00:00Z`)

type Point = { day: string; value: number }

function quantile(sorted: number[], q: number) {
  const at = (sorted.length - 1) * q
  const below = Math.floor(at)
  return sorted[below] + (sorted[Math.min(below + 1, sorted.length - 1)] - sorted[below]) * (at - below)
}

/** A scale set by where a figure usually sits (5th to 95th percentile), its thresholds and its
 *  latest, so one extreme spell (spring 2020) does not flatten the rest. What falls outside is
 *  named: the lowest and highest beyond the scale, each with its day. */
function scaleFor(pts: Point[], lines: number[]) {
  const sorted = pts.map((p) => p.value).sort((a, b) => a - b)
  const latest = pts[pts.length - 1].value
  const core = [quantile(sorted, 0.05), quantile(sorted, 0.95), ...lines, latest]
  let lo = Math.min(...core), hi = Math.max(...core)
  const room = (hi - lo || 1) * 0.35
  // The room past the usual range stops at the figure's own extremes, but never cuts a threshold off.
  lo = Math.min(Math.max(sorted[0], lo - room), ...lines)
  hi = Math.max(Math.min(sorted[sorted.length - 1], hi + room), ...lines)
  // The drawn axis has a little padding; only a figure beyond it is off the scale.
  const pad = (hi - lo || 1) * 0.08
  const min = pts.reduce((a, b) => (b.value < a.value ? b : a))
  const max = pts.reduce((a, b) => (b.value > a.value ? b : a))
  return { lo, hi, pad, low: min.value < lo - pad ? min : null, high: max.value > hi + pad ? max : null }
}

function shown(points: { day: string; value?: number | null }[]): Point[] {
  return points.filter((p) => p.value != null) as Point[]
}

/** A trend line for the table: the last ten years, the band between the thresholds shaded. */
export function Sparkline({ indicator, latestDay }: { indicator: RsEconomyIndicator; latestDay: string }) {
  const colours = useChartColours()
  const from = ms(latestDay) - 3653 * 864e5
  const pts = shown(indicator.history).filter((p) => ms(p.day) >= from)
  const W = 120, H = 32, P = 3
  if (pts.length < 2) return <span className="text-[13px] text-stone">—</span>
  const lines = [indicator.plus_at, indicator.minus_at].filter((v): v is number => v != null)
  const { lo, hi } = scaleFor(pts, lines)
  const t0 = ms(pts[0].day), t1 = ms(pts[pts.length - 1].day)
  const x = (d: string) => P + ((ms(d) - t0) / (t1 - t0 || 1)) * (W - 2 * P)
  const y = (v: number) => P + ((hi - Math.max(lo, Math.min(hi, v))) / (hi - lo || 1)) * (H - 2 * P)
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.day).toFixed(1)},${y(p.value).toFixed(1)}`).join('')
  const band = lines.length === 2 ? [Math.min(...lines), Math.max(...lines)] : null
  const last = pts[pts.length - 1]
  return (
    <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img"
      aria-label={`${shortName(indicator)} over the last ten years`}>
      {band && <rect x={P} width={W - 2 * P} y={y(band[1])} height={Math.max(1, y(band[0]) - y(band[1]))} fill={colours.grid} />}
      {lines.length === 1 && <line x1={P} x2={W - P} y1={y(lines[0])} y2={y(lines[0])} stroke={colours.zero} strokeDasharray="3 3" />}
      <path d={path} fill="none" stroke={colours.primary} strokeWidth={1.5} strokeLinejoin="round" />
      <circle cx={x(last.day)} cy={y(last.value)} r={2.5} fill={colours.primary} />
    </svg>
  )
}

/** One series over time, its thresholds dashed, the latest figure labelled at the line's end,
 *  and a crosshair on hover. Time runs to scale, so daily and monthly points sit where they fall. */
export function TimeLine({ points, lines, label, format, domain, height = 220 }: {
  points: { day: string; value?: number | null }[]
  lines: { at: number; label: string }[]
  label: string
  format: (v: number) => string
  domain?: [number, number]
  height?: number
}) {
  const colours = useChartColours()
  const { box, width: W } = useWidth()
  const [hover, setHover] = useState<number | null>(null)
  const pts = shown(points)
  const H = height, L = 48, R = 64, T = 14, B = 26
  if (pts.length < 2) return <div ref={box} className="text-[14px] text-stone">Not enough published days to draw a line yet.</div>
  const { lo, hi, pad, low, high } = domain
    ? { lo: domain[0], hi: domain[1], pad: 0, low: null, high: null }
    : scaleFor(pts, lines.map((l) => l.at))
  const y0 = lo - pad, y1 = hi + pad
  const t0 = ms(pts[0].day), t1 = ms(pts[pts.length - 1].day)
  const x = (d: string) => L + ((ms(d) - t0) / (t1 - t0 || 1)) * (W - L - R)
  const y = (v: number) => T + ((y1 - Math.max(y0, Math.min(y1, v))) / (y1 - y0 || 1)) * (H - T - B)
  // Threshold tags, moved apart when the two lines sit close together.
  // The upper line's tag sits above it, the lower's below, so close lines keep their tags apart.
  const tags = lines.map((l) => ({ ...l, at: y(l.at) })).sort((a, b) => a.at - b.at)
    .map((l, k) => ({ ...l, at: k === 0 ? l.at - 4 : l.at + 13 }))
  const path = pts.map((p, i) => `${i ? 'L' : 'M'}${x(p.day).toFixed(1)},${y(p.value).toFixed(1)}`).join('')
  const firstYear = Number(pts[0].day.slice(0, 4)) + 1, lastYear = Number(pts[pts.length - 1].day.slice(0, 4))
  const step = Math.max(1, Math.ceil((lastYear - firstYear + 1) / Math.max(2, Math.floor((W - L - R) / 70))))
  const years: number[] = []
  for (let yr = firstYear; yr <= lastYear; yr += step) years.push(yr)
  const last = pts[pts.length - 1]
  const onMove = (e: MouseEvent<SVGSVGElement>) => {
    const r = e.currentTarget.getBoundingClientRect()
    const at = t0 + ((e.clientX - r.left - L) / (W - L - R)) * (t1 - t0)
    let best = 0
    pts.forEach((p, i) => { if (Math.abs(ms(p.day) - at) < Math.abs(ms(pts[best].day) - at)) best = i })
    setHover(best)
  }
  const h = hover != null ? pts[hover] : null
  return (
    <div className="relative" ref={box}>
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img" aria-label={label}
        onMouseMove={onMove} onMouseLeave={() => setHover(null)}>
        {[y0, (y0 + y1) / 2, y1].map((v) => (
          <g key={v}>
            <line x1={L} x2={W - R} y1={y(v)} y2={y(v)} stroke={colours.grid} strokeWidth={1} />
            <text x={L - 8} y={y(v) + 4} textAnchor="end" fontSize={11} fill={colours.axis}>{format(v)}</text>
          </g>
        ))}
        {lines.map((l) => (
          <line key={l.label} x1={L} x2={W - R} y1={y(l.at)} y2={y(l.at)} stroke={colours.axis} strokeWidth={1} strokeDasharray="4 4" />
        ))}
        {tags.map((l) => (
          <text key={l.label} x={L + 6} y={l.at} fontSize={11} fontWeight={600} fill={colours.axis}
            stroke="rgb(var(--surface))" strokeWidth={3} paintOrder="stroke">{l.label}</text>
        ))}
        {years.map((yr) => {
          const at = x(`${yr}-01-01`)
          return <text key={yr} x={at} y={H - 7} textAnchor="middle" fontSize={11} fill={colours.axis}>{yr}</text>
        })}
        <path d={path} fill="none" stroke={colours.primary} strokeWidth={2} strokeLinejoin="round" />
        <circle cx={x(last.day)} cy={y(last.value)} r={3.5} fill={colours.primary} stroke="rgb(var(--surface))" strokeWidth={2} />
        <text x={x(last.day) + 8} y={y(last.value) + 4} fontSize={12} fontWeight={600} fill={colours.primary}
          fontFamily="ui-monospace, SFMono-Regular, Menlo, monospace">{format(last.value)}</text>
        {h && (
          <g>
            <line x1={x(h.day)} x2={x(h.day)} y1={T} y2={H - B} stroke={colours.axis} strokeWidth={1} />
            <circle cx={x(h.day)} cy={y(h.value)} r={4} fill={colours.primary} stroke="rgb(var(--surface))" strokeWidth={2} />
          </g>
        )}
      </svg>
      {h && (
        <div className="pointer-events-none absolute top-0 left-[56px] z-[1] rounded-[8px] border border-stone/25 bg-surface px-[10px] py-[6px] text-[13px] shadow-sm">
          <span className="text-stone">{formatDate(h.day)}</span>{' '}
          <span className="font-mono">{format(h.value)}</span>
        </div>
      )}
      {(low || high) && (
        <p className="mt-[4px] text-[12px] text-stone">
          Off the scale, drawn at its edge:{low && <> a low of <span className="font-mono">{format(low.value)}</span> in {monthYear(low.day)}</>}
          {low && high && ' and'}{high && <> a high of <span className="font-mono">{format(high.value)}</span> in {monthYear(high.day)}</>}.
        </p>
      )}
    </div>
  )
}

/** Every indicator's signal at each month end: +1, 0 or −1, each cell also carrying its glyph. */
export function SignalHeatmap({ rows, months = 24 }: {
  rows: { area: AreaName; indicator: RsEconomyIndicator }[]
  months?: number
}) {
  const c = useSignalColours()
  const [hover, setHover] = useState<string | null>(null)
  const all = monthEnds(rows.flatMap((r) => r.indicator.history).sort((a, b) => a.day.localeCompare(b.day)))
  const columns = all.slice(-months).map((p) => p.day.slice(0, 7))
  const cellOf = (i: RsEconomyIndicator) => {
    const byMonth = new Map(monthEnds(i.history).map((p) => [p.day.slice(0, 7), p]))
    return columns.map((m) => byMonth.get(m))
  }
  let lastArea: AreaName | null = null
  return (
    <div className="flex flex-col gap-[12px]">
      <div className="min-h-[22px] text-[13px] text-summit-ink" aria-live="polite">{hover ?? <span className="text-stone">Point at a cell for its month and figure.</span>}</div>
      <div className="overflow-x-auto">
        <table className="border-separate" style={{ borderSpacing: 2 }}>
          <thead>
            <tr>
              <th className="sticky left-0 bg-surface" />
              {columns.map((m, k) => (
                <th key={m} scope="col" className="px-0 pb-[4px] text-[11px] font-normal text-stone w-[26px] min-w-[26px]">
                  {m.endsWith('-01') || k === 0 ? <span className="block whitespace-nowrap">{m.slice(0, 4)}</span> : ''}
                  <span className="block">{new Date(`${m}-01T00:00:00`).toLocaleDateString('en-US', { month: 'narrow' })}</span>
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(({ area, indicator }) => {
              const heading = area !== lastArea
              lastArea = area
              return [
                heading && (
                  <tr key={`${area}-head`}>
                    <th colSpan={columns.length + 1} scope="colgroup"
                      className="sticky left-0 bg-surface text-left pt-[10px] pb-[2px] text-[12px] font-semibold uppercase tracking-[0.04em] text-stone">
                      {AREA[area].title}
                    </th>
                  </tr>
                ),
                <tr key={indicator.indicator}>
                  <th scope="row" className="sticky left-0 z-[1] bg-surface pr-[12px] text-left text-[13px] font-normal text-summit-ink whitespace-nowrap">
                    {shortName(indicator)}
                  </th>
                  {cellOf(indicator).map((p, k) => {
                    const s = p?.signal
                    const words = `${shortName(indicator)}, ${monthYear(`${columns[k]}-01`)}: ${p ? signalText(area, s) : 'not published'}`
                    return (
                      <td key={columns[k]} className="p-0">
                        <div tabIndex={0} aria-label={words} onMouseEnter={() => setHover(words)} onFocus={() => setHover(words)}
                          onMouseLeave={() => setHover(null)} onBlur={() => setHover(null)}
                          className="h-[24px] w-[26px] rounded-[4px] flex items-center justify-center text-[12px] font-semibold leading-none outline-offset-1"
                          style={signalLook(c, p ? s : null)}>
                          {s == null ? '' : s > 0 ? '+' : s < 0 ? '−' : '·'}
                        </div>
                      </td>
                    )
                  })}
                </tr>,
              ]
            })}
          </tbody>
        </table>
      </div>
      <div className="flex flex-wrap gap-x-[20px] gap-y-[6px] text-[13px] text-stone">
        {[
          { s: 1, words: '+1: strong, hot, tight or stressed' },
          { s: 0, words: '0: between the two lines' },
          { s: -1, words: '−1: weak, cool, easy or loose' },
        ].map((k) => (
          <span key={k.s} className="inline-flex items-center gap-[6px]">
            <span className="h-[14px] w-[14px] rounded-[3px] inline-flex items-center justify-center text-[10px] font-semibold"
              style={signalLook(c, k.s)}>{k.s > 0 ? '+' : k.s < 0 ? '−' : '·'}</span>
            {k.words}
          </span>
        ))}
      </div>
    </div>
  )
}

/** Growth's score against inflation's at each month end, the path joined, the latest marked. */
export function GrowthInflationTrail({ history, months = 24 }: { history: RsEconomyDay[]; months?: number }) {
  const colours = useChartColours()
  const { box, width } = useWidth(280)
  const [hover, setHover] = useState<number | null>(null)
  const pts = monthEnds(history).filter((d) => d.growth != null && d.inflation != null).slice(-months) as
    (RsEconomyDay & { growth: number; inflation: number })[]
  const W = Math.min(width, 560), H = Math.min(W, 420), M = 36
  const x = (g: number) => M + ((g + 1) / 2) * (W - 2 * M)
  const y = (i: number) => M + ((1 - i) / 2) * (H - 2 * M)
  if (pts.length < 2) return <div ref={box} className="text-[14px] text-stone">Not enough month ends published yet.</div>
  const path = pts.map((p, k) => `${k ? 'L' : 'M'}${x(p.growth).toFixed(1)},${y(p.inflation).toFixed(1)}`).join('')
  const last = pts[pts.length - 1]
  const h = hover != null ? pts[hover] : null
  const corner = { fontSize: 12, fill: colours.axis, fillOpacity: 0.75 }
  return (
    <div ref={box} className="relative">
      <svg width={W} height={H} viewBox={`0 0 ${W} ${H}`} className="block" role="img"
        aria-label={`Growth score against inflation score at each of the last ${pts.length} month ends`}>
        <rect x={M} y={M} width={W - 2 * M} height={H - 2 * M} fill="none" stroke={colours.grid} />
        <line x1={x(0)} x2={x(0)} y1={M} y2={H - M} stroke={colours.zero} />
        <line x1={M} x2={W - M} y1={y(0)} y2={y(0)} stroke={colours.zero} />
        {[
          { x: M + 8, y: M + 16, anchor: 'start' as const, words: ['Weak growth,', 'hot inflation'] },
          { x: W - M - 8, y: M + 16, anchor: 'end' as const, words: ['Strong growth,', 'hot inflation'] },
          { x: M + 8, y: H - M - 24, anchor: 'start' as const, words: ['Weak growth,', 'cool inflation'] },
          { x: W - M - 8, y: H - M - 24, anchor: 'end' as const, words: ['Strong growth,', 'cool inflation'] },
        ].map((q) => (
          <text key={q.words.join()} x={q.x} y={q.y} textAnchor={q.anchor} {...corner}>
            {q.words.map((w, k) => <tspan key={w} x={q.x} dy={k ? 15 : 0}>{w}</tspan>)}
          </text>
        ))}
        <text x={W / 2} y={H - 8} textAnchor="middle" fontSize={11} fill={colours.axis}>Growth score, −1 to +1 →</text>
        <text x={12} y={H / 2} textAnchor="middle" fontSize={11} fill={colours.axis} transform={`rotate(-90 12 ${H / 2})`}>Inflation score, −1 to +1 →</text>
        <path d={path} fill="none" stroke={colours.primary} strokeOpacity={0.45} strokeWidth={1.5} strokeLinejoin="round" />
        {pts.map((p, k) => (
          <circle key={p.day} cx={x(p.growth)} cy={y(p.inflation)} r={k === pts.length - 1 ? 6 : 4}
            fill={k === pts.length - 1 ? colours.primary : 'rgb(var(--surface))'} stroke={colours.primary} strokeWidth={1.5}
            fillOpacity={k === pts.length - 1 ? 1 : 0.3 + (0.7 * k) / pts.length}
            onMouseEnter={() => setHover(k)} onMouseLeave={() => setHover(null)} />
        ))}
        <text x={x(last.growth) + 10} y={y(last.inflation) + (y(last.inflation) < M + 44 ? 20 : -8)} fontSize={12} fontWeight={600} fill={colours.primary}>
          {monthYear(last.day)}
        </text>
        <text x={x(pts[0].growth) + 8} y={y(pts[0].inflation) + 16} fontSize={11} fill={colours.axis}>{monthYear(pts[0].day)}</text>
      </svg>
      {h && (
        <div className="pointer-events-none absolute top-0 right-0 rounded-[8px] border border-stone/25 bg-surface px-[10px] py-[6px] text-[13px] shadow-sm">
          <span className="text-stone">{monthYear(h.day)}</span>{' '}
          growth <span className="font-mono">{score(h.growth)}</span>, inflation <span className="font-mono">{score(h.inflation)}</span>
        </div>
      )}
    </div>
  )
}
