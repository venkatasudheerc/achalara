import { useState } from 'react'
import { QueryState } from '@/components/QueryState'
import { useTaxLosses } from '@/hooks/useTax'
import type { TaxLosses, TaxLossHolding } from '@/api/types'
import { formatCurrency, formatDate, formatNumber, securityLabel } from '@/lib/formatters'
import { type TaxAccountName, useTaxAccountLabel } from './taxNames'

/**
 * "Losses you can use": what the accounts on this year's return hold at a loss today,
 * by how long it has been held, the wash-sale losses still carried in shares, and the
 * dates a purchase or a sale would be read against under the wash-sale rule.
 * Facts and dates only: nothing here says to sell or to buy.
 */
export function TaxLossesSection() {
  const query = useTaxLosses()
  return (
    <section aria-labelledby="losses" className="border border-line rounded-[20px] p-[24px] flex flex-col gap-[20px]">
      <h2 id="losses" className="font-display text-[20px]">Losses you can use</h2>
      <QueryState query={query} error="Could not load the holdings at a loss.">
        {query.data && <LossesBody data={query.data} />}
      </QueryState>
    </section>
  )
}

const money = (value: number) => (
  <span className={`font-mono tabular-nums ${value < 0 ? 'text-loss' : ''}`}>{formatCurrency(value)}</span>
)

function answer(d: TaxLosses): string {
  const total = d.short_term_loss + d.long_term_loss
  if (!d.holdings.length) return `Today no holding of shares or funds on this return is worth less than it cost.`
  const parts = [
    d.short_term_loss ? `${formatCurrency(-d.short_term_loss)} short-term` : '',
    d.long_term_loss ? `${formatCurrency(-d.long_term_loss)} long-term` : '',
  ].filter(Boolean)
  return `Today, ${d.holdings.length === 1 ? 'one holding is' : `${d.holdings.length} holdings are`} worth ${formatCurrency(-total)} less than ${d.holdings.length === 1 ? 'it' : 'they'} cost${parts.length > 1 ? `: ${parts.join(' and ')}` : ''}.`
}

function LossesBody({ data }: { data: TaxLosses }) {
  const label = useTaxAccountLabel()
  return (
    <div className="flex flex-col gap-[20px]">
      <p className="text-[17px] font-semibold leading-snug">{answer(data)}</p>
      {data.holdings.length > 0 && <Holdings rows={data.holdings} label={label} />}
      {data.carried > 0 && (
        <p className="text-[15px] leading-relaxed">
          {formatCurrency(data.carried)} of wash-sale losses are already in the cost of shares held, and count when
          those shares are sold.
        </p>
      )}
      <Watch data={data} label={label} />
      <Notes data={data} label={label} />
      <p className="text-[14px] text-stone leading-relaxed">
        Costs are worked out from the lots on record and read the custodian&apos;s way, wash-sale adjustments included;
        where the custodian&apos;s own figure differs, both are shown. Values are at today&apos;s prices. This describes what
        is held. It is not advice on what to sell or buy.
      </p>
    </div>
  )
}

const SHOWN = 8

function Holdings({ rows, label }: { rows: TaxLossHolding[]; label: (a: TaxAccountName) => string }) {
  const [all, setAll] = useState(false)
  const shown = all ? rows : rows.slice(0, SHOWN)
  const term = (h: TaxLossHolding) => [
    h.short_term_loss ? `${formatCurrency(h.short_term_loss)} short-term` : '',
    h.long_term_loss ? `${formatCurrency(h.long_term_loss)} long-term` : '',
  ].filter(Boolean).join(' · ')
  return (
    <div className="flex flex-col">
    <ul className="flex flex-col">
      {shown.map((h) => (
        <li key={`${h.account_id}:${h.symbol}`} className="border-t border-line py-[12px] flex flex-col gap-[4px]">
          <div className="flex justify-between gap-[12px] flex-wrap">
            <span className="text-[15px] font-semibold">{securityLabel(h.symbol)}</span>
            {money(h.loss)}
          </div>
          <span className="text-[13px] text-stone">
            {label(h)} · {formatNumber(h.quantity, h.quantity % 1 ? 3 : 0)} at {formatCurrency(h.price)}
            {h.price_source === 'custodian' ? ' (the custodian’s last price)' : ''} · cost {formatCurrency(h.cost)}
          </span>
          <span className="text-[13px] text-stone">{term(h)}</span>
          {h.custodian_cost != null && (
            <span className="text-[13px]">
              The custodian states its cost as {formatCurrency(h.custodian_cost)}; the lots here add up to {formatCurrency(h.cost)}.
            </span>
          )}
        </li>
      ))}
    </ul>
    {rows.length > SHOWN && (
      <button type="button" onClick={() => setAll(!all)}
        className="self-start min-h-[44px] text-[14px] font-semibold text-pine">
        {all ? `Show the ${SHOWN} largest` : `Show all ${rows.length}`}
      </button>
    )}
    </div>
  )
}

function Watch({ data, label }: { data: TaxLosses; label: (a: TaxAccountName) => string }) {
  const lines: string[] = []
  for (const s of data.recent_loss_sales) {
    lines.push(`${securityLabel(s.symbol)} was sold at a ${formatCurrency(-s.loss)} loss on ${formatDate(s.date)} in ${label(s)}. A purchase of ${securityLabel(s.symbol)} up to ${formatDate(s.until)}, in any account of yours or on this return, would be read as a wash sale of that loss.`)
    for (const b of s.bought_since) {
      lines.push(`${securityLabel(b.symbol)} was bought on ${formatDate(b.date)} in ${label(b)}, after that sale. The custodian of the sale does not see a purchase in another account; the rule counts it.`)
    }
  }
  for (const h of data.holdings) {
    if (h.bought_recently) {
      lines.push(`${securityLabel(h.symbol)} was bought on ${formatDate(h.bought_recently.date)} in ${label(h.bought_recently)}. A sale of ${securityLabel(h.symbol)} at a loss up to ${formatDate(h.bought_recently.until)} would be read against that purchase.`)
    }
  }
  for (const t of data.turning_long_term) {
    lines.push(`${securityLabel(t.symbol)} in ${label(t)}: shares bought a year ago turn long-term on ${formatDate(t.date)}.`)
  }
  if (!lines.length) return null
  return (
    <div className="flex flex-col gap-[8px]">
      <h3 className="text-[16px] font-bold">Dates to know</h3>
      <ul className="flex flex-col gap-[8px] text-[14px] leading-relaxed">
        {lines.map((l) => <li key={l}>{l}</li>)}
      </ul>
    </div>
  )
}

function Notes({ data, label }: { data: TaxLosses; label: (a: TaxAccountName) => string }) {
  const notes: string[] = []
  for (const a of data.left_out) {
    notes.push(`${label(a)} is left out: its record is missing a transaction${a.download_from ? ` from ${formatDate(a.download_from)}` : ''}, which could be a sale or a purchase.`)
  }
  if (data.hidden) notes.push(`${data.hidden === 1 ? '1 account' : `${data.hidden} accounts`} on this return ${data.hidden === 1 ? 'is' : 'are'} not shared with you, so ${data.hidden === 1 ? 'it is' : 'they are'} left out.`)
  if (data.spouse_retirement_not_read) notes.push('Your spouse has a retirement account not shared with you. A purchase there counts for wash sales by law, but it is not read here.')
  if (data.options_not_priced) notes.push(`${data.options_not_priced === 1 ? 'One option contract is' : `${data.options_not_priced} option contracts are`} not priced here. Each contract is its own security for the wash-sale rule.`)
  notes.push('Only the same ticker is compared. Two funds that follow the same index may also count as the same security; that is not judged here.')
  return (
    <ul className="flex flex-col gap-[8px] text-[14px] leading-relaxed border border-line rounded-[14px] p-[16px]">
      {notes.map((n) => <li key={n}>{n}</li>)}
    </ul>
  )
}
