import { useEffect, useRef, useState } from 'react'
import { createPortal } from 'react-dom'
import type { PortalScope } from '@/api/endpoints/portal'
import { usePeriodDrivers } from '@/hooks/usePortal'
import { formatSignedDollars } from '@/lib/formatters'

/** How long the pointer rests on a figure before its summary is asked for. */
const REST_MS = 300
/** Room the summary needs below its figure, or it opens above. */
const ROOM = 240

/**
 * A period's Gain / loss figure. Where the period moved enough to be worth it (the row's
 * `explain`), resting the pointer on the figure, focusing it or tapping it opens one or two
 * sentences on what drove it. The answer is asked for only then, and kept. A flat period's
 * figure is plain text: nothing is said about it.
 */
export function PeriodDriversCell({ text, explain, scope, start, end, tone }: {
  text: string; explain: boolean; scope: PortalScope; start: string; end: string; tone: string
}) {
  const [open, setOpen] = useState(false)
  const [asked, setAsked] = useState(false)
  const [place, setPlace] = useState<{ top?: number; bottom?: number; right: number } | null>(null)
  const button = useRef<HTMLButtonElement>(null)
  const timer = useRef<number>()
  const query = usePeriodDrivers(scope, start, end, asked)

  const placeUnder = () => {
    const rect = button.current?.getBoundingClientRect()
    if (!rect) return
    const right = Math.max(8, window.innerWidth - rect.right)
    // Below the figure where there is room for it, else above it.
    setPlace(window.innerHeight - rect.bottom > ROOM
      ? { top: rect.bottom + 6, right }
      : { bottom: window.innerHeight - rect.top + 6, right })
  }
  const show = () => {
    placeUnder()
    setAsked(true)
    setOpen(true)
  }
  const hide = () => { window.clearTimeout(timer.current); setOpen(false) }

  useEffect(() => {
    if (!open) return
    const close = (e: Event) => {
      if (e instanceof KeyboardEvent && e.key !== 'Escape') return
      if (e.type === 'pointerdown' && button.current?.contains(e.target as Node)) return
      hide()
    }
    // Focusing the figure can scroll the page or the table's box: the summary follows it.
    window.addEventListener('scroll', placeUnder, true)
    window.addEventListener('keydown', close)
    window.addEventListener('pointerdown', close)
    return () => {
      window.removeEventListener('scroll', placeUnder, true)
      window.removeEventListener('keydown', close)
      window.removeEventListener('pointerdown', close)
    }
  }, [open])

  if (!explain) return <span className={tone}>{text}</span>

  const d = query.data
  const body = query.isError
    ? <p>Could not say what drove it just now.</p>
    : !d ? <p className="text-stone">Looking at what moved it…</p>
    : !d.available || !d.lines.length ? <p>{d.summary ?? d.reason ?? 'Nothing to say about this period.'}</p>
    : (
      <div className="flex flex-col gap-[8px]">
        {d.summary && <p className="font-semibold">{d.summary}</p>}
        <ul className="flex flex-col gap-[6px]">
          {d.lines.map((line) => (
            <li key={line.label} className="flex flex-col">
              <span className="flex justify-between gap-[12px]">
                <span>{line.label}</span>
                <span className={`font-mono tabular-nums ${line.amount < 0 ? 'text-loss' : 'text-gain'}`}>{formatSignedDollars(line.amount)}</span>
              </span>
              {line.why && <span className="text-[13px] text-stone">{line.why}</span>}
            </li>
          ))}
        </ul>
      </div>
    )

  return (
    <>
      <button ref={button} type="button" aria-expanded={open}
        className={`${tone} underline decoration-dotted underline-offset-4 cursor-help`}
        onMouseEnter={() => { timer.current = window.setTimeout(show, REST_MS) }}
        onMouseLeave={hide}
        onFocus={show} onBlur={hide}
        onClick={show}>
        {text}
      </button>
      {open && place && createPortal(
        <div role="tooltip" style={place}
          className="fixed z-50 w-[min(340px,calc(100vw-16px))] rounded-[12px] border border-line bg-surface p-[14px] text-left font-sans text-[14px] leading-relaxed text-summit-ink shadow-lg">
          {body}
        </div>,
        document.body,
      )}
    </>
  )
}
