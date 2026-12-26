import { useState, type FormEvent } from 'react'
import { QueryState } from '@/components/QueryState'
import { useTaxChanges, useTaxYear } from '@/hooks/useTax'
import type { TaxYearResponse } from '@/api/types'
import { formatCurrency, formatDate } from '@/lib/formatters'

const button = 'h-[40px] px-[16px] inline-flex items-center rounded-[20px] text-[14px] font-semibold disabled:opacity-60'
const primary = `${button} bg-pine text-on-dark`
const secondary = `${button} border border-line text-summit-ink`

/**
 * The Tax page's first section: whether the viewer and their spouse file one return
 * for a year, the taxable accounts on it, and the loss carried in from the return before.
 * Nothing is combined until each person confirms with their own sign-in; a staff preview
 * shows the same answer with no buttons, since the server refuses consent given for someone.
 */
export function TaxFiling() {
  const thisYear = new Date().getFullYear()
  const [year, setYear] = useState(thisYear)
  const query = useTaxYear(year)
  return (
    <section aria-labelledby="tax-return" className="border border-line rounded-[20px] p-[24px] flex flex-col gap-[20px]">
      <div className="flex items-center justify-between gap-[12px] flex-wrap">
        <h2 id="tax-return" className="font-display text-[20px]">Your return for {year}</h2>
        <label className="flex items-center gap-[8px] text-[14px] text-stone">
          Tax year
          <select value={year} onChange={(e) => setYear(Number(e.target.value))}
            className="h-[36px] px-[10px] rounded-[10px] border border-line bg-surface text-summit-ink text-[14px]">
            <option value={thisYear}>{thisYear}</option>
            <option value={thisYear - 1}>{thisYear - 1}</option>
          </select>
        </label>
      </div>
      <QueryState query={query} error="Could not load your return.">
        {query.data && <YearBody data={query.data} />}
      </QueryState>
    </section>
  )
}

function YearBody({ data }: { data: TaxYearResponse }) {
  return (
    <div className="flex flex-col gap-[20px]">
      <Filing data={data} />
      <Accounts data={data} />
      <Carryover data={data} />
      {!data.can_act && (
        <p className="text-[13px] text-stone">
          This is a preview. Only the person themselves can answer these, with their own sign-in.
        </p>
      )}
    </div>
  )
}

function Filing({ data }: { data: TaxYearResponse }) {
  const changes = useTaxChanges(data.tax_year)
  const year = data.tax_year
  const joint = data.joint
  const other = joint?.members.find((m) => !m.is_you)?.first_name ?? data.spouse?.first_name
  const failed = [changes.propose, changes.confirm, changes.withdraw].find((m) => m.isError)?.error
  const busy = changes.propose.isPending || changes.confirm.isPending || changes.withdraw.isPending

  let question: string
  let detail: string | null = null
  if (joint?.in_force) {
    question = `You and ${other} file one return for ${year}.`
    detail = 'You both confirmed it. Either of you can stop filing together.'
  } else if (joint && data.waiting_for_you) {
    question = `${other} asked to file one return with you for ${year}.`
    detail = 'Nothing is combined until you confirm it with your own sign-in.'
  } else if (joint) {
    question = `Waiting for ${other} to confirm one return for ${year}.`
    detail = `Until ${other} confirms with their own sign-in, each of you is on your own return.`
  } else if (data.spouse) {
    question = `Do you and ${data.spouse.first_name} file one return for ${year}?`
    detail = data.cannot_propose ?? `Until you both confirm, each of you is on your own return. Sharing accounts does not change this.`
  } else {
    question = `You are on your own return for ${year}.`
    detail = data.cannot_propose
  }

  return (
    <div className="flex flex-col gap-[12px]">
      <p className="text-[18px] font-semibold">{question}</p>
      {detail && <p className="text-[14px] text-stone leading-relaxed">{detail}</p>}
      {data.can_act && (
        <div className="flex gap-[12px] flex-wrap">
          {data.can_propose && data.spouse && (
            <button type="button" className={primary} disabled={busy}
              onClick={() => changes.propose.mutate(data.spouse!.id)}>
              Yes, ask {data.spouse.first_name} to confirm
            </button>
          )}
          {data.can_confirm && joint && (
            <button type="button" className={primary} disabled={busy} onClick={() => changes.confirm.mutate(joint.id)}>
              We file one return for {year}
            </button>
          )}
          {data.can_withdraw && joint && (
            <button type="button" className={secondary} disabled={busy} onClick={() => changes.withdraw.mutate(joint.id)}>
              {joint.in_force ? 'Stop filing together' : data.waiting_for_you ? 'No, we file separately' : 'Take back the request'}
            </button>
          )}
        </div>
      )}
      {failed && <p role="alert" className="text-[14px] text-loss">{failed.message}</p>}
    </div>
  )
}

function Accounts({ data }: { data: TaxYearResponse }) {
  const { visible, hidden } = data.accounts
  const total = visible + hidden
  return (
    <div className="bg-mist rounded-[16px] p-[16px] flex flex-col gap-[6px]">
      <p className="text-[15px]">
        {total === 0
          ? 'No accounts taxed each year are on this return.'
          : `${total} ${total === 1 ? 'account' : 'accounts'} taxed each year ${total === 1 ? 'is' : 'are'} on this return.`}
      </p>
      {hidden > 0 && (
        <p className="text-[14px] text-stone">
          {hidden === 1 ? '1 account on this return is' : `${hidden} accounts on this return are`} not shared with you, so any totals here leave it out.
        </p>
      )}
      <p className="text-[13px] text-stone">Retirement, 529 and health savings accounts are not on it; an account held for a child is on the child&apos;s own return.</p>
    </div>
  )
}

/** A loss is stored as zero or less; people enter it as the amount lost. */
function lossOf(value: string): number | null {
  const n = Number(value.replace(/[$,\s]/g, '') || '0')
  return Number.isFinite(n) && n >= 0 ? -n : null
}

function Carryover({ data }: { data: TaxYearResponse }) {
  const changes = useTaxChanges(data.tax_year)
  const carried = data.carryover
  const [editing, setEditing] = useState(false)
  const [shortTerm, setShortTerm] = useState('')
  const [longTerm, setLongTerm] = useState('')
  const [note, setNote] = useState('')
  const [invalid, setInvalid] = useState(false)
  const failed = changes.setCarryover.error ?? changes.clearCarryover.error

  const open = () => {
    setShortTerm(carried ? String(Math.abs(carried.short_term)) : '')
    setLongTerm(carried ? String(Math.abs(carried.long_term)) : '')
    setNote(carried?.note ?? '')
    setInvalid(false)
    setEditing(true)
  }
  const save = (e: FormEvent) => {
    e.preventDefault()
    const st = lossOf(shortTerm)
    const lt = lossOf(longTerm)
    if (st === null || lt === null) { setInvalid(true); return }
    changes.setCarryover.mutate({ short_term: st, long_term: lt, note: note.trim() || null }, { onSuccess: () => setEditing(false) })
  }

  return (
    <div className="flex flex-col gap-[10px]">
      <h3 className="text-[16px] font-bold">Loss carried in from {data.tax_year - 1}</h3>
      {carried ? (
        <div className="flex flex-col gap-[4px]">
          <p className="text-[15px]">
            Short-term <span className="font-mono tabular-nums">{formatCurrency(Math.abs(carried.short_term))}</span>
            {' · '}Long-term <span className="font-mono tabular-nums">{formatCurrency(Math.abs(carried.long_term))}</span>
          </p>
          <p className="text-[13px] text-stone">
            As entered from the {data.tax_year - 1} return{carried.entered_by ? ` by ${carried.entered_by}` : ''}
            {carried.entered_at ? ` on ${formatDate(carried.entered_at.slice(0, 10))}` : ''}.
            {carried.note ? ` ${carried.note}` : ''}
          </p>
        </div>
      ) : (
        <p className="text-[15px] text-stone">Not entered. It is taken from last year&apos;s return as filed, never worked out here.</p>
      )}
      {data.can_act && !editing && (
        <div className="flex gap-[12px] flex-wrap">
          <button type="button" className={secondary} onClick={open}>{carried ? 'Change' : 'Enter it'}</button>
          {carried && (
            <button type="button" className={secondary} disabled={changes.clearCarryover.isPending}
              onClick={() => changes.clearCarryover.mutate()}>
              Clear
            </button>
          )}
        </div>
      )}
      {data.can_act && editing && (
        <form onSubmit={save} className="flex flex-col gap-[12px]">
          <div className="flex gap-[12px] flex-wrap">
            <label className="flex flex-col gap-[4px] text-[14px]">
              Short-term loss
              <input inputMode="decimal" value={shortTerm} onChange={(e) => setShortTerm(e.target.value)} placeholder="0"
                className="h-[40px] w-[160px] px-[12px] rounded-[10px] border border-line bg-surface font-mono" />
            </label>
            <label className="flex flex-col gap-[4px] text-[14px]">
              Long-term loss
              <input inputMode="decimal" value={longTerm} onChange={(e) => setLongTerm(e.target.value)} placeholder="0"
                className="h-[40px] w-[160px] px-[12px] rounded-[10px] border border-line bg-surface font-mono" />
            </label>
          </div>
          <label className="flex flex-col gap-[4px] text-[14px]">
            Note (optional)
            <input value={note} maxLength={255} onChange={(e) => setNote(e.target.value)}
              className="h-[40px] max-w-[420px] px-[12px] rounded-[10px] border border-line bg-surface" />
          </label>
          {invalid && <p role="alert" className="text-[14px] text-loss">Enter each loss as an amount of zero or more.</p>}
          <div className="flex gap-[12px]">
            <button type="submit" className={primary} disabled={changes.setCarryover.isPending}>Save</button>
            <button type="button" className={secondary} onClick={() => setEditing(false)}>Cancel</button>
          </div>
        </form>
      )}
      {failed && <p role="alert" className="text-[14px] text-loss">{failed.message}</p>}
    </div>
  )
}
