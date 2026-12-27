import { useState } from 'react'
import { Link } from 'react-router-dom'
import { QueryState } from '@/components/QueryState'
import { useTaxSoFar } from '@/hooks/useTax'
import { usePreviewClient } from '@/hooks/usePortal'
import type { TaxYearAccount, TaxYearIncome, TaxYearSoFar } from '@/api/types'
import { formatCurrency, formatDate, shortAccountName } from '@/lib/formatters'
import { Segmented } from '@/features/research/ui'
import { useAccountName } from '@/features/portal/ui'
import { TaxFiling } from './TaxFiling'

type Which = 'this' | 'last'

/**
 * The Tax page: who the viewer files with for a year, then what the accounts on that
 * return have recorded for it, as the custodians will report it. Facts only: no tax is
 * worked out, nothing is netted across accounts, and nothing is advised.
 */
export function TaxPage() {
  const thisYear = new Date().getFullYear()
  const [which, setWhich] = useState<Which>('this')
  const year = which === 'this' ? thisYear : thisYear - 1
  return (
    <main className="w-full max-w-[1280px] mx-auto px-[20px] md:px-[32px] pt-[40px] pb-[72px] flex flex-col gap-[28px]">
      <div className="flex flex-col gap-[12px]">
        <h1 className="font-display text-[34px] md:text-[40px] leading-tight">Tax</h1>
        <p className="text-[17px] leading-relaxed text-summit-ink/80 max-w-[820px]">
          What the year means at tax time, from what is on record. Each institution&apos;s 1099 is the final word.
        </p>
      </div>
      <div className="self-start">
        <Segmented label="Tax year" value={which} onChange={setWhich}
          options={[{ value: 'this', label: String(thisYear) }, { value: 'last', label: String(thisYear - 1) }]} />
      </div>
      {/* On a wide screen the return sits beside the year's figures; on a narrow one, above them. */}
      <div className="grid gap-[24px] items-start xl:grid-cols-[minmax(0,5fr)_minmax(0,7fr)]">
        <TaxFiling year={year} />
        <SoFar year={year} />
      </div>
    </main>
  )
}

function SoFar({ year }: { year: number }) {
  const query = useTaxSoFar(year)
  return (
    <section aria-labelledby="so-far" className="border border-line rounded-[20px] p-[24px] flex flex-col gap-[20px]">
      <h2 id="so-far" className="font-display text-[20px]">
        {/* Known before the figures arrive, so the heading does not change under the reader. */}
        {year >= new Date().getFullYear() ? `${year} so far` : `${year}`}
      </h2>
      <QueryState query={query} error="Could not load the year's figures.">
        {query.data && <SoFarBody data={query.data} />}
      </QueryState>
    </section>
  )
}

const incomeIn = (i: TaxYearIncome) =>
  i.qualified_dividends + i.ordinary_dividends + i.dividends_unsplit + i.capital_gain_distributions + i.interest + i.other_income

/** A figure; a sale's result (`result`) is green as a gain and clay as a loss, anything else clay only when paid out. */
const signed = (value: number, result = false) => (
  <span className={`font-mono tabular-nums ${value < 0 ? 'text-loss' : result && value > 0 ? 'text-gain' : ''}`}>{formatCurrency(value)}</span>
)

function gainWords(value: number, term: string): string {
  return value < 0 ? `a ${formatCurrency(-value)} ${term} loss` : `a ${formatCurrency(value)} ${term} gain`
}

function answer(d: TaxYearSoFar): string {
  const income = incomeIn(d.income)
  const when = d.year_over ? `In ${d.tax_year}` : `So far in ${d.tax_year}, through ${formatDate(d.through)}`
  if (d.sales.count === 0 && income === 0) {
    return `${when}, no sales, dividends or interest are on record in the accounts on this return.`
  }
  const parts: string[] = []
  if (d.sales.count > 0) {
    const terms = [
      d.sales.short_term !== 0 ? gainWords(d.sales.short_term, 'short-term') : '',
      d.sales.long_term !== 0 ? gainWords(d.sales.long_term, 'long-term') : '',
    ].filter(Boolean)
    parts.push(`${d.sales.count === 1 ? 'one sale' : `${d.sales.count} sales`} came to ${terms.length ? terms.join(' and ') : 'no gain or loss'}`)
  }
  if (income > 0) parts.push(`${formatCurrency(income)} came in as dividends and interest`)
  return `${when}, ${parts.join(', and ')}.`
}

function SoFarBody({ data }: { data: TaxYearSoFar }) {
  const preview = usePreviewClient()
  const named = useAccountName()
  // A spouse's account on a joint return may not be in the viewer's own list: the
  // answer names it, with its owner's first name unless the name already holds it.
  const byId = new Map(data.accounts.map((a) => [a.account_id, a]))
  const name = (id: string, fallback: string) => {
    const a = byId.get(id)
    if (!a?.owner) return named(id, a?.account_name ?? fallback)
    const short = shortAccountName(a.account_name)
    const label = short.toLowerCase().includes(a.owner.toLowerCase()) ? short : `${a.owner}'s ${short}`
    return a.last_four ? `${label} ··${a.last_four}` : label
  }
  const s = data.sales
  const i = data.income
  // Each line as it appears on a 1099. Sales always; the rest only when there is something.
  const lines: [string, number, string?, boolean?][] = [
    ['Sales, short-term', s.short_term, 'Held a year or less', true],
    ['Sales, long-term', s.long_term, 'Held more than a year', true],
  ]
  if (s.disallowed_loss) lines.push(['Wash-sale losses not allowed', s.disallowed_loss, 'Moved into the cost of the shares bought back'])
  const optional: [string, number, string?][] = [
    ['Qualified dividends', i.qualified_dividends],
    ['Ordinary dividends', i.ordinary_dividends],
    ['Dividends, not split yet', i.dividends_unsplit, 'The institution has not said which are qualified; its 1099 will'],
    ['Capital gain distributions', i.capital_gain_distributions],
    ['Interest', i.interest],
    ['Other income', i.other_income],
    ['Return of capital', i.return_of_capital, 'Not income: it lowers the cost of the shares'],
    ['Tax withheld', i.tax_withheld],
    ['Margin interest paid', i.margin_interest],
  ]
  for (const line of optional) if (line[1]) lines.push(line)

  const leftOut = data.accounts.filter((a) => !a.counted)
  const provisional = data.accounts.filter((a) => a.counted && a.provisional)
  const counted = data.accounts.filter((a) => a.counted)
  const costBasis = `/home?view=cost-basis${preview ? `&as=${preview}` : ''}`

  if (data.accounts.length === 0) {
    return (
      <p className="text-[15px] leading-relaxed">
        No accounts taxed each year are on this return{data.hidden ? `, apart from ${data.hidden} not shared with you` : ''}.
        Retirement accounts, Roths and 529s are taxed only when money comes out, if at all, so they are not here.
      </p>
    )
  }
  return (
    <div className="flex flex-col gap-[20px]">
      <p className="text-[17px] font-semibold leading-snug">{answer(data)}</p>

      <table className="w-full text-[15px]">
        <caption className="text-left text-[13px] text-stone pb-[8px]">As the institutions will report them</caption>
        <tbody>
          {lines.map(([label, value, note, result]) => (
            <tr key={label} className="border-t border-line">
              <th scope="row" className="text-left font-normal py-[10px] pr-[12px]">
                {label}
                {note && <span className="block text-[13px] text-stone">{note}</span>}
              </th>
              <td className="text-right py-[10px] align-top">{signed(value, result)}</td>
            </tr>
          ))}
        </tbody>
      </table>

      {counted.length > 1 && <ByAccount rows={counted.filter(hasAny)} quiet={counted.filter((a) => !hasAny(a)).length} year={data.tax_year} name={name} />}

      <Notes data={data} leftOut={leftOut.map((a) => ({ name: name(a.account_id, 'An account'), from: a.download_from }))}
        provisional={provisional.map((a) => name(a.account_id, 'An account'))} />

      <div className="flex flex-col gap-[10px] text-[14px] text-stone leading-relaxed">
        <p>
          These are the figures on record, read the way each institution reports them. They are not tax owed: nothing
          here works out tax, nets one account against another, or applies a limit.
        </p>
        <Link to={costBasis} className="self-start text-pine font-semibold min-h-[44px] inline-flex items-center">
          See every sale on the Cost basis tab
        </Link>
      </div>
    </div>
  )
}

const BY_ACCOUNT = ['Short-term', 'Long-term', 'Dividends and interest'] as const

const hasAny = (a: TaxYearAccount) => a.sales.count > 0 || incomeIn(a.income) !== 0

/** Each counted account's figures: a table on a laptop, a short block each on a phone. */
function ByAccount({ rows, quiet, year, name }: {
  rows: TaxYearAccount[]; quiet: number; year: number; name: (id: string, fallback: string) => string
}) {
  const figures = (a: TaxYearAccount): [string, number][] =>
    [a.sales.short_term, a.sales.long_term, incomeIn(a.income)].map((v, n) => [BY_ACCOUNT[n], v])
  const result = (label: string) => label !== 'Dividends and interest'
  return (
    <div className="flex flex-col gap-[8px]">
      <h3 className="text-[13px] text-stone font-normal">By account</h3>
      <table className="hidden md:table w-full text-[14px]">
        <thead>
          <tr className="text-stone text-[13px]">
            <th scope="col" className="text-left font-normal pb-[6px]">Account</th>
            {BY_ACCOUNT.map((label) => (
              <th key={label} scope="col" className="text-right font-normal pb-[6px] pl-[16px]">{label}</th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((a) => (
            <tr key={a.account_id} className="border-t border-line">
              <th scope="row" className="text-left font-normal py-[8px] pr-[8px]">{name(a.account_id, 'An account')}</th>
              {figures(a).map(([label, value]) => <td key={label} className="text-right py-[8px] pl-[16px]">{signed(value, result(label))}</td>)}
            </tr>
          ))}
        </tbody>
      </table>
      <ul className="md:hidden flex flex-col">
        {rows.map((a) => (
          <li key={a.account_id} className="border-t border-line py-[10px] flex flex-col gap-[4px]">
            <span className="text-[15px]">{name(a.account_id, 'An account')}</span>
            {figures(a).map(([label, value]) => (
              <span key={label} className="flex justify-between text-[14px]"><span className="text-stone">{label}</span>{signed(value, result(label))}</span>
            ))}
          </li>
        ))}
      </ul>
      {quiet > 0 && (
        <p className="text-[13px] text-stone">
          {quiet === 1 ? '1 more account on this return has' : `${quiet} more accounts on this return have`} no sales, dividends or interest on record for {year}.
        </p>
      )}
    </div>
  )
}

function Notes({ data, leftOut, provisional }: {
  data: TaxYearSoFar; leftOut: { name: string; from?: string | null }[]; provisional: string[]
}) {
  const notes: string[] = []
  for (const a of leftOut) {
    notes.push(`${a.name} is not added in: its record is missing a transaction${a.from ? ` from ${formatDate(a.from)}` : ''}, which could be a sale or a dividend.`)
  }
  if (data.hidden) {
    notes.push(`${data.hidden === 1 ? '1 account' : `${data.hidden} accounts`} on this return ${data.hidden === 1 ? 'is' : 'are'} not shared with you, so the figures above leave ${data.hidden === 1 ? 'it' : 'them'} out.`)
  }
  for (const n of provisional) notes.push(`${n}'s latest days may still change as transactions post.`)
  if (data.sales.unmarked) {
    notes.push(`${data.sales.unmarked === 1 ? 'One index option' : `${data.sales.unmarked} index options`} held over a year end ${data.sales.unmarked === 1 ? 'has' : 'have'} no year-end price on file, so ${data.sales.unmarked === 1 ? 'its' : 'their'} gain is not split by year yet.`)
  }
  if (data.income.kind_not_recorded) {
    notes.push(`${data.income.kind_not_recorded === 1 ? 'One dividend was' : `${data.income.kind_not_recorded} dividends were`} stored before their kind was kept, so ${data.income.kind_not_recorded === 1 ? 'it is' : 'they are'} under "Dividends, not split yet".`)
  }
  if (!notes.length) return null
  return (
    <ul className="flex flex-col gap-[8px] text-[14px] leading-relaxed border border-line rounded-[14px] p-[16px]">
      {notes.map((n) => <li key={n}>{n}</li>)}
    </ul>
  )
}
