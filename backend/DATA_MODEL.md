# PMS Data Model

Current schema after the **Sleeve refactor** (migration `fe521b07fb54`). All primary keys are
`String(36)` UUIDs. Timestamps (`created_at`, `updated_at`) are timezone-aware via `BaseModel`.

## Hierarchy at a glance

```
Client ──< Account ──< Sleeve >── Strategy        (Sleeve = account × strategy instance)
                          │
                          ├──< Trade
                          ├──< Position
                          └──< CashActivity

Client ──< BrokerageConnection ──< BrokerageAccount ──> Account, Sleeve   (linked logins)
                                        └──< BrokerageActivity            (source rows, verbatim)

SyncLog                                            (standalone ingestion audit trail)
index_bars                                         (market indices, per day; research and benchmarks)
invitation_requests                                (a visitor asking for an invitation; linked to nothing)

perf.daily_valuation  (per sleeve and per account, per day)     perf.daily_price
perf.daily_holding    (per account, per security, per day)      perf.corporate_action
perf.daily_position   (per sleeve, per security, per day; derived)
```

- A **Strategy** is a firm-wide *definition* ("Growth", "Income") — reusable across accounts
  and clients.
- A **Sleeve** is one strategy *as run in one account*. It's the join between `Account` and
  `Strategy`, and it owns trades, positions and sync configs.
- One Strategy → many Sleeves (same strategy across many accounts/clients).
- One Account → many Sleeves (an account runs several strategies).

## ER diagram

```mermaid
erDiagram
    CLIENT ||--o{ ACCOUNT : has
    ACCOUNT ||--o{ SLEEVE : has
    STRATEGY ||--o{ SLEEVE : "is run as"
    SLEEVE ||--o{ TRADE : has
    SLEEVE ||--o{ POSITION : has

    CLIENT {
        string id PK
        string name
        string email UK
    }
    ACCOUNT {
        string id PK
        string client_id FK
        string account_number
        string name
        string description
    }
    STRATEGY {
        string id PK
        string name
        text description
    }
    SLEEVE {
        string id PK
        string account_id FK
        string strategy_id FK
    }
    TRADE {
        string id PK
        string sleeve_id FK
        date trade_date
        string symbol
        string action
        numeric quantity
        numeric price
        numeric commission
        string google_sheet_row_id UK
    }
    POSITION {
        string id PK
        string sleeve_id FK
        string symbol
        string status
        numeric quantity
        numeric cost_basis
        numeric current_price
        numeric market_value
        numeric unrealized_gain
        numeric realized_gain
        numeric realized_gain_pct
        datetime closed_at
    }
    SYNC_LOG {
        string id PK
        string import_type
        string status
        int rows_processed
        int rows_success
        int rows_failed
        json error_details
    }
    WEEKLY_PORTFOLIO_SNAPSHOT {
        string id PK
        string sleeve_id FK
        date week_start_date
        float twr_period
        float twr_cumul
        float mwr_cumul
        float cost_basis
        float market_value
        float cash_in
        float cash_out
        float realized_gain
    }
```

## Tables

### `clients`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| name | String(255) | not null |
| email | String(255) | nullable (a minor may have none), **unique** |
| advisor_id | String(36) FK→users.id | nullable, ON DELETE SET NULL — the advisor who manages this client; none when only the admin does |
| spouse_id | String(36) FK→clients.id | nullable, ON DELETE SET NULL — kept in pairs: each spouse names the other |
| guardian_id | String(36) FK→clients.id | nullable, ON DELETE SET NULL — set for a minor: the adult client responsible for them |
| brokerage_link_started_at | DateTime(tz) | nullable — left from the retired SnapTrade linking; unused |

Relationships: `accounts` (1→N, cascade delete). `spouse_id` and `guardian_id` are relations
only: who sees which accounts follows from ownership (`account_owners`) and explicit shares
(`account_access`), see `backend/CLAUDE.md` § "Sign-in and Access Rules". `sharing_notice`
(Boolean, default false) is set by the migration that turned the old visibility into shares, until
the client dismisses the note.

### `person_links`
How a client describes a person they added: `client_id`, `person_id` (both CASCADE),
`relation` (`spouse`, `minor`, `child_grown`, `parent`, `friend`, `other`),
`UNIQUE(client_id, person_id)`. Adding someone shares nothing.

### `account_owners`
One row per owner of an account (a joint account has several, with equal rights):
`account_id`, `client_id` (both CASCADE), `UNIQUE(account_id, client_id)`. `accounts.client_id`
stays the first owner. A flush hook gives every new account its owner row.

### `invitation_requests`
What a visitor leaves on the public page's form. Written by anyone, so it holds only the form's
fields within length limits and has no foreign keys; becoming a client is done by hand.

| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| name | String(120) | not null |
| email | String(255) | not null, indexed, stored lower-case |
| phone | String(40) | not null |
| note | String(1000) | not null: why they are interested and how they heard of Achalara |
| status | String(20) | `new` \| `contacted` \| `dismissed` |
| handled_at | DateTime(tz) | when it left `new`; null while waiting |
| confirmed_at | DateTime(tz) | when the visitor followed the emailed link; only confirmed requests are listed or alerted. Set at once where email is not set up |
| confirm_token_hash | String(64) | indexed; SHA-256 of the emailed link's token, cleared once used. Unconfirmed rows are dropped after 48 hours |

### `accounts`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| client_id | String(36) FK→clients.id | not null, **ON DELETE CASCADE** |
| account_number | String(50) | nullable (e.g. "10000001") |
| name | String(255) | not null |
| description | String(500) | nullable |
| cost_basis_method | String(20) | not null, default `FIFO`; `MIN_TAX` where the brokerage is set that way |
| kind | String(20) | nullable — chosen when added: `taxable`, `retirement`, `kids`, `cash`, `checking`, `savings`, `credit_card`, `mortgage`, `car_loan`, `loan`; NULL = read from the name (`account_kind.kind_of`) |
| institution | String(255) | nullable — who holds it, e.g. "Vanguard" |
| last_four | String(4) | nullable — the last four of the institution's own number (not a feed's numbering) |
| beneficiary_id | String(36) FK→clients.id | nullable, ON DELETE SET NULL — the minor a custodial account is held for (they do not own it; they see it read-only) |
| linked_by_id | String(36) FK→clients.id | nullable, ON DELETE SET NULL — who linked it; controls it until one of its owners has a sign-in |
| display_name | String(60) | nullable — the owner's own name for it ("Pat's trading account"), shown in place of `name`, which stays the custodian's; set by the owner through `PATCH /portal/accounts/{id}`, trimmed, empty clears it |

Relationships: `client` (N→1), `sleeves` (1→N, cascade delete).

`cost_basis_method` is which lots a sale closes first in the account's `FIFO` sleeves: oldest
first, or `MIN_TAX` (short-term losses, long-term losses, long-term gains, short-term gains;
largest loss and smallest gain first). It is set per account to match the brokerage
(`PATCH /clients/{id}/accounts/{id}`), and is the method a **new** sale is stored with
(`trades.lot_method`): a sale keeps its own, so a change moves only the sales made after.

### `strategies`  *(firm-wide definition)*
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| name | String(255) | not null; **unique case-insensitively** |
| description | Text | nullable |

Constraints: unique functional index `uq_strategy_name_lower` on `lower(name)` — "Growth"
and "growth" are the same definition. Relationships: `sleeves` (1→N). No
`account_id`/`client_id` — a strategy is global.

### `sleeves`  *(account × strategy instance)*
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| account_id | String(36) FK→accounts.id | not null, **ON DELETE CASCADE** |
| strategy_id | String(36) FK→strategies.id | not null, **ON DELETE RESTRICT** |
| accounting_method | String(20) | not null, default `ROUND_TRIP`; `FIFO` for brokerage-linked sleeves |

`accounting_method` decides how SELLs are matched to BUYs when deriving positions:
`ROUND_TRIP` pairs equal quantities (strategy sheets record discrete round trips, and a SELL
with no equal-quantity BUY is ignored); `FIFO` consumes the oldest lots and splits them on a
partial sell, which real brokerage activity needs. FIFO also handles **short sales**: a SELL
beyond the shares held opens a short lot, a later BUY covers the oldest short lots first, and
an open short is a position with negative quantity and negative cost basis. A sleeve set mixing both is matched sleeve
by sleeve and rolled up per symbol.

**Two readings of a closed lot.** FIFO sleeves are matched in `services/tax_lots.py`. Each
closed lot keeps `realized_gain` — proceeds less what was paid, on the day it closed — which
performance and every total built on it read. Beside it are the figures a brokerage reports,
which follow tax rules that move gain between lots and years without changing any cash:
`cost`, `proceeds`, `disallowed_loss`, `reported_gain`, `short_term_gain`, `long_term_gain`,
`term` and `adjustments`. The realised-gains screens show these. The rules:

- **Wash sales.** A loss on shares replaced from 30 days before to 30 days after the sale is
  disallowed and added to the replacement shares' cost, with the holding time. Scope is one
  security in one account, as the brokerage applies it. A purchase after the sale changes the
  lot already closed, so a recent loss can still become one.
- **Index options** (SPX, NDX, RUT, VIX and the like, by symbol root): gain is 60% long-term and
  40% short-term whatever the time held, and a contract open over 31 December is marked to that
  day's price, entered by hand as a `manual` row in `perf.daily_price`. The year-end entries
  come back under `marked`, apart from `closed`. With no price on file the lot is left whole
  and flagged `unmarked`. Options on GLD and SLV are split 60/40 as well, only because the
  brokerage's list shows them that way; they are usually read as equity options, and they are
  not marked at a year end.
- **Written options** bought back or expired are short-term.
- **Share-for-share mergers** move the lots to the new shares with their cost and opening
  dates; nothing is realised. The two legs are paired across the account's sleeves.

The daily `cost_value` in `perf.daily_valuation` stays first-in-first-out and takes none of
these: it is a reading of returns, not a tax figure.

Constraints: `UNIQUE(account_id, strategy_id)` — one sleeve per strategy per account.
`RESTRICT` on `strategy_id` prevents deleting a strategy definition that still has live
sleeves. Relationships: `account`, `strategy` (N→1); `trades`, `positions` (1→N, cascade).

### `trades`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| sleeve_id | String(36) FK→sleeves.id | not null, **ON DELETE CASCADE** |
| trade_date | Date | not null |
| symbol | String(50) | not null; wide enough for `NYSEARCA:VOO`-style prefixes |
| action | String(10) | not null; check `IN ('BUY','SELL')` |
| quantity | Numeric(18,8) | not null; check `> 0`; 8 dp holds fractional shares |
| price | Numeric(15,6) | not null; check `> 0` |
| commission | Numeric(15,6) | default 0 |
| notes | Text | nullable (broker descriptions are unbounded) |
| google_sheet_row_id | String(255) | **unique**; null for CSV-sourced trades |
| external_id | String(255) | indexed, nullable; **unique per sleeve** — see below |
| security_type | String(20) | nullable — `ETF` / `STOCK` / `ADR` / `MUTUAL_FUND` / … as the source reported it; NULL for CSV, Sheets and manual trades |
| lot_method | String(10) | nullable; `FIFO` or `MIN_TAX` (check constraint): for a sale, which lots the brokerage closed, fixed when the sale was made. Set from the account's `cost_basis_method` when the sale is stored (`stamp_lot_methods`); corrected from the brokerage's lot details (the Cost basis tab, or `set-lot-method`); NULL (a purchase) reads as the account's |
| lot_method_set_by_id | String(36) | nullable FK → users (SET NULL): who set `lot_method` by hand on the Cost basis tab |
| lot_method_set_at | DateTime(tz) | nullable: when it was set by hand (the tab or `set-lot-method`); NULL: the account's method as stored |
| day_position | Integer | nullable, above 0 (check constraint): where the trade came in its day among the same symbol's trades on the same side, from the brokerage's lot details (`set-day-order`), 1 first; NULL: the order stored. No source gives a time of day; lot matching reads it through `corporate_actions.day_order` |
| day_position_set_at | DateTime(tz) | nullable: when `day_position` was set or cleared by hand |

`external_id` is the source-derived idempotency key from
`connectors/models.NormalizedTrade`, persisted so `UNIQUE(sleeve_id, external_id)`
enforces idempotency in the database rather than only in the ingesting process.
It is nullable: trades created directly through the API, and any predating the
column, have none. Dedup therefore accepts **either** identity — the
`external_id`, or the legacy `(date, symbol, qty, price)` tuple.

**Opening trades** are the one kind of row not from a source: what an account held before its
history on file, a buy per security on the market day before its first transaction, `notes`
starting `Opening position: ` and `external_id` starting `opening:`
(`services/opening_position.py`). They are derived and rewritten before every rebuild; nothing
else writes them, and the activity lists, imports and dedup leave them out.

### `positions`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| sleeve_id | String(36) FK→sleeves.id | not null, **ON DELETE CASCADE** |
| symbol | String(50) | not null; tracks `trades.symbol` |
| status | String(10) | not null, default `OPEN`; `OPEN` or `CLOSED` |
| quantity | Numeric(18,8) | not null (0 for closed rows); tracks `trades.quantity` |
| cost_basis | Numeric(18,2) | not null (0 for closed rows) |
| current_price | Numeric(15,6) | nullable (persisted market price) |
| market_value | Numeric(18,2) | nullable |
| unrealized_gain | Numeric(18,2) | nullable (open positions only) |
| realized_gain | Numeric(18,2) | nullable (set on closed rows) |
| realized_gain_pct | Numeric(10,4) | nullable (set on closed rows) |
| closed_at | DateTime(tz) | nullable (date of the final sell-out) |
| last_updated | DateTime(tz) | set on persist |

No unique constraint on `(sleeve_id, symbol)`: a symbol can have one `OPEN` row plus
one or more `CLOSED` rows. Realized gain is computed by **quantity-matched round-trips** —
each SELL is paired with the earliest unmatched BUY of the **same symbol and same quantity**
within the sleeve (a sleeve is account × strategy, so matching is also scoped to one
strategy). Each matched pair is one `CLOSED` row with
`realized_gain = (exit - entry) * qty - commissions`. Any BUY left unmatched rolls up into
the `OPEN` position. A SELL with no matching BUY is ignored (out-of-scope data, not an error).
(Migration `8f45b7a41fcf`.)

### `sheet_sync_configs` (dropped)
Google Sheets is no longer a source: the table that mapped a sheet to a sleeve for the daily
sheet sync was dropped with the Imports page and the sync job (migration `a3f8c1e6d2b9`; its
downgrade recreates it empty). Trades keep `google_sheet_row_id`.

### `job_runs`
One row per finished run of a scheduled job: `job_id` (indexed), `started_at`, `finished_at`,
`ok`, `error` (the first error it logged, at most 400 characters). Written by
`run_log.tracked` through `job_history.record`; runs older than 90 days are dropped as new ones
arrive. System status reads a job's last run from it after a restart, and the scheduler reads it
at start-up to make up a run that fell while the server was down. It names jobs only, never a
client or an account. (Migration `d4f6a8c1e3b7`.)

### `card_details`
A credit card's limits and what is due, as its institution last reported them through Plaid: one
row per card account (`account_id`, PK and FK to `accounts`, deleted with it). `credit_limit`,
`available_credit` (from the account's balances), `cash_advance_limit`, `minimum_payment`,
`next_payment_due_date`, `last_payment_amount`, `last_payment_date`, `last_statement_balance`,
`is_overdue` (from Plaid's liabilities) and `refreshed_at`. Every figure may be empty: institutions
send different things, and a card with nothing owed has no payment due. The card's balance is not
here (it is the account's recorded value); nothing in `perf` reads this table. Replaced by the
daily Plaid refresh (`services/card_details.py`) and when a card is first linked. It holds no
account number and no credentials. (Migration `f3b8d6e0a2c5`.)

### `basis_adjustments`
Changes to a holding's cost that the custodian reports only on its 1099, never in the activity a
feed sends: `id` (UUID), `account_id` (FK to `accounts`, deleted with it), `symbol`,
`effective_date`, `kind` (`return_of_capital` for now), `amount_per_share` (in the shares of
`effective_date`; a later split or ticker change is applied on reading, as for trades), `source`
(`1099 supplement` or `custodian file`), `entered_by_user_id` (FK to `users`, nullable, cleared
if the login is deleted) and `entered_at`. Indexed on (`account_id`, `symbol`). Read by
`services/tax_lots` through `PortfolioCalculationService` in the brokerage's reading only: the
shares held at the end of `effective_date` cost `amount_per_share` less (`tax_cost`, a lot's
`cost`), and what goes past nothing is a gain on that day (a `return_of_capital` entry among the
reported gains). It changes no cash, no `realized_gain` and nothing in `perf`. Nothing writes it
yet: a route to enter them comes later. (Migration `e5b9d3f7a2c4`.)

### `security_sectors`
The sector of each symbol the app holds, copied from market data so that the portal never depends on
market data being reachable. `symbol` (PK, the app's spelling), `kind` (market data's:
stock, etf, adr, fund, preferred, other; empty when it does not know the symbol), `sector_code` and
`sector_name` (one of the 11 GICS sectors; empty for a fund or a stock with none), `name` (the
security's name as market data has it, SEC style; empty while it is only called by its ticker), `refreshed_at`.
A symbol market data has no sector for keeps a row with the sector empty, so "not classified" is on
file. Written daily by `services/sector_copy.refresh` (job `sector_copy`, 6:20 AM Eastern) from
`md.read.sectors_for`; read by `PortalService._place_in_sectors`. Nothing in `perf` reads it. It names
symbols only, never a client or an account. (Migrations `e2a7c5d9b1f4`; `b3d7f1a9c5e2` adds `name`.)

### `market_pattern_copies`
The S&P 500's record for this week of the year and this calendar month, copied from market data so
the Dashboard's market tile never depends on market data being reachable. `key` (PK; `sp500`),
`payload` (JSON: the week's and month's squares per year, oldest first, up to 20 years, with the
typical, best and worst, and the week and month it was made for), `refreshed_at`. Written daily by
`services/market_pattern_copy.refresh` (job `market_pattern_copy`, 6:25 AM Eastern) from
`md.read.market_pattern`; read by `services/insights/rules/markets`, which ignores a copy older than
four days or made for another week or month. Nothing in `perf` reads it. It holds index history
only, never a client, an account or a figure of theirs. (Migration `a9c4e1d7b3f2`.)

### `sync_logs`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| import_type | String(20) | "HISTORICAL", "DAILY" or "BROKERAGE" |
| status | String(20) | PENDING / IN_PROGRESS / SUCCESS / FAILED |
| rows_processed / rows_success / rows_failed | Integer | default 0 |
| error_details | JSON | nullable |
| started_at / completed_at | DateTime(tz) | nullable |

Standalone audit trail — no FK to the entity hierarchy. Today only the shared ingestion of a
feed's or a file's rows writes it (`BROKERAGE`); `HISTORICAL` and `DAILY` rows came from the
retired Imports page and sheet sync. Nothing in the app reads it since those were removed.

## The `perf` schema — performance over time

Everything that describes how accounts and sleeves performed over time lives in its own
Postgres schema, `perf`, apart from the operational tables in `public`. New performance tables
go here. Foreign keys point back to `public.accounts` / `public.sleeves` with `ON DELETE
CASCADE`. (Tests run on SQLite, which has no schemas; `tests/conftest.py` maps `perf` onto the
default schema with `schema_translate_map`.)

**One stored grain: the day.** Weeks, months, quarters, years, year-to-date, since-inception,
and the client and strategy roll-ups are *not stored*; `PerformanceStatsService` reads them from
the daily rows by one rule each, so two views cannot disagree and there is one thing to restate.

**Two kinds of day.** An *observed* day was captured from the brokerage's own holdings, cash
and total on the day (`DailyCaptureService`); its values are fact and are never rewritten. A
*reconstructed* day was rebuilt from trades and price history (`PerformanceBuildService`): the
past before capture began, and any day the capture did not run. Reconstructed rows are replaced
on every rebuild; on observed rows only the flows and the day's return are refreshed, as late
transactions arrive.

### `perf.daily_valuation`
One row per sleeve per market day and one per account per market day, including days when
nothing happened. Weekends and the exchange's holidays have no row (`utils/market_calendar.py`). Every return and report figure is read from this table.

| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| sleeve_id | String(36) FK→sleeves.id | **CASCADE** — set for a sleeve row |
| account_id | String(36) FK→accounts.id | **CASCADE** — set for an account row |
| as_of_date | Date | |
| securities_value | Numeric(18,2) | holdings at the day's close; a short is negative |
| cost_value | Numeric(18,2) | what the positions open at the day's close had cost (FIFO lots; a short is the proceeds received, negative) |
| cash_value | Numeric(18,2) | account rows only; NULL where cash is not tracked |
| total_value | Numeric(18,2) | securities + cash |
| flow_in / flow_out | Numeric(18,2) | money put in / taken out that day |
| advisory_fees | Numeric(18,2) | 0 until advisory fees are in use |
| return_factor | Numeric(18,10) | 1 + the day's time-weighted return; NULL with no capital at work |
| unpriced_value | Numeric(18,2) | part of securities held at last traded price (options, delisted names); on an observed day, what the custodian valued beyond the holdings it listed (options it left unlisted, before contracts were listed one by one) |
| basis | String(15) | `observed` \| `reconstructed` |
| is_provisional | Boolean | the brokerage's transactions for the day may still be arriving |
| computed_at | DateTime(tz) | |

Constraints: exactly one of `sleeve_id` / `account_id` (CHECK); `UNIQUE(sleeve_id, as_of_date)`;
`UNIQUE(account_id, as_of_date)`.

"Money in / out": for an **account**, deposits, withdrawals and transfers across its boundary
(trades and dividends only move value between cash and securities). For a **sleeve**, which has
no cash, purchases in and sale proceeds and income out. An account with no reported cash is
treated like a sleeve. On a provisional captured day a sleeve's flows are read off the change
in what it holds, until the trades themselves arrive.

Conventions: daily return is Modified Dietz with flows at mid-day
(`performance_build_service.dietz_factor`); period returns chain the daily factors; periods
longer than a year are annualised on a 365.25-day year; a roll-up adds values and flows across
its members and applies the same rules to the sums.

**Two bases for reading the same rows** (`PerformanceStatsService.daily(basis=…)`, and the
`basis` query parameter on the periods, monthly and returns-series endpoints):
- `market` (default): holdings at each day's prices; a return includes gains not yet taken.
- `realized`: holdings at `cost_value`; a gain counts only on the day its position is closed,
  and unrealised gains are left out of values and returns. The day's return then counts money in
  from the start of the day and money out at its end (`realized_factor`), since at cost a gain
  appears at the moment the proceeds leave. The two bases agree once nothing is left open.

**Where rebuilt days meet recorded days.** A rebuilt day values holdings from trade and price
history; a recorded day uses the brokerage's own figures. Options have no price history, so a
rebuilt day carries them at what was paid or received, and the first recorded day shows their
market value. That step is counted as that day's return: it is gain or loss that built up
earlier and could not be seen until the brokerage's value was captured. It is not set aside as
an adjustment, so `opening + net_flow + gain = closing` holds for every period and returns agree
with the reported value. The cost is timing: the step lands on one day instead of being spread
over the days it accrued.

The Performance page reads everything at market. The realised basis is available from the API
but no screen uses it at present.

### `perf.daily_holding`
What the brokerage reported an account as holding on one day: `account_id` (CASCADE),
`sleeve_id` (SET NULL), `as_of_date`, `symbol`, `security_type`, `quantity`, `price`,
`market_value`, `avg_cost` (the brokerage's own cost per unit; NULL when it reported none, which
happens for a lot bought since its last transaction sync), `captured_at`; `UNIQUE(account_id, as_of_date, symbol)`. An option
contract is a holding too (since 2026-11-29): `quantity` in contracts, negative when written, `price`
per contract, `avg_cost` the premium per contract (paid, or received for one written); its price is
kept here only, never in `perf.daily_price`. A record of fact,
captured on the day and not recoverable afterwards; not a per-position performance history. A
holding's sleeve is the one already holding its symbol, else the route for its security type,
else the default sleeve.

### `perf.daily_position`
What the rebuild read an account as holding on each day of its record, holding by holding:
`account_id` (CASCADE), `sleeve_id` (CASCADE), `as_of_date`, `symbol`, `quantity` (from the trades
on file, read through `corporate_actions.adjusted_trades`, openings included; negative when short or
written), `price` (what the rebuild valued it at that day, per share or per contract), `priced`
(false when the day's close was missing and a price was carried); `UNIQUE(sleeve_id, as_of_date,
symbol)`, indexed on `(account_id, as_of_date)`. **Derived, never fact:** `rebuild_account` deletes
and writes every row of the account each time, as it does its rebuilt days, so it is filled by the
next rebuild of each account (`python -m app.cli rebuild-performance`). Never mixed into
`perf.daily_holding`, the custodian's own record. Read by what drove a period
(`services/period_drivers.py`), which takes the shares from here and the price from
`daily_holding` on a day the custodian recorded one.

### `index_bars` (public schema)
Market reference data, so it sits in `public`: the `perf` schema is for client data.

`symbol` (`SPX`, `DJI`, `NDX`), `bar_date`, `open`, `high`, `low`, `close`, `volume`,
`source`, `fetched_at`; `UNIQUE(symbol, bar_date)`. The market indices themselves, day by day,
as far back as the source gives them, kept for research. It is apart from `perf.daily_price` on
purpose: nothing that values an account or works out its own return reads this table. An
index may be chosen as a benchmark (`services/benchmarks.py`); its level leaves dividends
out, unlike the funds in `daily_price`, and the screens say so. The early
years of an index were published as a close only; those days have no `open`, `high` or `low`,
and none is filled in. Webull does not serve indices, so the rows come from Yahoo's chart feed
(`IndexHistoryService`): free and unofficial. Its terms have not been cleared for figures
shown to clients, which is an open item before go-live. Loaded from downloaded files with
`python -m app.cli load-index-file --symbol SPX --file <csv> --source <name> --replace`; the scheduler reads each session twice, at 10pm US Eastern that evening and again at 6am the next morning, once the source has finished the day's record
on weekdays and reads the last week again, so a figure the source corrects is taken.

### `perf.daily_price`
`symbol`, `price_date`, `close`, `source`, `fetched_at`; `UNIQUE(symbol, price_date, source)`.
`webull` closes are **adjusted for later splits and dividends** and the source restates the
whole series when a new one occurs, so a symbol's series is always replaced whole
(`PriceHistoryService.backfill`). `brokerage` closes are the price the brokerage put on a
holding the day it was captured, unadjusted. `manual` closes are entered by hand
(`python -m app.cli set-price`) for what no source prices: the year-end price an index option
is marked to, quoted per share. Also holds benchmark tickers (SPY, QQQ, AGG, DIA);
SPY's dates serve as the market calendar. Because the history is adjusted, a past holding is
valued by tying the series to the price it actually traded at and using only its movement
since (see `PerformanceBuildService`); an option assignment, which trades at the strike and not
the market, is not used to calibrate.

### `perf.corporate_action`
`symbol`, `effective_date`, `action_type` (`SPLIT` or `RENAME`), `ratio` (1 for a rename),
`new_symbol` (a rename's new ticker), `source`; `UNIQUE(symbol, effective_date, action_type)`.
Splits are recorded from the SPLIT rows in `brokerage_activities`; renames are entered with
`python -m app.cli add-ticker-change`.
A rename reads trades under the old ticker before it under the new one. Trades are never altered: `corporate_actions.adjusted_trades` restates
earlier trades in today's shares **on read** (4 shares at 1,000 before a 10-for-1 split is read
as 40 at 100), which every position, value and return calculation goes through.

### `cash_activities`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| sleeve_id | String(36) FK→sleeves.id | not null, **ON DELETE CASCADE** |
| activity_date | Date | not null |
| type | String(20) | `DIVIDEND` / `INTEREST` / `FEE` / `MARGIN_INTEREST` / `WITHHOLDING` / `CONTRIBUTION` / `WITHDRAWAL` / `TRANSFER` / `OTHER` |
| symbol | String(50) | nullable — the security the money relates to |
| amount | Numeric(18,2) | signed; positive is cash received |
| notes | Text | nullable |
| tax_kind | String(20) | nullable — what the row is for tax, as its source said: `qualified` / `ordinary` / `dividend_unsplit` / `cap_gain_lt` / `cap_gain_st` / `return_of_capital` / `in_lieu` / `other_income` / `foreign_tax` / `interest` / `margin_interest` (`cash_activity.TAX_KINDS`) |
| external_id | String(255) | not null, indexed — source-derived idempotency key |

Constraints: `UNIQUE(sleeve_id, external_id)`.

`tax_kind` is set by the readers from the row as received (Vanguard's report: its type, so
"Dividend" is `dividend_unsplit` unless the file says qualified or ordinary, "Capital gain
(LT)" / "(ST)" are `cap_gain_lt` / `cap_gain_st`, "Income" is 1099-MISC `other_income`,
"Withholding" `foreign_tax`; Plaid: its subtype, `plaid_reader.tax_kind_of`), so it can be read
again from `brokerage_activities`. A fund's capital-gain distribution is a `DIVIDEND` for returns
and only `tax_kind` keeps it apart. Rows stored before the column (migration `e7b3d9a1c4f2`) are
NULL until read again: `reread-plaid-history --apply` fills a Plaid row, uploading the same
custodian's file again fills one of its rows; neither changes an amount or a date. Deposits,
transfers and fees have none. Nothing in `perf` reads it; it is for the Tax page.

Non-trade money movements. Performance is securities-only (no cash balance), so only some of
these are returns: `FEE` and `MARGIN_INTEREST` (interest paid on money borrowed, a cost of
the account that the portal shows on its own line) always, and `DIVIDEND` / `INTEREST` / `WITHHOLDING` when paid on a
symbol the sleeve set has traded. They enter MWR as cash flows and TWR/monthly returns via
`cash_out`. Contributions, withdrawals, transfers and income on untraded symbols (a settlement
fund's interest) are stored for audit and never counted. See `CashActivityService.income_flows`.

### `brokerage_connections`
`status_checked_at` is when the source was last asked whether the link still shares data;
`disabled_at` is since when it has not (empty while active). Both are set by `discover` and by
`ConnectionService.check_links`, which the scheduler runs every six hours.

| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| client_id | String(36) FK→clients.id | not null, **ON DELETE CASCADE** |
| source | String(50) | the feed: `plaid` (the retired `snaptrade` rows went with the fresh start, migration `d1e5c3a8b2f6`) |
| external_user_id | String(255) | the user id the login was linked under at the source |
| external_connection_id | String(255) | the source's id for the login |
| institution | String(255) | e.g. "Vanguard" |
| status | String(20) | `active` / `broken` / `deleted` |
| access_token_enc | Text | nullable — a Plaid login's access key, encrypted with `PLAID_TOKEN_KEY` (`utils/secret_box.py`); never logged or returned |
| products | String(255) | nullable — Plaid products the login was linked for |
| consent_expires_at | DateTime(tz) | nullable — when the client's consent to share runs out, where the institution sets one |
| transactions_cursor | Text | nullable — where Plaid's bank and card transactions were last read to |

Constraints: `UNIQUE(source, external_connection_id)`. One row per login. The only secret is a
Plaid login's access key, kept encrypted.

### `brokerage_accounts`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| connection_id | String(36) FK→brokerage_connections.id | not null, **ON DELETE CASCADE** |
| external_account_ref | String(255) | the source's account id |
| name | String(255) | as reported by the brokerage |
| number_last4 | String(4) | nullable — only the last four characters are kept |
| account_fingerprint | String(64) | nullable, indexed — SHA-256 of the brokerage and the full account number, where the source shows one; the same account reached through a second login has the same value |
| account_id | String(36) FK→accounts.id | nullable, **ON DELETE SET NULL** — set when mapped |
| default_sleeve_id | String(36) FK→sleeves.id | nullable, **ON DELETE SET NULL** — where synced trades land |
| sleeve_routes | JSON | nullable — security type → sleeve id (`STOCK`, `ADR`, `OTHER`, `ETF`, `MUTUAL_FUND`, `OPTION`) and `CASH` for cash with no security; other types use `default_sleeve_id`. Null: everything goes to `default_sleeve_id` |
| sync_start_date | Date | nullable — earliest activity date to load; NULL = full history |
| status | String(20) | `unmapped` / `mapped` / `ignored`; Plaid also `matched`: linked to an account another feed still writes to, moved over later |
| initial_sync_completed | Boolean | false while the source is still loading history |
| transactions_synced_through | Date | nullable — the day the account's transactions are known complete through: the feed's own watermark, or the later day a file says it is complete through (a Vanguard report's "to" date, or a Through row in the template) |
| last_synced_at | DateTime(tz) | nullable — gates the 24h-per-account sync limit |
| last_reconciled_at | DateTime(tz) | nullable |
| reconciliation | JSON | nullable — `{matched, drifted[], unmatched_sells, skipped_rows}` |
| cash_balance | Numeric(18,2) | nullable — cash the source last reported; NULL means cash is not tracked |
| cash_balance_at | DateTime(tz) | nullable — when that was read |
| available_balance | Numeric(18,2) | nullable — a bank account's balance with what is pending (Plaid's `available`, what can be spent now); shown beside the balance, never recorded or read by the ledger |
| latest_balance | Numeric(18,2) | nullable — a plan's (401(k), 529) balance when Plaid sends it different from its holdings' total (newer); set at each refresh, None otherwise. Shown beside the holdings' day as `not_in_holdings` and in the account's value now; never recorded or read by the ledger |
| persistent_account_id | String(255) | nullable — Plaid: the institution's id for the account that survives a relink |
| mask | String(4) | nullable — Plaid: the real last four |
| plaid_type, plaid_subtype | String(30), String(50) | nullable — Plaid: `investment`/`brokerage`, `depository`/`checking`, `credit`/`credit card`, `loan`/`mortgage`, … |

Constraints: `UNIQUE(connection_id, external_account_ref)`.

Every account discovered under a login, mapped or not — kept apart from `accounts` because one
login exposes several accounts and some are never brought in. The mapped `Account` may belong
to a **different client** than the connection: one person's login reaches accounts they only
act on as agent, so `connection.client_id` is who holds the login, not who owns each account. Mapping creates the `Account`
and, for an investment account, a `FIFO` sleeve per strategy (Stocks, ETFs, Mutual funds, Options, Cash;
a bank, card or loan only Cash; see `sleeve_routing`). Accounts linked earlier had one sleeve under
"Unallocated", which `python -m app.cli split-into-strategies` sorts. Symbols can later be moved to other
sleeves of the same account (`POST /trades/reassign`); sync dedups across all of the account's
sleeves so moved trades are not re-imported.

**Routing a synced trade to a sleeve**, in order: (1) the sleeve of this account that already
holds the symbol — so a symbol never straddles sleeves and a manual reassignment sticks;
(2) `sleeve_routes[security_type]`; (3) `default_sleeve_id`. Cash activities follow their symbol; cash
with no symbol goes to `sleeve_routes["CASH"]`.

### `brokerage_activities`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| brokerage_account_id | String(36) FK→brokerage_accounts.id | not null, **ON DELETE CASCADE** |
| source_activity_id | String(255) | the source's id for the row (may change if reprocessed) |
| activity_date | Date | nullable |
| type | String(50) | the source's type string, unmapped (`BUY`, `SPLIT`, `REI`, …) |
| symbol | String(50) | nullable |
| outcome | String(40) | `trade` / `cash` / `skipped:<reason>` (`skipped:needs a look` for a file's row the reader cannot read, kept with its cash as money in or out; `…, on file` when a feed's row already moved that cash) |
| cash_amount | Numeric(18,2) | signed effect on the account's cash; 0 for a move between cash and its sweep fund |
| is_external_flow | Boolean | true for a deposit, withdrawal or transfer across the account boundary |
| payload | JSON | the row exactly as received |

Constraints: `UNIQUE(brokerage_account_id, source_activity_id)`.

Rows whose `source_activity_id` starts `vanguard:` were added from the custodian's own activity
report (`services/vanguard_report.py`), not fetched: `type` is `VANGUARD REPORT <type>` and
`payload` the report's line. Only rows not already on file are added, so their `cash_amount`
completes the cash ledger instead of counting twice. Re-deriving from the feed skips them.

Every activity the source returned, **including the rows we skip** (options, splits, rows with
no symbol). `trades` and `cash_activities` are a simplified reading of these: they drop the
settlement date, actual cash amount, currency/FX and the source's own type. Keeping the
originals means that reading can be redone when the rules change, without another pull from a
source limited to one per account per day. Re-fetched rows replace the stored copy.

### `pending_activities`
| Column | Type | Notes |
|---|---|---|
| id | String(36) PK | uuid |
| brokerage_account_id | String(36) FK→brokerage_accounts.id | not null, **ON DELETE CASCADE**, indexed |
| transaction_id | String(255) | Plaid's id for the pending transaction |
| activity_date | Date | Plaid's date for it |
| amount | Numeric(18,2) | signed for the holder: money arriving is positive |
| description | String(255) | nullable — the merchant or the institution's name for it, tidied on read |

Constraints: `UNIQUE(brokerage_account_id, transaction_id)`.

A bank or card transaction the institution has **not posted yet** (`services/pending_activity.py`).
It is kept **beside** the record and is never part of it: `cash_balance` is Plaid's `current`
(posted items only), so `trades`, `cash_activities`, `brokerage_activities`, the cash ledger, the
daily record and the record's checks never see these. A pending row can change amount (a tip) or
vanish (a released hold), and when it posts Plaid sends it again under a new id. So the table
follows `/transactions/sync` as it is: a pending row added or modified is stored, one removed (or
named by a posted row's `pending_transaction_id`) is deleted. The portal lists them first in an
account's activity and states their totals beside the balance (`PortalAccount.pending`); nothing
adds them to a figure.

### Cash and whole-account returns

There is no cash table. `CashLedger` (`services/cash_ledger.py`) derives the balance on any
date as `brokerage_accounts.cash_balance` minus every `brokerage_activities.cash_amount` dated
after it — today's reported balance walked backwards. The balance before the first activity is
the account's opening cash: the record opens the market day before at it (and at any opening
trades), with nothing moved in, so money already there is never read as a gain.

Views of **whole accounts** (account and client level) include it where it is known: value is
securities plus cash, a trade or dividend only moves value between the two, and the only money
in or out is an `is_external_flow` row. Sleeve and strategy views stay **securities-only**
(BUY = money in, SELL = money out), so a level's children do not sum to it: the difference is
cash. Accounts with no reported balance (CSV, Sheets) are securities-only at every level, and a
client mixing both kinds is measured with each account on its own basis.

## The `md` schema — market data

Reference data about securities and indices that belongs to no client (`backend/app/md/`).
Two kinds of table: **current** tables hold one row per thing and are what screens join to;
**history** tables (suffix `_hist`) hold dated rows keyed by the thing and the date. A loader
writes both in one transaction, and every current table can be rebuilt from its history.
Nothing in `perf` reads `md`. Its jobs run only in the `md-worker` process. Its migrations are a
history of their own (`migrations_md/`, `alembic -n md upgrade head`), with the version table at
`md.alembic_version`, its tables are in their own metadata (`app/md/base.py`), and
`MD_DATABASE_URL` can put it in a database of its own.

Built so far: index membership, identifiers, sector and industry; prices and fundamentals follow.

**Views for the portfolio engine** (migration `d4a7c2e9f1b3`), the only part of `md` the engine's
login may read; each comment starts "For the portfolio engine":

- `md.security_list`: `symbol`, `name`, `kind`, `currency`, `status`, `in_index` (a member of
  an index today), `tracked` (a tracked fund now). Every security ever in an index market data
  follows (`index_member_hist`), and every tracked fund: never a security added only because a
  client holds it.
- `md.security_close`: `symbol`, `price_date`, `adj_close` (splits and dividends, a total
  return), `currency`, `source`, for the securities in `security_list`. `source` is `webull`, or,
  for a fund whose older closes passed their checks, `yahoo` for the days before Webull's first,
  scaled on each read so the two meet on that day.
- `md.index_close`: `symbol` (without `^`), `price_date`, `close` (a price return), `source`.

**Macro series** (migration `f2c8a6e4d1b9`, `app/md/macro.py`, job `md_macro_series`):

- `md.macro_series`: one row per series in `macro.SERIES` (`code`, FRED's id; `source`; `area`:
  growth, inflation, policy or conditions; `name`, `units`, `frequency`, `seasonal` as FRED gives
  them; `first_observed`, `last_observed`; `revisions_through`, the day every revision has been
  read to).
- `md.macro_value_hist`: a value for one period (`observed`) as it was known from `known_from` to
  `known_to` (empty while it is the latest). A revision starts a new row the day it was published
  and ends the one before. The first run reads FRED's whole history of revisions; each later run
  reads them again from a week before the last, so repeating it changes nothing. FRED's answers
  are kept in `md.source_file`: each series' first whole read for good, a nightly read for 90 days.
- Shiller's S&P data (`md/shiller.py`) is kept in the same two tables, `source` `shiller` and `area`
  `valuation`, each value known from the day it was fetched.
- So are the figures `md-fund-figures` fetches by hand: bond funds' yields (`FUND_YTM_<fund>`, area
  `valuation`, observed on the day the fund's figures describe) and BlackRock's expected returns
  (`SURVEY_BLK_<asset>`, area `survey`, observed on the day its data is as of). Codes hold up to 60
  characters.
- Views for the engine: `md.macro_series_list` and `md.macro_value` (`code`, `observed`, `value`,
  `known_from`, `known_to`).

**Older fund closes** (migration `e7b3d1f5a9c2`, `app/md/backfill.py`, loaded by hand with
`md-backfill`):

- `md.price_adj_backfill`: a fund's adjusted close (`security_id`, `source`, `price_date`,
  `adj_close`, `source_file_id`) from a source other than Webull (Yahoo), for the years before
  Webull's. Kept apart from `price_adj_daily`, so Webull's series, and Research, never mix sources.
  Each load replaces the fund's rows from that source; every answer is kept in `md.source_file`.
- `md.price_adj_backfill_check`: per fund and source, whether its older closes may be joined
  (`joined`) and why (`note`): the overlap with Webull (`overlap_days`, `days_apart_share`,
  `worst_day_gap`, `year_gap`), before Webull's first day (`impossible_days`, `longest_gap`),
  and the fund company's yearly NAV returns (`issuer`: `agrees`, `differs`, `not_available`,
  `not_run`; `issuer_years`, `issuer_gap`, `issuer_drift`). Where the company sides with the older
  source and Webull's own years are off (`webull_off_years`, the days in `webull_misses`), the
  fund joins and the Market data page lists Webull's misses. Worked out again by every load and by
  `md-backfill --check-only`, from the rows and the kept files.

They are the engine's contract: Postgres refuses to drop or retype a column a view uses, so a change
that would break the engine fails in `md`'s migration. The migration grants them to
`SAA_ENGINE_USER` when that login exists, and `saa/sql/create_login.sql` grants every view so
marked, so either may come first.

| Table | Kind | One row per | Notes |
|---|---|---|---|
| `md.market` | current | market where a ticker means one thing | `code` (`US` for all American exchanges; a MIC abroad), `name`, `country`, `currency`, `timezone`, `mic`. Only `US` is on file; every feed is American |
| `md.company` | current | legal company | name, SEC `cik` (unique), `sic_code`, `fiscal_year_end`, `country`; filled in later phases |
| `md.security` | current | tradable line (share class, ETF, ADR, fund) in one market | `market_code`, `currency` (as quoted), `share_class_figi` and `isin` (not unique: they follow a share class across markets; empty for now), `kind` (`stock`, `etf`, `adr`, `fund`, `preferred`, `other`), `exchange`, `figi` and `webull_id` (unique, later), `status`, `company_id` |
| `md.security_symbol` | current | security | its ticker today, in the app's spelling (`BRK.B`), and its `market_code`; unique on the two: the lookup from a symbol to its security |
| `md.security_symbol_hist` | history | security × span | every ticker used, its `market_code`, `valid_from`/`valid_to`, and which `source` first gave it; indexed on `symbol` |
| `md.index_def` | current | index | `code` (`SP500`, `R1000`, `R2000`, `R3000`), `owner`, `method` (`fund_file`, `official_list`, `union`), `source` (e.g. `ishares:IVV`), `parts` (for a union), the member-count range a file must fall in to be applied, `level_symbol` |
| `md.index_member` | current | index × member today | `since`: the date of the file that first showed it |
| `md.index_member_hist` | history | index × security × span | `valid_from`, `valid_to` (the first date it is no longer a member; empty while a member), the `source_file` that showed the joining |
| `md.index_weight_hist` | history | index × security × day | `weight` (percent of the index's fund, as its holdings file gave it), `as_of`, the `source_file_id`; stored by each membership run and from files already kept (`md-index-weights`); S&P 500, Russell 1000 and Russell 2000 only (the Nasdaq-100 and the Dow have no membership, the Russell 3000's fund holds a sample) |
| `md.sector` | current | GICS sector (11, seeded) | `code` (`IT`, `HC`, `FIN`, `CD`, `CS`, `COM`, `EN`, `IND`, `MAT`, `RE`, `UT`), `name`, `sort` |
| `md.industry` | current | industry as a source names it | `scheme` (`webull`, `sec`, `manual`), `name` (unique per scheme), Webull's `industry_group`, SIC `source_code`, the `sector_code` it sits under and `sector_basis` (`ishares_majority`: the GICS sector most of its index members carry; `sic_map`; `manual`, never recomputed) |
| `md.security_classification` | current | security | the sector and industry in force, `sector_source` and `industry_source` (`manual`, `ishares`, `webull`, `sec`), `as_of` |
| `md.security_classification_hist` | history | security × source × span | what each source said: `sector_code`, `industry_id`, and its own words (`raw_sector`, `raw_industry`, `raw_code`) |
| `md.source_file` | operations | downloaded file | the file exactly as received (gzip), `sha256`, `as_of`, `rows`; unique `(source, name, as_of)` |
| `md.job_run` | operations | job run | `job`, start and finish, `outcome` (`ok`, `failed`), `requests`, `rows_written`, `note`; System status reads it |
| `md.tracked_fund` | current | fund priced alongside the index members | `security_id`, `asset_group` (`benchmark`, `sector`, `broad_market`, `international`, `long_bond`, `gold`, `silver`, or any word given by hand), `added_on`, `removed_on` (the row and its prices stay), `note`. The migration adds 24 generic funds |
| `md.price_daily_hist` | history | security × market day | prices as traded, never adjusted: `open`, `high`, `low`, `close`, `volume`, `currency`, `last_trade_at`, `source` (`webull_snapshot`). Never overwritten. Indexed on `price_date` |
| `md.price_adj_daily` | history | security × market day | `adj_close`: adjusted for later splits and dividends (a total return), `fetched_at`. About five years from Webull; refreshed and rescaled when the source rewrites a series. What every return reads. Indexed on `price_date` |
| `md.index_level_hist` | history | index level × market day | `symbol` (our code without the `^` shown on screens: `SPX`, `NDX`, `DJI`, `RUI`, `RUT`, `RUA`, `VIX`, and Indian indices such as `NSEI`, `NSEBANK`), `close` (a price return, in the index's own currency: rupees for Indian ones; `md/levels.py` `INDEX_LEVELS_INFO` says which), `source`, `fetched_at`. `md.index_def.level_symbol` links an index to its level |
| `md.day_return` | view | security or index × trading day | `ret`, `year`, `month`, `weekday`, `trading_day_of_month`, `trading_days_left`, `kind`, `basis`; the first month on file is left out |
| `md.week_return`, `md.month_return` | materialized views | security or index × ISO week / month | `ret` from the previous period's last close, `period_start`, `last_day`, `kind`, `basis`; ended periods only; refreshed nightly (`md_refresh_returns`) |

`md.company` also carries `sic_description`; `md.security` carries `profile_checked_at` (when
Webull's company profile was last asked for).

**Identifiers** (daily, 5:00 Eastern): Webull's instrument list gives each security its
`webull_id` (and marks ETFs); the same Webull id under a new symbol is a ticker change, recorded as
a new `security_symbol_hist` span. The SEC's tickers file links securities to `md.company` by CIK,
and each company's submissions give its SIC code and fiscal year end (a few hundred a run).
OpenFIGI gives the composite FIGI. Spellings differ by source (`BRK B` at Webull and iShares,
`BRK-B` at the SEC, `BRK/B` at OpenFIGI); all are stored as `BRK.B`.

**Classification** (nightly, 10:30 Eastern; Saturdays also refresh profiles older than 30 days).
Sector: manual, then iShares (GICS, for index members), then the sector of the security's Webull
industry, then the SEC code mapped to a sector. Industry: manual, then Webull, then the SEC's
description. Each source's view is kept with dates; only a change opens a new span.

**Membership rules.** The S&P 500, Russell 1000 and Russell 2000 come from iShares' daily
holdings of IVV, IWB and IWM: equity lines only, tickers in the app's spelling, warrants and
rights left out. The Russell 3000 is the Russell 1000 together with the Russell 2000 (its own
fund holds a sample). A file is applied only when its member count is in the index's range and it
is not older than what is on file, so a bad download can never empty or roll back an index. State
Street's SPY file is read as an independent check of the S&P 500; differences are reported, not
applied. Every security clients hold is added to `md.security` too (options excluded; brokerage
placeholders that are not tickers skipped).

## The `saa` schema — the portfolio engine

The engine in `saa/` (strategic asset allocation) keeps its own records here: the policy and its
versions, each run's frozen inputs, and later its prompts, outputs and proposals. Market facts are
not kept here but once, in `md`, which the engine reads through views.

- `saa.policy` (`id`, a short name such as `paper`; `name`) and `saa.policy_version` (`policy_id`,
  `version`, `approved_by`, `approved_at`, `note`), with the version's `saa.policy_asset` (asset
  class `code`, `name`, `group`, its fund's `symbol`), `saa.policy_benchmark` (`symbol`, `weight`:
  60/40 is SPY and AGG) and `saa.policy_limit` (`code`, `hard`, `low`, `high`, `description`). A
  stored version is never changed or removed (trigger `saa.refuse_change`).
- `saa.run` (`id`, the policy version, `as_of`, `frozen_at`, `digest` of every frozen row, `note`),
  with `saa.run_return` (`symbol`, `day`, `ret`, a day's total return, `source`) and
  `saa.run_macro` (`code`, `observed`, `value`, `known_from`: as known on `as_of`). Frozen rows are
  never changed; a run may be removed whole, its rows with it. About 115,000 returns and 135,000
  macro values per run of the paper's policy.
- A run's results, stored once by `python -m saa report --store` and never changed:
  `saa.run_estimate` (`symbol`, `method`, `value`, `why`: each class's expected return by each method
  and the blend), `saa.run_portfolio` (`name`, `kind` candidate or ensemble, `group`, `does`,
  `why_not`, expected return and volatility, tracking error, deepest fall, `stress_fall` and
  `stress_note` from the 2008 test, `refused`, `verdict`) and
  `saa.run_weight` (`name`, `symbol`, `weight`).
- `saa.prompt` (`name`, `version`, `text`, `approved_by`, `note`): an agent's instructions, kept here
  and not in the repository; a version is never changed or removed. `saa.agent_call` (`run_id`,
  `agent`, the prompt version, `model_asked`, `model_served`, `effort`, `sent`, `answer`,
  `stop_reason`, tokens, `request_id`, `accepted`, `problem`): every call to Claude, never changed.

- Owned by the engine's own login (`saa/sql/create_login.sql`), which has no rights in `public` or
  `perf` and in `md` only on the views granted to it. It cannot create schemas or roles.
- Its own migrations (`saa/migrations/`, version table `saa.alembic_version`), run by the engine
  (`python -m saa migrate`), never by the backend.
- Nothing in `public`, `perf` or `md` refers to it, and the app never reads it today.

## Sign-in and access

Six tables, none of them part of the portfolio hierarchy.

### `users`
One row per login: `email` (unique, stored lower-case), `name`, `role` (`admin` | `advisor` |
`client`: the admin is the platform's super user, an advisor manages the clients assigned to
them, a client sees their own accounts and what the guardrails allow), `client_id` (unique,
CASCADE; set for a client login and NULL for an admin or advisor, enforced by a CHECK), `password_hash` (scrypt; NULL until the person accepts their invite, and such a user
cannot sign in), `is_active`, `failed_attempts`, `locked_until`, `last_login_at`. One login per
client. The sign-in `email` is the admin's or advisor's to set, at the invite and afterwards
(`AuthService.change_email`), and may differ from the client's contact email in `clients.email`:
it has to when that address already belongs to another login. The first admin is created with `python -m app.cli create-admin`; only an admin invites an
advisor (`POST /api/v1/auth/advisors`).

### `user_sessions`
A signed-in browser: `user_id` (CASCADE), `token_hash`, `expires_at`. The browser holds a random
token in an http-only cookie (`achalara_session`); only its SHA-256 digest is stored. Setting or
changing a password deletes the user's other sessions.

### `auth_tokens`
A one-time link: `user_id` (CASCADE), `purpose` (`invite` | `reset`), `token_hash`, `expires_at`,
`used_at`. Invites last 7 days, resets 24 hours. Only the digest is stored, so the link is shown
once, when it is created. A new link replaces an earlier unused one of the same purpose.

### `account_access`
What an owner has shared. Exactly one grantee: `client_id` (a client) or `user_id` (an advisor's
login), `account_id` (CASCADE), `UNIQUE` per grantee and account. `level` is `view` (the only
value now; transact authority is to come), `hidden` is the grantee's own "Stop seeing" (the owner
is not told). Nobody else sees an account: owners need no row, and being a spouse or guardian
gives none.

### `account_groups` and `account_group_members`
A client's own named groups of accounts, which the landing page's account list can be grouped
by ("My groups"). `account_groups`: `client_id` (CASCADE), `name` (`UNIQUE(client_id, name)`,
compared case-insensitively by the service), `position` (order in the list).
`account_group_members`: `group_id` (CASCADE), `account_id` (CASCADE),
`UNIQUE(group_id, account_id)`. A group belongs to the client, not to a login, so an advisor
previewing that client's portal sees the same groups. Grouping grants nothing: a member must be
an account the client can already see, and one they stop seeing drops out when the group is read
(`AccountGroupService`).

### `tax_returns`, `tax_return_members` and `tax_carryovers`
Who files together for a tax year (`models/tax_return.py`, `services/tax_return_service.py`).
Nothing is combined for tax by itself: a share, a spouse link or joint ownership never puts two
people on one return, and with no joint return in force everyone files alone, which needs no row.

- `tax_returns`: a joint return proposed for `tax_year` (indexed), `proposed_by_user_id` (SET NULL),
  `withdrawn_at` (set when either member withdraws; the row is kept).
- `tax_return_members`: `return_id` (CASCADE) and `client_id` (CASCADE, indexed) together the
  key; `confirmed_at` and `confirmed_by_user_id` (SET NULL), the person's own login. A return is
  **in force** when it is not withdrawn and every member has confirmed it; the proposer is
  confirmed by proposing. A person is on at most one open (proposed or in force) return per year.
  No index holds that, since the year and the withdrawal are on `tax_returns` and the person on
  `tax_return_members` and a partial index cannot span two tables: the service checks it with both
  people's `clients` rows locked (`SELECT … FOR UPDATE`).
- `tax_carryovers`: the capital loss carried into `tax_year`, entered by hand from the prior
  return (never worked out by chaining years). Exactly one of `return_id` (a joint return,
  CASCADE) and `client_id` (one person filing alone, CASCADE) is set (`tax_carryover_one_owner`);
  `short_term` and `long_term` are `Numeric(18,2)`, zero or less (`tax_carryover_is_a_loss`);
  `UNIQUE(tax_year, return_id)` and `UNIQUE(tax_year, client_id)`; `entered_by_user_id`,
  `entered_at`, `note`. No row is "not entered".

### Who may call what
Applied in one place, `app/api/deps.py::require_access`, where each router is mounted:

| Caller | May |
|---|---|
| Nobody signed in | `/`, `/health`, `/api/v1/auth/login`, the invite/reset link routes, and the invitation form |
| Advisor | Everything |
| Client user | Read only: `/clients/{their client}` roll-ups; any account they own or were granted and everything beneath it (sleeves, positions, trades, performance, the report); benchmarks |

A client user is refused the client list, strategies, admin, brokerage connections, every write,
and the roll-ups of a client who only shared one account with them.

## Performance roll-ups

Returns are computed by resolving a level to its set of sleeve ids and running one calc over
the **merged** trade stream (not by averaging child returns):

| Level | Sleeve set | Endpoint |
|---|---|---|
| Sleeve | `[sleeve_id]` | `GET /clients/{c}/accounts/{a}/sleeves/{s}/performance` |
| Account | all sleeves where `sleeve.account_id = a` | `GET /clients/{c}/accounts/{a}/performance` |
| Client | all sleeves where `sleeve.account.client_id = c` | `GET /clients/{c}/performance` |
| Strategy | all sleeves where `sleeve.strategy_id = s` | `GET /strategies/{s}/performance` |

Each returns `{ level, id, name, summary, timeseries, children }`.

### Reading performance

| What | Endpoint |
|---|---|
| Periods by `grain=day\|week\|month\|quarter\|year` | `GET …/performance/periods` at sleeve, account, client and strategy level |
| Report figures (period returns, activity, drawdowns, risk) | `GET /clients/{c}/accounts/{a}/performance/statistics` |
| The account report (PDF or HTML) | `GET /clients/{c}/accounts/{a}/report` |
| Summary, value series, weekly returns series, monthly returns | the existing `…/performance`, `…/performance/returns-series`, `…/performance/monthly` |

All are read from `perf.daily_valuation` where it has been built. For a sleeve set with no daily
rows yet (trades entered without a rebuild), the existing endpoints fall back to calculating
from trades. Rebuild the reconstructed rows with `POST /admin/rebuild-performance` (pass
`account_id` to scope to one account).

## Notes / known trade-offs

- **`strategies.name` is unique case-insensitively** (`uq_strategy_name_lower` on
  `lower(name)`). The auto-route CSV import and `POST /strategies` both resolve names
  case-insensitively, so "Growth"/"growth" map to one definition (first-seen casing is kept).
  `POST /strategies` returns 409 on a case-insensitive duplicate.
- **`UNIQUE(sleeve_id, external_id)` is the primary trade dedup** (multiple NULLs allowed, so
  API-entered trades are unaffected). `IngestionService` treats a matching `external_id` **or**
  a matching `(date, symbol, qty, price)` tuple as a duplicate, so trades without an
  `external_id` still dedup as before. Quantity and price compare as normalized `Decimal`s,
  not floats, so fractional share counts compare exactly.
- **Brokerage trades dedup on `external_id` alone.** For sources whose id is a complete
  identity (`plaid`, and `vanguard:` rows from a custodian's file), the legacy tuple is not consulted: it has no action, so it would drop
  one leg of a same-day buy and sell at one price, which real brokerage data contains.
- **Options are trades counted in contracts.** `symbol` is the OCC symbol, `security_type` is
  `OPTION`, `quantity` is the contract count and `price` is **per contract** (the per-share
  quote × 100). An expiry or assignment is a closing trade at price 0, which is why
  `trades.price` allows zero (`non_negative_price`). Writing an option is a short position.
- **Assigned options.** Stored as the brokerage reports them (the option closing at price 0, the
  shares trading at the strike) and read with the premium moved onto the shares; see
  `corporate_actions.assignment_adjustments`. Cost and realised gains therefore follow the tax
  treatment. Wash-sale adjustments are not modelled: where shares were sold at a loss and bought
  back within 30 days, the brokerage's cost is higher than ours.
- **Brokerage coverage gaps are counted, not hidden.** Splits, mergers and rows with an
  unresolvable symbol are skipped by the connector and tallied per sync in `skipped_rows`; the
  resulting share-count differences appear in the account's reconciliation.
- **Stored source rows can be re-read.** `ConnectionService.rederive` runs an account's
  `brokerage_activities` through the current mapping and adds whatever is new, with no call to
  the source.
- **`google_sheet_row_id` is retained but no longer the dedup path**: Google Sheets is no longer
  a source (the sheet sync was retired); the column keeps what earlier trades came from and stays
  available for a future row-id-keyed source.
- **Migration `fe521b07fb54` is Postgres-guarded** and preserves each old strategy id as its
  sleeve id so child FK values didn't need rewriting. SQLite/tests build from the models via
  `create_all`. The follow-up migration `95798c4a2a9a` adds the case-insensitive unique index
  on `lower(name)` (portable across Postgres and SQLite).
