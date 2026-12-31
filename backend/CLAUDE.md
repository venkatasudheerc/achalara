# CLAUDE.md — Backend

This file provides guidance to Claude Code when working in `backend/`.
Read the root `../CLAUDE.md` first for shared context (project overview, Sleeve model, monorepo layout) and `./connectors/CONNECTORS.md` for universal brokerage connector guidance.

## Tech Stack

- **Framework:** FastAPI 0.104 (sync `def` handlers run in the threadpool)
- **ORM:** SQLAlchemy 2.0 with sync `Session` (never `AsyncSession`)
- **Migrations:** Alembic
- **Database:** PostgreSQL 15 (Docker); SQLite in-memory for tests (built via `create_all`)
- **Validation:** Pydantic v2
- **Scheduler:** APScheduler 3 (`BackgroundScheduler`), started/stopped in the lifespan hook, jobs kept in memory
- **Testing:** pytest + httpx `TestClient`
- **Linting:** Black, Flake8

UUID (`String(36)`) primary keys on all models. Timestamps are tz-aware via `BaseModel`.

## Commands

Run from the repo root (`Achalara/`). The venv lives at `backend/venv/`.

```bash
# Start infra (Postgres)
cd backend && docker-compose up -d

# Run the server (from backend/, with venv active)
uvicorn app.main:app --reload --port 8000      # Swagger UI at /docs

# Tests (offline by default — never hits a third-party API)
backend/venv/bin/pytest backend/tests -v
backend/venv/bin/pytest backend/tests --cov=backend/app          # with coverage
backend/venv/bin/pytest backend/tests/test_sleeves.py -v         # single file
backend/venv/bin/pytest backend/tests/test_performance.py::test_name -v   # single test

# First admin login (run from backend/, asks for a password)
python -m app.cli create-admin --email you@example.com --name "Your Name"

# The lot method a brokerage ran past sales with, from its realised lot details (shows only; --apply writes and rebuilds)
python -m app.cli set-lot-method --account 5678 --method MIN_TAX [--symbol XYZ] [--from 2026-10-16] [--to 2026-12-31] [--apply]

# The order a brokerage took one symbol's same-day trades in, from its lot details (lists them numbered; --order 2,1 --apply stores it and rebuilds; --clear forgets it)
python -m app.cli set-day-order --account 5678 --symbol XYZ --date 2026-02-19 [--side BUY] [--order 2,1 | --clear] [--apply]

# Year-end price of an index option (per share, as quoted), for its year-end mark
python -m app.cli set-price --symbol SPX271217P06000000 --date 2026-12-31 --close 312.40

# Add what a custodian's activity report holds that is not on file (shows only; --apply writes)
python -m app.cli import-vanguard-report --account 5678 --file customActivityReport_12345678.xlsx

# Sort accounts linked as one sleeve into Stocks, ETFs, Mutual funds, Options and Cash (shows only; --apply writes)
python -m app.cli split-into-strategies [--account 5678] [--apply]

# A split recorded twice (same symbol within three days) makes shares never held: shows them; --apply removes the later copies and rebuilds
python -m app.cli repair-duplicate-splits [--apply]

# Rebuild every account's daily record now, or one by its last four (also fills perf.daily_position); safe to repeat
python -m app.cli rebuild-performance [--account 5678]

# Copy market data's sector for each held symbol into the app now (the 6:20 AM job does it daily)
python -m app.cli sector-copy

# A company now trades under a new ticker: read its earlier trades under it (rebuilds what traded it)
python -m app.cli add-ticker-change --from OLD --to NEW --date 2025-06-02

# The morning's Plaid refresh, now (every active login, or one client's); safe to repeat
python -m app.cli plaid-refresh [--client "Pat Example"]

# A feed's purchase a custodian's file already counts (one feed row for several file rows): shows them; --apply removes them and rebuilds
python -m app.cli repair-feed-twins [--apply]

# A feed trade with no symbol still counting its cash beside the file's row naming it: shows them; --apply takes their cash back and rebuilds
python -m app.cli repair-unnamed-on-file [--apply]

# A cash management account's sweeps stored as money in or out before they were set aside: shows them; --apply sets them aside and rebuilds
python -m app.cli repair-bank-sweeps [--apply]

# A 401(k) or 529's recorded days with cash it never held (a balance a day newer than its holdings): shows them; --apply sets it to nothing and rebuilds
python -m app.cli repair-plan-cash [--apply]

# An investment account's whole Plaid history read again by today's reader: shows which stored rows read differently and which are not on file; --apply stores the ones on file and rebuilds (--add-new adds the rest too)
python -m app.cli reread-plaid-history [--account 5678] [--apply] [--add-new]

# A holding with no ticker (a plan's trust, a 529's portfolio) is a fund: shows those outside an account's Mutual funds strategy; --apply moves them there and rebuilds
python -m app.cli move-named-funds [--apply]

# Read only: what Plaid calls each security a login holds, and whether the app reads it (a holding with no ticker is not read)
python -m app.cli plaid-securities [--client "Pat Example"]

# Read only: Plaid's own answer for one login as JSON (no --product lists the logins; account and routing numbers removed, the key never printed)
python -m app.cli plaid-raw [--login "Vanguard" --client "Pat Example" --product liabilities] [--account <Plaid's account id>] [--days 30] [--rows 100]

# Read only: do a new Plaid login's trades match what another login's feed of the same account stored?
python -m app.cli compare-feeds --client "Pat Example" [--days 90]

# Bond funds' yields and BlackRock's forecasts, for the engine (by hand, before a run)
python -m app.cli md-fund-figures

# Funds' older adjusted closes from Yahoo, checked against Webull's and the fund company's (by hand, once; --check-only fetches nothing)
python -m app.cli md-backfill [--symbol SPY] [--check-only]

# Market indices' daily bars, for research: load a downloaded file, then top up
python -m app.cli load-index-file --symbol SPX --file SP500_daily.csv --source some-name --replace
python -m app.cli load-index-history

# Migrations (run from backend/)
alembic upgrade head
alembic revision --autogenerate -m "description"

# Market data's migrations are a separate history (migrations_md/)
alembic -n md upgrade head
alembic -n md revision --autogenerate -m "description"

# Format / lint (from backend/)
black app/
flake8 app/
```

`backend/infra.sh` wraps common docker/db operations.

## Architecture

Request flow: **route → service → ORM model**. Routes are registered in `app/main.py`:

| Prefix               | Router                                                  |
| -------------------- | ------------------------------------------------------- |
| `/api/v1/clients`    | `clients`, `accounts`, `sleeves` (nested under clients) |
| `/api/v1/strategies` | `strategies` (firm-wide definitions)                    |
| `/api/v1/trades`     | `trades`                                                |
| `/api/v1/admin`      | `admin` (status, market-data status, ticker changes, rebuild-performance) and `invitations` (the requests' list) |
| `/api/v1/auth`       | `auth` (sign-in, invite/reset links, users) and `/clients/{id}/account-access` |
| `/api/v1/portal`     | `portal` (a client's accounts read together: accounts, overview, positions, trades, realised gains, performance; CSV; the client's own account groups; where the data comes from, `connections`) and `portal_tax` at `/api/v1/portal/tax` (who files together, the carried loss, the year so far, losses you can use) |
| `/api/v1`            | `performance` (periods by grain, statistics, account report)            |
| `/api/v1/research`   | `research` (market insights from `md`, for every signed-in user; read-only) |

**Performance roll-ups** (`services/performance_service.py`): a level resolves to a _set of sleeve ids_, then one calc runs over the **merged** trade stream — returns are NOT averaged from child returns. Account = all sleeves in the account; Client = all sleeves under the client's accounts; Strategy = all sleeves for that strategy. Each response is `{ level, id, name, summary, timeseries, children }`.

### Key files

| File                                    | Purpose                                                                                 |
| --------------------------------------- | --------------------------------------------------------------------------------------- |
| `app/main.py`                           | App startup, router registration, lifespan (scheduler start/stop)                       |
| `app/config.py`                         | `Settings` reads `.env` (`database_url`, `scheduler_enabled`, Webull keys) |
| `app/db/database.py`                    | Sync engine, `SessionLocal`, `get_db()` dependency                                      |
| `app/services/performance_service.py`   | Resolves sleeve sets and dispatches MWR/TWR calc                                        |
| `app/services/mwr_calculation.py`       | IRR solver (Money Weighted Return)                                                      |
| `app/services/twr_calculation.py`       | Geometric linking (Time Weighted Return)                                                |
| `app/services/portfolio_calculation.py` | Position tracking, weighted-avg cost basis, `persist_positions`                         |
| `app/services/tax_lots.py`              | Lot matching (FIFO / MinTax) and the brokerage's reading of each closed lot             |
| `app/services/trade_ingestion.py`       | Row validation + **duplicate detection** (intentional — do not skip)                    |
| `app/services/connection_service.py`    | The shared ingest of a feed's or a file's rows (`ingest_batch`) and the holdings reconciliation |
| `app/services/plaid_refresh_service.py` | The daily Plaid refresh: transactions, balances, holdings; records the day before         |
| `app/services/account_health.py`        | Each account's record: complete, provisional or incomplete, and where to download from    |
| `app/models/perf.py`                    | The `perf` schema: daily valuation, holdings, prices, corporate actions                  |
| `app/services/performance_build_service.py` | Rebuilds reconstructed daily rows from trades, prices and cash; `dietz_factor`       |
| `app/services/opening_position.py`      | What an account held before its history: worked back, stored as opening trades           |
| `app/services/daily_capture_service.py` | `record`: stores the institution's holdings, cash and total for a day as observed rows   |
| `app/services/performance_stats_service.py` | Periods, account activity, drawdowns, risk — all read from daily rows                |
| `app/services/price_history_service.py` | Daily closes from Webull for held securities and benchmarks                             |
| `app/services/index_history_service.py` | Daily bars of the market indices (`index_bars`), for research only                        |
| `app/services/benchmarks.py`            | The one list of benchmarks a return may be compared with, and their closes              |
| `app/services/corporate_actions.py`     | Splits; `adjusted_trades` restates trades in today's shares on read                     |
| `app/services/report_service.py`        | The account performance report (HTML template → PDF)                                    |
| `app/services/cash_ledger.py`           | Cash balance on any date, worked back from the brokerage's reported balance             |
| `app/services/cash_activity_service.py` | Dividends/fees persistence + `income_flows` (which cash counts as returns)              |
| `app/services/trade_reassignment.py`    | Move a symbol's history (trades, cash and recorded holdings) between sleeves of one account |
| `app/services/sleeve_routing.py`        | One sleeve per strategy in a linked account, and which security type goes to which      |
| `app/services/strategy_split.py`        | Sorts an account linked as one "Unallocated" sleeve into those sleeves (`plan`, `apply`) |
| `app/services/vanguard_report.py`       | Reads Vanguard's activity report; plans and adds only the rows not on file               |
| `app/services/account_import_service.py` | Upload and import: the template, preview, import and the holdings check, for every door |
| `app/md/`                               | Market data (`md` schema): securities, index membership; its own worker (`app/md/worker.py`) |
| `app/md/read.py`                        | What the app may ask market data: the one way in from outside the package                |
| `app/md/insights.py`                    | Market insights and `TOOLS`, the registry the Research page and a future chatbot call     |
| `app/services/held_symbols.py`          | The symbols held, handed to market data so it never reads client data                     |
| `app/services/sector_copy.py`           | The daily copy of each held symbol's sector from market data (`security_sectors`)          |
| `app/utils/symbols.py`                  | Every source's spelling of a ticker (`app_symbol`, `webull_symbol`, `figi_symbol`)        |
| `app/utils/webull_signing.py`           | Signing a Webull request, shared by the app's client and the market-data jobs            |
| `app/services/status_service.py`        | The advisor's system status: jobs, brokerage accounts, data freshness, backup, warnings |
| `app/services/run_log.py`               | In-memory record of job runs and recent warnings since the app started                  |
| `app/services/job_history.py`           | Job runs kept in `job_runs`; which run was missed while the server was down             |
| `app/services/scheduler.py`             | APScheduler lifecycle, the one list of jobs (`_schedule`) and `catch_up`                |
| `app/services/market_price.py`          | Position price updates / persistence                                                    |
| `app/services/webull_market_data.py`    | Webull API client                                                                       |
| `app/services/live_quotes.py`           | Batched, briefly cached live prices for the portal's holdings screen                    |
| `app/models/sleeve.py`                  | The account × strategy join that owns trades and positions                              |
| `app/models/sync_log.py`                | Standalone ingestion audit trail (no FK to the hierarchy); written, not read            |
| `app/models/user.py`                    | Logins, sessions, one-time links, shared-account grants                                 |
| `app/services/auth_service.py`          | Sign-in, password rules, sessions, invites/resets, who may read which account           |
| `app/api/deps.py`                       | `get_current_user`, `require_advisor`, `require_access` (the rule on every data router) |
| `app/cli.py`                            | `python -m app.cli create-admin` — the first admin login                            |
| `app/services/insights/`                | Next best action and Insights: one small `Rule` class each, `registry.RULES`, `InsightService`  |
| `app/services/market_pattern_copy.py`   | The daily copy of the S&P 500's record for this week and month, read by the market tile |
| `app/services/portal_service.py`        | The client portal's views over every account a client may see, row by sleeve            |
| `app/services/account_kind.py`          | An account's kind (taxable, retirement, kids, cash), read from the brokerage's account name |
| `app/services/account_tax.py`           | How an account is taxed (`taxable`, `deferred`, `tax_free`, none for a card or loan): Plaid's subtype, else the kind and name |
| `app/services/tax_return_service.py`    | Who files one tax return together (confirmed by each person), the taxable accounts on it, the loss carried in |
| `app/services/tax_year_service.py`      | The Tax page's "This year so far": the accounts on the return, sales and income as the custodians report them |
| `app/services/period_drivers.py`        | What drove one period's gain or loss, in a sentence: the Performance tab's Gain / loss figure |
| `app/services/tax_losses_service.py`    | The Tax page's "Losses you can use": holdings at a loss by term at today's prices, and the wash-sale watch |
| `app/services/account_group_service.py` | A client's own named groups of accounts ("My groups")                                    |
| `app/services/sharing_service.py`       | Owners, shares, hand-over to a minor, the Manage Access view                                   |
| `tests/conftest.py`                     | Shared fixtures (DB session, `TestClient`)                                              |

## Coding Conventions

- **Routes are thin** — delegate all logic to a service; no business logic in handlers.
- **One service per domain.** Reuse existing services rather than duplicating logic.
- **Sync everywhere.** Plain `def` handlers + `Session`. Never add `async def` handlers that do blocking DB calls, and never mix in `AsyncSession`.
- **Pydantic schemas** live in `api/schemas/`; ORM models stay in `models/`.
- **Config via `.env`** through `config.py` — no hardcoded secrets/connection strings/API keys.
- **Schema changes go through Alembic** (`alembic revision --autogenerate`) — never edit tables directly.
- **Update `../openapi.yaml`** whenever an endpoint is added or its contract changes. `tests/test_openapi_contract.py`
  fails when the routes and the spec list different operations, when a documented response differs
  from its response model (a field on one side only, or a field the model always sends that the
  spec does not list under `required`), or when the spec keeps a schema no route uses. The
  frontend's types are generated from the spec, so it must be exact. A route that returns a plain
  dictionary has no model to compare with: give a new route a `response_model`.

## Offline vs Live Tests

`pytest.ini` sets `addopts = -m "not live"`, so **the default run and CI never reach a
third-party API**. Tests that do are marked `@pytest.mark.live`, live in `tests/integration/`,
and additionally skip themselves unless real credentials are present — so they cannot run by
accident on a machine that lacks them.

- **Offline (default):** stub clients and recorded payloads. Deterministic, no network, no
  rate limit spent. Every mapping rule and dedup behavior is covered here.
- **Live (`-m live`):** answers only what offline tests cannot — what a real brokerage actually
  returns. Treated as exploratory, not regression cover: third-party payloads change outside
  our control, so asserting exact values there would make the suite flaky.

Live tests must stay **read-only** and never loop a third-party API.

## Dedup Rules (don't bypass)

- **Feeds and files** dedup in `IngestionService` on each row's `external_id` (and the file's
  economics, see "Feeds and files"), across the account's sleeves.
- **CSV rows** (`csv_connector`) get an `external_id` from `(date, symbol, qty, price)`.
- `trades.google_sheet_row_id` stays (unique) for trades that came from Google Sheets; Sheets are
  no longer a source (the Imports page and the sheet sync were retired).
- Re-running a refresh or an upload is safe — duplicates are skipped. The dedup in
  `trade_ingestion.py` and `ingestion_service.py` is intentional.

## Sign-in and Access Rules

- **Every data router is mounted with `dependencies=[Depends(require_access)]`** in `app/main.py`.
  A new router must be mounted the same way; only sign-in, the link routes and the
  invitation form are open. Do not add per-handler role checks for data
  routes — extend `require_access`, so the rule stays in one place.
- **Three roles** (`models/user.py`). An **admin** is the platform's super user and may call
  anything. An **advisor** manages the clients assigned to them (`clients.advisor_id`): anything
  under such a client, the client list and the list of logins (each answered with their own
  clients only), creating a client (it becomes theirs), adding or moving trades in their clients'
  sleeves (`/trades/*` checks the sleeve), the strategies' definitions and the shared reference
  data; never `/admin/*` or strategy performance. Only an admin creates an advisor
  (`POST /auth/advisors`) or assigns one to a client. A **client** may only `GET`, and only:
  `/clients/{their id}` roll-ups, an account the guardrails let them see and everything beneath
  it, and the shared reference data. The rule reads `client_id` / `account_id` from the path, so
  **a route that exposes client data must carry those path parameters** or it is staff-only.
  `AuthService.manages` is the one test of whether an admin or advisor may act for a client.
- **Who sees which accounts is decided by ownership and explicit shares only**, in one place
  (`AuthService.accounts_for_client`). Nobody sees an account until an owner shares it, person by
  person (`account_access`, view only: `level` is stored so "transact" can be added later, and
  shown nowhere yet). Being a spouse or a guardian changes nothing. An account has one or more
  owners (`account_owners`; `accounts.client_id` stays the first); any owner may share it or
  change its owners (`SharingService`), and a new owner needs no acceptance. The client who linked
  an account (`accounts.linked_by_id`) controls it until one of its owners has a sign-in
  (`AuthService.can_control`). **A minor does not own:** a custodial account is owned by its
  custodian and held for the minor (`accounts.beneficiary_id`); a minor with a login sees it
  read-only, and handing it over needs the minor to have a sign-in. `PersonLink` holds how a
  client describes each person added (spouse, minor, child_grown, parent, friend, other);
  `spouse_id` / `guardian_id` are relations only. **The admin sees everything; an advisor needs a
  share like anyone else** (`account_access.user_id`, "share with my advisor"): the advisor's
  preview, the staff accounts list, the client roll-ups (`staff_account_ids`) and `/trades/*`
  all stop at what is shared with them, and the preview says how many accounts are not
  (`viewer.not_shared_with_you`: a count, never names or figures). Every creator of an account
  gets an owner row from a flush hook in `models/account.py`. The migration `b7d2e9a4c1f3` turned
  the old spouse/guardian visibility and `is_private` into explicit shares and tells each owner
  once (`clients.sharing_notice`, `POST /portal/people/notice/dismiss`). Linking asks, per new
  account, whose it is, who else sees it (default nobody) and its cost basis
  (`PlaidLinkService._ownership`).
- **Private is the default, and the screen says so.** Manage Access lists each account the viewer controls
  with a switch per person (`/portal/people`'s `your_accounts` carries `owner_ids`, `seen_by_ids`,
  `advisor_sees`) and `POST /portal/people/make-private` removes every share on them
  (`SharingService.unshare_all`). Nothing may add a share on its own.
- Never return a full account number to a client user; use `auth_service.display_name` and
  `last_four`.
- **A link may be emailed** (`services/mailer.py`, Resend, when `RESEND_API_KEY` and `MAIL_FROM`
  are set): `AuthService.email_link` sends an unused link to the login's own sign-in email,
  never to an address in the request. The message carries the link and nothing about the
  client's accounts, and a failure is logged without the key, the address or the link. Tests
  cannot send mail: the autouse `no_real_mail` fixture leaves it unconfigured and fails any
  test that reaches `mailer._post`.
- **The invitation form is the one public write** (`invitations.public_router`,
  `services/invitation_service.py`): a visitor leaves name, email, phone and a note, all
  required, checked in `api/schemas/invitation.py` (a name of letters; an email whose domain
  receives mail, `services/email_domains.py`, which tests replace through the autouse `no_dns`
  fixture; 10 to 15 phone digits, not one digit repeated or a plain run; a note of at least 50
  characters in words). It guards itself: a per-sender and a per-day limit kept in memory, a
  hidden field (`website`) that marks a script, and no second row for an email still waiting.
  It always answers `202` the same way, so the reply says nothing about limits or what is on
  file. Where email is set up, a request counts only once the visitor confirms it through the
  one email sent to the address given (`POST /invitation-requests/confirm`, by a button press so
  a mail scanner cannot confirm it; 48 hours; only a digest of the token is kept). The adviser's list is under
  `/api/v1/admin/invitation-requests`. A waiting request is a "needs a look" line on System
  status, and so an alert, with no name in it.
- Passwords are scrypt hashes; session and link tokens are stored only as SHA-256 digests. Never
  log or return a stored hash.
- **The portal (`/api/v1/portal`) is the exception to the path rule.** Its routes carry no
  client id; `deps.portal_viewer` answers for the signed-in client, or for the client an admin
  (any client) or advisor (their own) names in `as_client` (ignored from a client user). `PortalService` starts from
  `AuthService.accounts_for_client`, so nothing outside the viewer's accounts can be reached, and
  an `account_id` that is not in view is a 404.
- **Any portal view can be narrowed to a set of accounts** (`account_ids`, repeated): the route
  calls `PortalService.narrow`, which keeps only those accounts in `visible` before anything is
  read, so every method answers for that set unchanged. An id out of view is a 404, as for
  `account_id`. The landing page uses this for a person, a kind or a group of accounts.
- `GET /portal/accounts` gives each account's owner's name, its **kind** (`account_kind.py`,
  from the brokerage's account name: taxable, retirement, kids, cash; a name that says nothing is
  taxable), its **value now** (`PortalService.live_values`, worked out exactly as the Holdings
  view's account tile: holdings at live prices, options and cash as the custodian last reported
  them, so the rail and the tile always agree; **a bank, card or loan account's is the balance
  the latest refresh read**, `brokerage_accounts.cash_balance`, with `balance_at` saying when
  (`PortalService._latest_balance`, Plaid types `depository`, `credit`, `loan`): its recorded days
  come only on market-day mornings and can be days behind, and its record is untouched), the custodian's last reported total
  (`recorded_value`) and cash with its day (`as_of`, the last *observed* row), and its source and
  last sync (`brokerage_accounts`). Bank, card, loan and property kinds come with Plaid.
  **How it is taxed is not its kind** (`tax_treatment`, `services/account_tax.py`): `taxable` (what it
  earns is taxed each year: an ordinary investment account, a custodial UTMA, a bank account's
  interest), `deferred` (taxed when money is taken out: a 401(k), a traditional IRA) or `tax_free`
  (a Roth, a 529, an HSA); none for a card or loan. Plaid's subtype decides where it names a rule
  (`_BY_SUBTYPE`; "brokerage" names none), else the kind and the account's name. A 529 and a UTMA are
  both "kids" and are taxed differently, so every tax figure reads this, never the kind.
- `GET /portal/connections` (`PortalService.connections`) is where the viewer's figures come
  from: the viewer's own Plaid logins (even one feeding nothing yet) and, read-only (`own`
  false), another's login (a spouse's, a minor's, a shared account's owner's) that feeds an
  account in view; each with a plain `state` (`sharing`, `needs_sign_in`, `consent_ending`
  within `CONSENT_WARNING_DAYS`, `stopped`), its last refresh and check, and only the accounts
  in view it feeds, as `/portal/accounts` gives them (health included). Never the access key.
- **Next best action and Insights (`GET /portal/insights`, `services/insights/`)** are worked out
  on each read from what the viewer may see (`PortalService.narrow` applies): nothing is stored, so
  a finding stops the moment an account is unshared. **Code rules decide and compute every figure;
  wording is the rule's own template; no model writes or reads anything.** A rule is one small class
  in `rules/` (`id`, `find(ctx) -> [Finding]`) listed in `registry.RULES`; add a rule there, never
  in a route or on a screen. `InsightService` applies the checks once, so no rule can skip them:
  a finding built on an account whose record is **incomplete** is dropped (only the rules about
  such a record or a stopped login set `allow_incomplete`), a rule that raises is logged and
  skipped, and findings are ordered must-do first, then by `rank`. A nudge (`tier` `nudge`) has
  at most one action and is for cash, cards and other debt, and connections; an insight is a fact
  about what is held with **no action and no advice wording**. `must` (a login or record only the
  viewer can fix) stays in place; for anyone else the same finding has no action and says whose it
  is. Visuals are a closed set (`meter`, `split`, `countdown`, `figure`): a rule picks one, so a
  new kind of account needs a rule file and no screen. Cash is worth a mention above 10% of what
  the accounts in view hold (`rules/cash.CASH_SHARE`). A card's figures older than three days are
  not acted on. **The cash nudge says where the cash is, how long, and what the market has done**
  (`rules/cash.IdleCash`): the account holding it (one invested account: its Holdings; several: the
  list, naming the biggest; a lone cash account: no button), how long cash has been over a tenth of
  what the accounts in view hold, read from `perf.daily_valuation` (`cash_over_since`, never
  guessed: "since 12 Aug", "for at least N weeks" when the record begins inside the run, "for more
  than a year", or nothing), and one sentence of the S&P 500's past record
  (`market_facts.rose_sentence`, the same words as the market tile) followed by "That is what
  happened, not what will." **It never says to invest**: seasonality is a weak signal and the
  rule above is no advice wording. `Context` reads holdings and tax facts only when a rule asks
  (`PortalService.tax_facts` is for investment accounts taxed each year, `Context.taxed`: a UTMA's
  included, a 529's and a retirement account's not). Nothing in `perf` or `md` reads it.
- **The market-pattern tile (`rules/markets.CashAndMarket`)** sets cash above a tenth of what is
  held beside the S&P 500's record for this week of the year and this month, a square per year
  (up to 20, at least 10 ended). It reads `market_pattern_copies`, the app's own copy, never market
  data: the daily job `market_pattern_copy` (6:25 AM Eastern, after the index levels) fills it through
  `md.read.market_pattern`, and a copy older than four days, or made for another week or month, is
  not used. It says what happened in both directions, "not what this year will do", index level,
  dividends left out; no quarter record, and no action. It is outside `insights.TOOLS`, so the chatbot
  cannot call it. The copy holds index history only, no client data.
- **Account groups are the one thing a client changes in the portal** (`/portal/groups`). The
  portal router is not behind `require_access`; its guard is `portal_viewer`, so the routes guard
  themselves: a group belongs to the viewer's client, members must be accounts in view, and an
  admin or advisor previewing (`as_client`) sees and may change them exactly as the client can: a
  preview is what the client sees.
- **Tax returns: who files together is confirmed by each person, never inferred**
  (`services/tax_return_service.py`, `/api/v1/portal/tax`, tables in `DATA_MODEL.md`). Sharing an
  account, `spouse_id` / `PersonLink` and joint ownership never combine anything for tax. A joint
  return for a year is proposed by one person and is in force only once **every member has
  confirmed it with their own sign-in**; either may withdraw it (proposed or in force; the row is
  kept), and with none in force each person files alone (no row). Only a spouse, as both record it
  (`spouse_id` in pairs), may be proposed (422 otherwise, the same answer for any other id), and
  only once they have a sign-in (409); a person is on at most one open return per year (409).
  **This is the one exception to "a preview is what the client does":** a staff preview
  (`as_client`) reads exactly what the client sees, but proposing, confirming, withdrawing and
  entering the carried loss need the client's own login (`TaxReturnService._own_sign_in`, 403:
  the request is understood and refused for who is asking, not a conflict of state), since this is
  consent and a joint return's figures reach the spouse. The accounts on a return
  (`accounts_on_return`) are those `account_tax.tax_treatment` calls `taxable`, owned by anyone on
  it (counted once), plus accounts held for a member as a minor; a custodial account is on the
  minor's own return, never the custodian's. Filing alone, it is the viewer's own accounts, never
  one merely shared with them. **On a joint return in force, every member reads every account on
  it for tax** (`TaxReturnService._on_return`, `readable`), shared with them or not: each confirmed
  it with their own sign-in and the form combines them. That consent reaches the Tax page's
  figures only (sales, dividends, interest, and the account's name and last four); every other
  screen still follows `accounts_for_client`, and stopping filing together ends it. Filing alone,
  or with a return only proposed, nothing of anyone else's is read. An advisor's preview stops at
  what is shared with the advisor, the rest only as a count (`hidden`), never a name, number or
  figure. The loss carried in (`tax_carryovers`, zero or less) is entered by hand
  from the prior return, for the joint return in force (any member) or the viewer's own;
  `carryover` null is "not entered", never zero and never worked out. The spouse learns of a
  proposal from the same answer (`waiting_for_you`); no email or nudge.
- **The year so far** (`GET /portal/tax/so-far?year=`, `services/tax_year_service.py`) reads
  exactly `TaxReturnService.readable`'s accounts, through a `PortalService` whose `visible` is set to
  them (so a spouse's own account is read here, and only here), each named in the answer
  (`account_name`, `last_four`, and `owner`'s first name when it is not the viewer's): sales closed
  in the year from `PortalService.realized` per account, the brokerage's reading (short and long
  term, disallowed wash-sale losses, proceeds and cost, index options with no year-end price
  counted as `unmarked`), and cash rows by `cash_activities.tax_kind` (qualified, ordinary and
  unsplit dividends, capital-gain distributions, interest, other income; return of capital kept
  apart as not income; tax withheld and margin interest paid). A row stored before its kind was
  kept is read by its type alone (a dividend as unsplit) and counted (`kind_not_recorded`). An
  account whose record is **incomplete is listed and left out of the totals** (`counted`, with
  `download_from`), since a missing transaction could be a sale or a dividend; a provisional one
  is counted and says so. Accounts on the return the viewer may not read (an advisor's preview) are
  `hidden`, a count only.
  **Facts only:** nothing works out tax, nets one account against another, applies the $3,000
  limit or uses the carried loss; the institution's 1099 is the final word.
- **Losses you can use** (`GET /portal/tax/losses`, `services/tax_losses_service.py`), for this
  year's return (`TaxReturnService.readable`): each holding of shares or a fund whose open lots
  (`PortalService._matched`, the brokerage's cost `tax_unit`, wash-sale adjustments included) are
  worth less today than they cost, at the Holdings view's price (live, else the custodian's), split
  short and long by `held_from`; where the custodian states a different cost for the same shares
  by more than a dollar, `custodian_cost` gives it and the page says both. Also the wash-sale
  losses still carried (`_carried_losses`), holdings turning long-term in the next 90 days, and
  **the watch**: sales the custodian still reports at a loss in the last 30 days, each with any
  purchase of the same ticker since (`bought_since`), and holdings at a loss bought in the last 30
  days (`bought_recently`, with the day a sale at a loss stops being read against it). Purchases
  are read in the return's accounts **and the viewer's own retirement accounts in view** (a
  purchase in an IRA washes a loss for good, and the sale's custodian never sees it); a spouse's
  retirement account is read only where shared, and `spouse_retirement_not_read` says when one is
  not. Same ticker only (funds following one index are not judged); options are counted, not
  priced; an incomplete record is named and left out. Facts and dates only, never "sell" or
  "buy".
- Portal rows are built **per sleeve**, so each can name its account and strategy. Positions
  come from the custodian's latest recorded holdings (`perf.daily_holding`) where they exist,
  cost included (`avg_cost`; the trade history's average is the fallback when the custodian
  gives none). **Option contracts are among the recorded holdings** (Plaid lists each one), at
  the custodian's own price and value, quantity in contracts (negative when written), price
  per contract (per share on screen), the premium as cost (paid, or received for one written),
  so each has its own value and unrealised gain. When those holdings add up to the day's
  securities (`PortalService._holdings_complete`), they are the whole account: a contract the
  trade history still shows open (its closing trade came with no contract named) is not held.
  A day recorded before contracts were listed left them in its total, unpriced: then options
  are added from trades, unpriced, and valued together at the custodian's figure, its
  securities total less the holdings it listed (all of it when it listed none and our records
  show no shares). A later observed day with no holdings listed (an account of options and
  cash) means it holds none (`PortalService._recorded`): never fall back to the list before it.
- **Home (`PortalService.home`) mixes two clocks on purpose.** Total value, the day's change,
  the allocation and the largest holdings are at live prices; this year's return, cash, income
  and deposits come from the daily record and run through `record_through`. `_matched` holds
  each sleeve's matched lots for the request, so positions, realised gains and Home's notes
  do the matching once between them.
- **An option past its expiry is not an open position** (`connectors.models.option_expiry`, read from the symbol): `positions` leaves it out whatever the trades on file say, since an expiry the feed never reported would otherwise leave it looking open, with its premium counted in the options' cost.
- **The positions and home screens, and the accounts list's `value`, show live prices; nothing else does.** `PortalService.positions(live=True)`
  reprices each holding from `services/live_quotes.py`: one batched Webull request for every
  symbol in view, kept for a minute. Only the price is live. Quantity and cost stay the
  custodian's, a holding with no quote keeps the custodian's price (`price_source` says which),
  and the request never fails or waits on the source. Do not fetch prices one symbol at a time,
  and do not feed live quotes into Home, Performance or the `perf` schema: returns stay tied
  to the custodian's daily record.
- **Positions say where each holding sits in the 11 sectors** (`sector_group`, `sector`,
  `sector_code`, and the security's `name`, set by `PortalService._place_in_sectors`) from `security_sectors`, the app's own
  copy of market data's classification, filled daily by `services/sector_copy.py` (job `sector_copy`,
  6:20 AM Eastern, through `md.read.sectors_for`). The portal never reads market data, and if market
  data cannot be read the copy is left as it was. `sector`: a stock with a sector; `fund`: an ETF or
  fund, which has none and is **not guessed at or looked through**; `unclassified`: a stock with no
  sector on file; options carry none. Nothing in `perf` reads it.
- **The portal's activity list (`PortalService.activity`) is trades and cash rows together**,
  with bank and card rows not posted yet apart (`pending`), listed only where money rows are
  shown and no trade filter or symbol narrows it, inside the dates asked for, and in no total.
  The custodian's moves between the cash and margin sides of one account (`_is_bookkeeping`)
  are left out, and a cash row's description goes through `_cash_detail`, which drops trace
  and account numbers. Do not return `cash_activities.notes` to a client as stored.
- Tests never reach Webull: the autouse `no_live_quotes` fixture replaces `live_quotes._fetch`,
  and a test that wants live prices hands them in there.
- Tests: the `client` fixture is signed in as an advisor by overriding `get_current_user`;
  `anon_client` goes through the real sign-in (see `tests/test_auth.py`).

## Performance: the `perf` schema

Performance over time lives in the Postgres schema `perf` (`app/models/perf.py`); new
performance tables go there, with `__table_args__ = (..., {"schema": "perf"})`. Read
`DATA_MODEL.md` § "The `perf` schema" before touching it. The rules that must hold:

- **The day is the only stored grain.** Do not add tables or columns for weeks, months,
  quarters, or client/strategy roll-ups. Derive them in `PerformanceStatsService` from
  `perf.daily_valuation`. Returns are chained through time and summed-then-computed across
  members, never averaged.
- **Observed days are fact.** `DailyCaptureService` records the brokerage's holdings, cash and
  total for the day (`basis = "observed"`). Nothing may overwrite an observed value; a rebuild
  refreshes only its flows, return and `is_provisional`.
- **Reconstructed days are disposable.** `PerformanceBuildService.rebuild_account` replaces
  them wholesale. After anything that changes trades, call
  `performance_build_service.rebuild_for_sleeves`. An account a feed reports on each day is
  rebuilt only up to its last observed day: the next morning's record says what the days after
  were, and a rebuilt day would value written options from their last trade, far from market.
  An account with no daily report is rebuilt to the last market day.
  **A market day is one SPY has a close for**; past its last close, a weekday that is not one of
  the exchange's holidays (`utils/market_calendar.py`, worked out by rule). A holiday is never
  rebuilt as a day: one between two observed days would be valued from trades and read as a
  false gain and loss. Its trades and cash count on the next market day, as a weekend's do.
  `last_market_day` makes the same test (weekends and holidays), so the day a rebuild works to, the
  day a refresh records and a bank balance's day are never a holiday.
- **An account opens at what it held before its history** (`services/opening_position.py`).
  A feed's history reaches back only so far (Plaid two years at most), so
  `rebuild_account` first calls `OpeningPositionService.refresh`: each security's shares before
  the first transaction are worked back from the institution's latest recorded holdings (a day
  the transactions are complete through, `transactions_synced_through`; tried with and without
  that day's own trades, as a day's holdings can be taken before its trades show; a recorded day
  that listed no holdings, such as an account of options and cash, says no shares were held), and the cash
  from the ledger. They are stored as **opening trades**, a buy per security on the market day
  before the first transaction, priced at the institution's cost where nothing since changed it,
  else that day's market price, with notes starting `OPENING_NOTE` and ids `OPENING_ID_PREFIX`.
  That day is the record's first, with nothing moved in and no return, so what was already
  there is the opening value, never a gain (`PerformanceStatsService._opening` reads a first
  day with no money moved as the opening). Opening trades are **derived, never fact**: refresh
  deletes and works them out again every time, so history added later (a sync, a file) moves or
  removes them, and it re-runs the reconciliation from the stored holdings when they change.
  Never create or edit one elsewhere. The activity lists, the import's matching and the sync's
  duplicate check leave them out (`NOT_OPENING`); positions, cost basis, the holdings check and
  the ledger count them. **Nothing is guessed:** a security working back below zero shares, or
  cash below zero in an account not owed money, means a transaction is missing; the account
  opens empty, as before, and the reason is logged once, when it changes. Cash out by less than
  `opening_position.ROUNDING` ($1.00) is rounding in the institution's figures: it opens at
  nothing and is noted (`reconciliation["opening_notes"]`), which the account's health shows as
  provisional.
- **Read trades through `corporate_actions.adjusted_trades`** in any calculation of positions,
  value or returns. It applies three things on reading and never changes a stored trade: splits,
  ticker changes, and the assignment rule below.
- **A ticker change is a corporate action** (`RENAME` in `perf.corporate_action`, with
  `new_symbol`), never a rename of stored rows. It reaches the table three ways
  (`services/ticker_changes.py`), and recording one rebuilds every account that traded or held
  either ticker: **copied from market data** each morning (job `ticker_changes`, 6:15 AM ET, from
  `md.security_symbol_hist` through `md.read.ticker_changes`; only changes market data saw happen
  while it followed the security); **proposed from an account's own record** and confirmed by an
  admin on System status (`GET`/`POST /admin/ticker-changes`): a symbol the opening cannot work
  back, no longer held, whose last trade comes before the first appearance of exactly one held
  symbol with the same company name in the custodian's rows; none is guessed; or **by hand**
  (`add-ticker-change`). A trade under the old symbol before the
  change is read under the new one (`corporate_actions.current_symbol`, followed in date order, so
  a company that changed back never loops), and so are recorded holdings in the opening and the
  holdings check. Option contracts keep their own names. Without it an account's shares bought as
  one ticker and held as the other cannot be worked back, and the account opens empty.
- **An assigned option's premium belongs to the shares** (`corporate_actions.assignment_adjustments`).
  The brokerage reports the option leaving at no price and the shares changing hands at the
  strike. Read that way: an assigned written put lowers the shares' cost by the premium, an
  assigned written call raises the sale proceeds, and the option itself closes with no gain or
  loss. This is how it is taxed and how the brokerage states cost. An **expired** option keeps
  its premium as its own gain. The rule is worked out across all sleeves of the account (option
  and shares usually sit in different ones), only when the delivery is on file in full, so the
  cash of the two legs together never changes. Trades made by the connector carry
  `Assignment:` / `Expired:` at the start of their notes (`option_event`).
- **A closed lot has two readings, and they must not be mixed** (`services/tax_lots.py`).
  `realized_gain` is what happened and is what performance, returns and totals read.
  `cost` / `proceeds` / `disallowed_loss` / `reported_gain` / `short_term_gain` /
  `long_term_gain` are what the brokerage reports: wash sales, the 60/40 split and year-end
  mark of index options, written options as short-term, returns of capital. These move gain
  between lots and years and never change cash, so nothing in the `perf` schema may read them;
  only the realised-gains screens do. Add a tax rule in `tax_lots.py`, never in a route or the portal.
  **Each wash sale says whose reading it is** (`wash_rule` on the lot and in both closed-lot
  responses): `law` for shares (or an option) bought back within 30 days either side of a loss,
  and for a short sale of stock closed at a loss with another short of it opened within 30 days
  either side (IRC 1091(e); the loss comes off the new short's proceeds); `custodian` where the
  law is less settled and the custodian applies it anyway: a written option bought back at a loss
  with the **same contract** (the same option symbol, the test every wash rule here uses) written
  again within 30 days either side, and a written put bought back at a loss with shares of its
  underlying **received by another put's assignment** within 30 days either side (each contract's
  loss into the cost of 100 of those shares). The Cost basis page says "as the custodian reports
  it" for the second. Day 30 counts, day 31 does not. Index options (60/40) are never washed. An
  assigned or exercised option's lots (`TradeView.option_assigned`) report no gain of their own
  and are never a wash-sale loss: their premium is in the shares, spread evenly over every share
  the assignment delivered (`assignment_adjustments`), and a wash-sale loss is a second amount in
  the same shares' cost. The put and its shares usually sit in different sleeves, so a sleeve's
  match reads the account's other sleeves' puts on its shares, or shares of its puts'
  underlying, when a put's assignment delivered some (`PortfolioCalculationService._put_companions`),
  and lists only its own symbols. **A return of capital** (`basis_adjustments`, entered from a
  1099) lowers the brokerage's cost of the shares held at the end of its day; past nothing, the
  rest is a gain that day (a `return_of_capital` entry with the year-end marks). Nothing enters
  them yet.
- **Which lots a sale closes is the sale's own method** (`trades.lot_method`, `FIFO` or `MIN_TAX`),
  as the brokerage ran it: a brokerage fixes it when the sale is made and never changes it after
  settlement. A sale stored without one takes its account's `cost_basis_method` at that moment
  (`models/trade.stamp_lot_methods`, a flush hook, so every path does it), and changing the
  account's method moves only sales made after. A sale the brokerage ran another way (a default
  changed on a day, a security set apart) is corrected from its realised lot details, sale by
  sale on the Cost basis tab by the account's owner or a staff preview
  (`PUT /portal/accounts/{id}/sales/{sale_id}/lot-method`, `lot_methods.set_for_sale`; a shared
  account is read-only, 404), or several at once with `set-lot-method`
  (`services/lot_methods.py`; shows, `--apply` writes and rebuilds). Either records when, and the
  route who (`lot_method_set_at`, `lot_method_set_by_id`), and each closed lot says its sale and
  method (`sale_id`, `lot_method`, `lot_method_set_by`, `lot_method_set_at`). Neither Plaid
  nor the custodian's activity file says which method a sale used. A sale with none reads as the
  account's. **The order of two trades on one day is not known** from any source (the file lists
  them in no fixed order, Plaid stamps every trade midnight), so same-day trades are read in the
  order they were stored, and a sale can close, or a wash sale's loss go into, a different one of
  two same-day purchases than the custodian's. **The custodian's order is set by hand** from its
  lot details (`set-day-order`, `services/same_day_order.py`: lists the day's trades of one symbol
  and side, `--order 2,1` gives them first to last, `--apply` stores it and rebuilds, `--clear`
  forgets it), kept on the trades (`trades.day_position`, with `day_position_set_at`) and read by
  `day_order`; it is never worked out, since no rule (the file's order, the cheaper first) has held
  for every case. The source gives days, not times: a same-day purchase is read as
  bought after the sale. Positions and the assignment rule read a day's trades in one order
  (`corporate_actions.day_order`): buys before sells, and an option leaving at no price
  (assigned, exercised, expired) after everything else that day, so it closes the contracts
  the day opened.
- **A rebuilt day's price is tied to the trades, but never to one far from the market:** a
  trade more than 25% from that day's close does not reset a holding's price scale (a delivery
  the source did not mark as one would revalue every share). When the price history stops short,
  the last close is carried, not the last trade's price, and the day counts as unpriced. A
  record's first written day never carries a return. An account's first day starts at what was
  there before that day's money moved (its close less what came in, plus what went out), so an
  account opened by a deposit opens at nothing and one already holding something opens at
  that, and its summary opens there too (`Day.opens_at`). A strategy's first trading day
  starts at nothing, as before.
- **A year-end price for an index option is entered by hand** (`set-price`, stored as a
  `manual` row in `perf.daily_price`); no feed prices options. Without one the lot is left
  unmarked and says so. Never estimate it.
- **Webull closes are adjusted** (splits and dividends). Never multiply a past adjusted close by
  a share count directly; value through the build service's trade-price anchoring. The anchor
  belongs to one run of a holding: it is dropped when the quantity returns to zero, and a trade
  that was not at the market (an assignment delivery, a merger leg) never sets it.
- **Price history must cover the whole time a security was held, by any account.**
  `PriceHistoryService._covered` checks both ends of the span; a recent fetch alone does not
  make a series complete. The source serves about 1,200 daily bars, so nothing before roughly
  five years ago can be priced and is carried at its last trade.
- **`index_bars` (public schema) holds the market indices' own daily bars.** The `perf` schema
  is for client data, so market reference tables like this one go in `public`. Never read it
  in a valuation or a portfolio's own return. It may be chosen as a benchmark: an index level
  leaves dividends out, and every screen that offers one says so.
- **One list of benchmarks: `services/benchmarks.py`.** Funds (closes in `perf.daily_price`,
  dividends included) and indices (`index_bars`). Add a benchmark there, not on a screen; the
  portal's performance response carries the list (`benchmarks`) and takes the choice
  (`?benchmark=`), and `PerformanceStatsService` reads closes through `benchmarks.closes`.
- **One daily-return formula per basis:** `dietz_factor` at market, `realized_factor` at cost
  (both in `performance_build_service.py`). The realised basis is a way of *reading* the same
  rows (`daily_valuation.cost_value` in place of `securities_value`), never a second table.
- Existing performance endpoints read from the daily record when it exists and fall back to
  `TWRCalculationService.growth_at` / `MWRCalculationService.calculate_mwr` (from trades) when it
  does not. Keep both paths returning the same response shape.
- Account and client views include cash where a `CashLedger` exists; sleeve and strategy views
  are securities-only.
- **What drove a period** (`GET /portal/performance/drivers?start_date=&end_date=`, the same
  account, accounts and strategy filters as `/portal/performance`; `services/period_drivers.py`):
  the row's own gain (closing less opening less money moved, from the same series) split into each
  holding's part (shares at the close × its price less shares at the opening × its price, less what
  was paid for it, plus what its sales brought in), options together, dividends and interest,
  margin interest and fees, and what the holdings cannot account for, so the parts always add up
  to the gain. **Shares come from the trades, prices from the custodian:** the shares are the
  rebuild's daily reading (`perf.daily_position`, which `rebuild_account` writes for every day of
  the record), so a delivery the custodian's snapshot shows a day late neither makes nor loses
  money, and periods before an account was linked are explained too; the price is the custodian's
  own on a day it recorded the holding (`perf.daily_holding`), else the rebuild's. An account whose
  record is its holdings (no trades on file, such as a 401(k)) uses the custodian's shares. Only
  accounts whose record covers both ends of the period are read (one joining mid-period brought
  what it held, never a gain). Trades are read through `adjusted_trades` (today's tickers and
  shares), and an assigned contract's part goes into the shares it delivered, so the line says what
  the assignment came to. The answer is a lead ("Mostly XYZ.") and the parts of at least
  `NAMED_SHARE` (a fifth) of the gain as `lines`, what pushed the same way first, each with its
  amount and `why` ("fell 12%; 1,000 delivered by assignment at $5.00", "3 contracts expired").
  **A flat period is not explained** (`worth_explaining`: under `FLAT_SHARE`, 0.25%, of its
  opening value), and each period row says so (`PortalPeriod.explain`). Worked out on each
  request, never stored: the day is the only stored grain, and a period's figures depend on the
  accounts chosen. Code rules write the words; no model, no advice.
- **A cash account earns only its income.** For an account whose kind is cash-like
  (`account_kind.CASH_LIKE`: cash, checking, savings and the owed kinds), `rebuild_account` counts every change in the day's balance, less its
  interest, dividends, fees and tax withheld (`_cash_account_income`), as money in or out. The
  transfers on file are not used for it: for a bank-style account they can be missing or dated a
  day or two from the balance they moved, and the gap would read as a gain or a loss.
- No return is quoted when no money was ever invested (written options, shorts): `None`, not 0.

## Feeds and files

**A fresh start (2026-11-14).** SnapTrade is retired and nothing it brought in is kept: the
migration `d1e5c3a8b2f6` removes every client, client login, account and everything recorded for
them when the deploy starts the backend (advisor logins, strategies, prices, recorded splits,
market data and invitation requests stay). Clients and accounts are then added afresh: accounts
through Plaid (below), their earlier history from the custodian's own files.

- `ConnectionService.ingest_batch` is the one way rows reach an account, from a feed or a file:
  kept verbatim in `brokerage_activities`, routed to the account's sleeves, deduplicated across
  them (`dedup_sleeve_ids`, since symbols can be moved between sleeves), then splits, positions
  and the daily record brought up to date.
- **One sleeve per strategy (`services/sleeve_routing.py`).** A linked investment account has a
  sleeve for each of Stocks, ETFs, Mutual funds, Options and Cash, and `brokerage_accounts.sleeve_routes`
  maps each security type to one: `STOCK`, `ADR` and `OTHER` to Stocks, `ETF` to ETFs, `MUTUAL_FUND` to
  Mutual funds (what 401(k) and 529 plans hold), `OPTION` to Options, and `CASH` (a cash row with no
  security: deposit, interest, fee) to Cash. `default_sleeve_id` is Stocks, which takes a type no
  route names. A bank, card or loan has only a Cash sleeve. The strategy names are constants in
  `sleeve_routing`; change a route there, never in a reader. A trade goes to the sleeve already
  holding its symbol, else the sleeve routed for its `security_type`, else `default_sleeve_id`; a
  dividend follows its security (the readers set `security_type` on a cash row that has a symbol).
  Do not place one symbol in two sleeves of an account. Feed sleeves use `accounting_method = "FIFO"`
  (`sleeve_routing.sleeve_in` sets it; round-trip pairing, meant for strategy sheets, drops a
  sale of shares bought before the history and keeps later buys open). An account with no
  `sleeve_routes` (set up by hand) keeps everything in its default sleeve.
- **Accounts linked before this were one "Unallocated" sleeve.** `python -m app.cli
  split-into-strategies` (shows the plan; `--apply` writes; safe to repeat) makes that sleeve the
  Stocks sleeve (Cash for a bank), sets the routes, moves ETFs, funds and options out by symbol
  with their recorded holdings, and moves cash with no security to Cash. The account's own daily
  record does not change. Sleeve-level values the custodian's earlier days recorded stay as
  recorded (observed days are never rewritten), so a sleeve's own history before the split still
  shows the old grouping. Moving a symbol by hand (`trade_reassignment.reassign_symbols`) carries
  its recorded holdings too: the portal lists holdings by the sleeve they were recorded under.
- **A feed's trade it cannot name keeps its cash.** Plaid sends many of Vanguard's option
  trades with no symbol: the trade is set aside (`skipped:unreadable`, counted) but its source
  row keeps the cash it moved, so the ledger is right. When a custodian's file names the same
  trade (same cash to the cent, within three days), the file's row counts that cash and the
  feed's row is marked `connection_service.ON_FILE` with none; a later refresh leaves it so.
  **Whichever arrives first** (`connection_service.pair_unnamed`, run by `ingest_batch` on every
  feed and file): each file row names one feed row at most, the nearest by date, and those
  already taken back keep theirs. `python -m app.cli repair-unnamed-on-file [--apply]`
  (`services/unnamed_trades.py`) takes back feed rows stored with their cash beside the file's
  row before this held, and rebuilds.
- Rows a reader cannot represent are skipped **and counted**, never dropped silently, and every
  row is stored verbatim.
- **A custodian's file never drops a row** (`vanguard_report.read_rows`). Row types are compared
  without case or extra spaces (`kind_key`: Vanguard writes "Transfer (Outgoing)" and "Transfer
  (outgoing)"). A row it cannot read (a type it does not know, or one missing its symbol, quantity
  or amount) is listed (`Plan.needs_a_look`, the preview's `not_read`), counted (`set_aside`
  "needs a look") and, when the file is applied, stored in `brokerage_activities` as it came with
  outcome `vanguard_report.NEEDS_A_LOOK`, **keeping the cash it moved as money in or out**
  (`is_external_flow`): what it is is not known, so it is never read as a gain, a loss or a trade,
  and the ledger's balance stays right. No `cash_activities` row is made for it. Where a feed's
  row on file already moved the same cash (to the cent, within three days) it is kept with none
  (`NEEDS_A_LOOK_ON_FILE`). Uploading the file again keeps it once (its id is its content). Each
  account with such rows is a "needs a look" line on System status (its alert names no
  account). "Capital gain (LT)" / "(ST)" and "Return of capital" are read as `DIVIDEND` (income in
  returns, never a deposit), kept apart by `cash_activities.tax_kind`, which every reader sets
  from the row as received (`vanguard_report.tax_kind_of`, `plaid_reader.tax_kind_of`;
  `DATA_MODEL.md`). A cash row on file read again under its own id takes the new type and tax
  kind, never a new amount or day (`CashActivityService.ingest`); a file's row on file from the
  same file gets its tax kind when the file is uploaded again (`Plan.retaxed`).
- **A custodian's own file brings the history** (`services/vanguard_report.py`, through
  `services/account_import_service.py`). The account's owner (`POST /portal/accounts/{id}/imports`)
  or the advisor (`POST /clients/{client_id}/accounts/{id}/imports`) uploads Vanguard's activity
  report (Excel or CSV) or Achalara's template (`frontend/public/achalara-activity-template.csv`).
  A `…/imports/preview` call shows what would change and writes nothing. **From the feed's first
  day the feed is the record** (`VanguardReportImport.feed_from`: the earliest `plaid:` source row
  of the account): of the file's rows dated then or after, only what the feed cannot name is
  added (`vanguard_report.feed_cannot_say`: option trades, expiries and assignments, which
  `pair_unnamed` pairs with the feed's unnamed rows; mergers; and splits, by their own path).
  Its stock, fund and cash rows for those days, and rows it cannot read, are left out, counted
  (`Plan.left_to_feed`) and said in the preview (`feed_from`, `left_to_feed`), after matching,
  so rows on file still count as held. Before that day the file brings the history as below.
  A workplace or college plan (`plaid_reader.is_plan`) is the exception: its feed sends a
  contribution as one row rounded to three places for the file's several, so its file stays
  the record. Rows already stored are not changed by this. The yearly file (after the 1099s)
  then only names the option trades the feed sent with no contract. A row counts as on file
  on its economics, never on ids: side, quantity, price within a cent a share, on the same day
  and symbol; else within two weekdays; else under another spelling of the symbol; an expiry or
  assignment matches its own contract only; cash matches on amount within 3 days. Sweeps and
  same-day transfer pairs between the account's cash and margin sides are not activity (money,
  or shares moved with no money: the same symbol and number of shares out of one side and in to the other). Added
  rows are stored under ids starting `vanguard:` (`REPORT_ID_PREFIX`), and ingestion recognises a
  Plaid trade or cash row that matches one, so a day is never counted twice: a trade on side,
  symbol and quantity with the price within a cent a share and the day within two weekdays (a
  feed's day is worked back from settlement, which a bank holiday moves), cash on amount within
  three days. The feed's row is then marked `connection_service.REPORT_TWIN` and keeps no cash,
  so the report's row alone counts it. **A feed row may be several of the file's rows**
  (`services/twin_match.py`): a plan's pre-tax and employer-match money is one row per source in
  its file and one row in the feed, rounded to three places. The feed row is the file rows that
  add up to it (two to six, within 0.0015 of a unit, at its price within a cent, on its day or
  within two weekdays), recognised in both orders (the feed's row arriving after the file:
  `IngestionService`; the file arriving after the feed's row: `VanguardReportImport.plan`).
  Symbols are compared as they are read today (`twin_match.read_as`), so a file's rows under an old ticker are the feed's under the new one. `python -m app.cli repair-feed-twins [--apply]` removes a feed trade stored before this could be
  recognised (marking its source row, with no cash) and rebuilds. **One holdings
  check** (`AccountImportService.holdings_check`) compares every day the custodian recorded
  holdings with what the trades add up to and says which differ, when they last agreed and first
  differed, and where a report should start (`download_from`). Options and "~" names are not
  compared. It is asked before an upload (`GET …/imports/check`), shown after one, and read by
  System status and the account's health. **A file says how far it is complete**
  (`account_import_service.read_upload`): a Vanguard report's own "settled from … to <date>" line, or a
  `Through` row (a date, no amount) in the template. Applying it raises the link's
  `transactions_synced_through` to that day (never lowers it, never past today), which is what lets
  `OpeningPositionService` work the opening back from the holdings recorded on or before it: an
  account whose institution gives holdings and no transactions (a 401k) gets no opening otherwise.
  An account with **holdings and no trades on file at all** (cash rows and a feed watermark do not
  count: a 529's contributions are on file and its funds never traded here, and a feed that gave no
  trades in its window holds what was bought before it) has nothing to
  check them against: `holdings_check` returns None (the holdings are the record). The file itself is never kept. A shared account takes
  no uploads. An admin or advisor previewing a client (`as_client`) sees and may use exactly what the
  client does.
- **Splits and mergers are read from the custodian's file** (`vanguard_report.read_rows`). A
  "Stock split" row (the shares it added) is kept as a `SPLIT` source row whose `payload.units`
  `corporate_actions.record_splits` turns into a ratio, worked out in the shares held just before
  on its own day; a split already recorded for that symbol and day is on file. A "Corp Action
  (Merger)" row is a trade noted `MERGER_NOTE`: shares taken for cash are a sale at the cash per
  share; a leg of an exchange for other shares is recorded at no price and
  `corporate_actions.carry_exchange_costs` carries the cost across (lot moves in
  `PortfolioCalculationService._share_exchanges`). A split Vanguard entered and then took back a day
  or so later (the position was sold before it took effect) keeps both rows: the split is dated by
  the taking back, so a sale on the entry's day is read in the old shares
  (`vanguard_report._undoes_a_split`, `record_splits`). A split of the same symbol within three days
  of one on file is that split (`corporate_actions.split_on_file`), never a second one; a negative
  split row with nothing to undo is set aside for a look. A merger row with no symbol takes the symbol
  another row of the report gives the same company. A merger leg on file matches its row whatever
  its price, since carrying the cost changed it. **Plaid's splits and mergers are not read yet**:
  none has been seen in real data; the account's health flags the difference until one is.

## Linking with Plaid

A client adds their own accounts through Plaid (`connectors/plaid_connector.py`,
`connectors/plaid_reader.py`, `services/plaid_link_service.py`, routes under
`/portal/links/plaid`). One developer account (`PLAID_CLIENT_ID`, `PLAID_SECRET`) serves every
client; each login a client links is a `brokerage_connections` row with `source = "plaid"` and
its accounts are `brokerage_accounts` rows. Rules:

- **The access key is stored only encrypted** (`access_token_enc`, `utils/secret_box.py`, key
  `PLAID_TOKEN_KEY`). Never log it, return it, or keep it anywhere else.
- **An account's identity is its own id; a link is Plaid's ids.** Institution and last four
  (Plaid's `mask`, the real last four) are clues, never unique. `account_fingerprint` is not set
  for Plaid: it needs the full number, which Plaid does not give for investments.
- **Matching needs evidence and a person.** Candidates are only the client's own and shared
  accounts. "same" needs exactly one candidate agreeing on institution and last four *and* on
  holdings (symbol by symbol) or the observed balance to the cent; agreeing on less is "choose";
  nothing is "new". Nothing is linked until `confirm`.
- **Two feeds never write to one account.** Linking an account another link already feeds is
  refused (409): a second Plaid login gives the same transactions ids of its own, so it would
  count them twice.
  **The proposals say so** (`fed_by` on a found account and on each candidate: the institution, whose
  login, and whether it is the viewer's own): an account another login already feeds, such as a
  spouse's login that pulls in an account the viewer owns, is shown as already updated there and
  needs nothing, so a client links their own login and adds **only what is new**. The 409 names the
  account. A 529 and a 401(k) are read from Plaid's subtype as Kids and Retirement
  (`account_kind.kind_from_plaid`). Moving such an account's feed to the new login is not built: it
  would risk counting trades twice. `python -m app.cli compare-feeds --client <id or name> [--days 90]`
  is read only and says how many of the new login's trades match what the other feed stored, by id
  and by what they were (`services/feed_compare.py`), to decide whether it can be.
  System status lists each account entry with whose login brought it in (`login`) and, for one not
  added yet, a `note`: "Same account as one <Name>'s login updates" (the same institution and last
  four as a mapped entry of another login) or "New: waiting for <Name> to add it". Nothing is
  merged or hidden by it; only mapped entries feed an account. Repairing a login that needs signing in again is to come (update mode).
- **A holding Plaid names but gives no ticker is kept under its name** (`plaid_reader.security_symbol`,
  `utils/symbols.named_symbol`): `#TARGET RETIRE 2050 TRUST`, capitals, letters, digits and single
  spaces, at most 50 characters. Plaid gives such a fund (a 401k's target-date trust, a 529
  portfolio) a name and no ticker, CUSIP or ISIN, and it was skipped, so its value showed up as
  "options". It is now a holding like any other, counted in the opening, the holdings check and
  the record, but never asked of a price source or market data: `live_quotes.quotable` and
  `held_symbols` leave a name out, and `PortalService._place_in_sectors` puts it with the funds
  (no sector, not looked through). **It is a fund** (`plaid_reader.security_type_of`: no ticker,
  not an option, gives `MUTUAL_FUND` whatever Plaid types it; Plaid types a target-date trust
  `equity`), so it is routed to Mutual funds, and the portal calls it one (`type_group` gives
  `fund` for `MUTUAL_FUND` and for any name-kept symbol, whatever its rows were typed; the API's
  `type` filter takes `fund`). `python -m app.cli move-named-funds [--apply]`
  (`services/fund_placement.py`) moves such a holding routed to Stocks before this, with the names
  a file gave it (its ticker changes), into the account's Mutual funds sleeve through
  `trade_reassignment.reassign_symbols`. Not for an option, cash (`is_cash_equivalent`) or a settlement
  fund, which is the account's cash (`plaid_reader.is_cash_holding`: Plaid types most settlement funds
  `cash`, but Vanguard's "CASH DEPOSIT (Settlement Fund)" is a ticker-less mutual fund, so it is read
  as cash by that name only, never a money-market fund held as an investment; left out, its balance
  sits in the total with nothing listed and shows as "options"). A file names it the same way: use the symbol Plaid reports
  (`python -m app.cli plaid-securities` shows the name), or one other name and a ticker change
  (`add-ticker-change --from OLD --to "#NAME" --date …`) to read earlier rows under it. `~` is a
  different mark (a security that no longer trades, which is not compared).
- **What Plaid sends is read by `plaid_reader`**: buys and sales moved from settlement back to
  the trade day; holdings valued at each security's `close_price` (Plaid's holding price is a
  day late) with the total moved to match, except **option contracts, listed at the
  institution's own price and value** (Plaid's `close_price` for a contract can be days old or
  missing; the institution's is what its statement shows); **an account's cash is its total
  less every holding**: the settlement fund and what is kept beside it (a margin account's
  credits and debits, which its transactions move too; negative when borrowed), and that is
  the balance the cash ledger works back from (`cash_balance`). **A workplace or college plan is
  read as one day's holdings** (`plaid_reader.is_plan`, Plaid subtypes `401k` and `529`, the
  kinds seen): each holding at the institution's own price, the day those prices are dated
  (`institution_price_as_of`), and a total of the holdings and any cash holding; its balance is
  not used for the day. Plaid can send a plan's balance a day newer than its holdings, and read the brokerage
  way the new day's contribution and price move became cash the plan never held, and the cash
  check found it missing. `python -m app.cli repair-plan-cash [--apply]` sets that cash to nothing
  on a plan's days recorded before (total = the day's securities, holdings as recorded).
  **The newer balance is kept beside the day, never in it** (`brokerage_accounts.latest_balance`,
  set at each refresh and first pull, None when it agrees with the holdings): the portal adds
  the difference from the last recorded day's total, less what live prices already moved the
  holdings shown (`PortalService.positions`' live move, so no price move counts twice), to the
  account's value now, which is then the newer balance itself, so the rail,
  the headline and net worth match the institution, and says it on its own
  (`PortalAccount.not_in_holdings`, `AccountBalance.not_in_holdings`). The record, returns,
  the ledger and the health checks stay on the holdings' day; same-day internal transfer pairs and sweeps are not
  activity. **A sweep is a buy or sale of the account's own cash fund only** (`is_cash_holding`,
  the test the holdings reader makes): a money-market fund held as an investment (a 401(k)'s,
  which Plaid types a mutual fund and marks `is_cash_equivalent`) is a holding, and its buys,
  sales and reinvested dividends are trades. **A plan's contribution or reinvested dividend
  is the money and the purchase** (`read_investment_transactions(plan=True)`, callers pass
  `is_plan`): Plaid sends each as one purchase row, where a brokerage account gets a separate
  dividend row and the custodian's file a "Funds received" or "Dividend" row. Each such row is
  stored with a companion money row under the purchase's id plus `plaid_reader.MONEY_IN`
  (`:in`, a contribution, money from outside) or `INCOME` (`:income`, a dividend or interest,
  named for its fund), so its cash nets to nothing and a contribution counts as money added,
  never as a gain. A purchase the custodian's file already holds keeps no money row either
  (`ConnectionService._ingest` marks both as the file's). Read alone, the purchase looked like
  cash spent that never came in, and a plan's cash check failed on the first one after its
  recorded days began. `reread-plaid-history` reports a purchase on file that gains its money
  row, a row whose cash reading changed, and a cash row whose type reads differently (a fee that is
  margin interest), as a change. **Vanguard's own name for a cash or fee row says what it is**
  (`plaid_reader._CASH_NAMES`, the names its activity report uses): it sends margin interest and
  tax withheld as "miscellaneous fee" ("Interest charge", "Withholding") and a fee credited back as
  "interest" ("Fee"), so these are read as margin interest, tax withheld and a fee, as the file
  reads them; money moved in or out is never retyped by its name. A cash row already on file read
  again under its own id takes the new type (`CashActivityService.ingest`); its amount and day stay
  as stored. Read as sweeps, its "Fund to Fund Out" sales were
  lost while the purchases they paid for counted, so its shares never went down and the account
  seemed to spend cash it never had. `python -m app.cli reread-plaid-history [--account 5678]
  [--apply]` (`services/plaid_reread.py`) asks Plaid for an investment account's whole history
  (`HISTORY_DAYS`), shows the stored rows that read differently now and the rows not on file,
  and with `--apply` passes **the rows already on file** through `ingest_batch` as a refresh
  does, so a reader's correction reaches rows older than `REFRESH_DAYS`. A row not on file is
  listed and left alone unless `--add-new`: Plaid can send rows for weeks a custodian's file
  already holds in another shape (a plan's contribution as one row per fund, at one amount for
  every fund a few cents from the file's), which matching does not recognise, so they would be
  counted twice; bank and card rows are money in or out, with interest and bank fees their own
  types, **except a cash management account's sweeps**. An account Plaid types depository with
  subtype "cash management" (`plaid_reader.is_cash_management`, a brokerage's cash account) comes
  through the bank reader, not the investment reader whose sweep rule covers brokerage accounts,
  and sends each movement twice: the money ("Funds Received", "Withdrawal") and its sweep to or
  from the partner bank behind it, and interest followed by its reinvestment. In such an account
  only, a row named "Sweep", "Sweep in", "Sweep out" or "Reinvestment" (whole words,
  `plaid_reader.is_bank_sweep`) moves money within it and is set aside (`skipped:sweep`, no cash,
  counted), pending or posted. Checking, savings and cards keep every row: no such row has been
  seen there. Counted, each movement cancelled itself and the account looked as if a transaction
  were missing. `python -m app.cli repair-bank-sweeps [--apply]` reads rows stored before this by
  the same rule, in cash management accounts only. A card's or loan's balance is stored negative (`account_kind.OWED`), so totals are net
  worth.
- **Pending bank and card transactions are kept beside the record, never in it**
  (`services/pending_activity.py`, table `pending_activities`). The balance stored is Plaid's
  `current` (posted items only) and only posted rows become cash rows, so the ledger, the record
  and its checks agree. A pending row (`plaid_reader.read_pending`) is stored as
  `/transactions/sync` gives it, at a first pull and at every refresh, morning or evening:
  added or modified while pending, it is kept with its latest amount; removed, or named by a
  posted row's `pending_transaction_id`, it is deleted (it posts under a new id). A bank
  account's `available` (what can be spent now) is kept in `brokerage_accounts.available_balance`
  (`plaid_reader.read_available`); a card's available credit stays in `card_details`. The portal
  lists pending rows first in an account's activity (`PortalActivityResponse.pending`, each
  account's `pending` count) and gives each account's `available` and `pending` totals on
  `/portal/accounts`; **no figure counts them** (activity totals, `value`, `cash`, performance,
  insights, the CSV export).
- **Every link asks for two years of transactions** (`TRANSACTION_DAYS`, Plaid's most). Plaid
  gives 90 days otherwise, and it can only be asked for when a login is linked.
- **The plan's limit:** every Plaid login ever linked counts (`PLAID_MAX_LOGINS`, the trial's
  10); `start` refuses at the limit and the dialog warns when two or fewer are left.
- A feed records an account's day through `DailyCaptureService.record` (holdings with their
  prices, cash, total), which reconciles and rebuilds.
- **A bank, card or loan balance is recorded only on the calendar day it belongs to, and only
  when that is a market day** (`plaid_link_service.balance_day`). Such an account moves on any
  day: a balance read on a weekend already holds the weekend's charges, so filed under Friday
  the charges dated after it would look missing (the record incomplete for nothing). A first
  pull records today's balance on a weekday and nothing on a weekend; a refresh records the day
  before only when that was a weekday (the command-line refresh can run on a Sunday or Monday).
  Investment accounts are dated by their holdings' prices as before. System status does not
  call such an account, linked after the day it checks, missing a record of that day.
- **The daily refresh** (`services/plaid_refresh_service.py`, job `plaid_refresh`, 6:30 AM US
  Eastern Tuesday to Saturday) records the **day before** for every mapped account: an
  early-morning balance is where the previous day ended, so a weekend's movements land in
  Monday's record and no recorded day is rewritten. Bank and card rows come through
  `/transactions/sync` from the login's `transactions_cursor`, saved only once all it handed
  back is on file; a changed row is changed in place and a removed one (or one gone back to
  pending) is deleted, both by Plaid's id. Investment transactions are read again over the last
  `REFRESH_DAYS`. A login Plaid says needs signing in again (`NEEDS_SIGN_IN`) is set `broken`
  and skipped until repaired; one failing login never stops the rest.
- **The evening refresh** (job `plaid_refresh_evening`, 7:30 PM US Eastern Monday to Saturday,
  grace three hours) is the same refresh with `record=False`: new bank and card transactions,
  late trades, balances and card details are brought up to date, but **no day is recorded**,
  since an evening balance is not where the day before ended. Only the morning run records. A
  run missed is not worth more than the next one; the grace only covers a short outage.
- **Refresh now** (`PlaidLinkService.refresh_mine`, `POST /portal/links/plaid/refresh`): the
  refresh for the viewer's own logins only, never a spouse's or a shared one; a login
  checked in the last ten minutes (`REFRESH_AFTER`) or one that needs signing in again is left as
  it is. It records the day before **only where the morning job would**
  (`plaid_refresh_service.records_a_day`: Tuesday to Saturday, before 9:30 AM Eastern; the same
  test applies after a repair); at any other time it brings transactions and balances in and
  records no day. Plaid updates investment accounts about once a day, so it often brings nothing newer.
- **Repairing a login** (`PlaidLinkService.repair_start` / `repaired`, routes
  `/portal/links/plaid/{id}/repair` and `/repaired`): Plaid Link opens in update mode for the
  same login (a link token made with its access key), so no new place on the plan is used and its
  transaction ids, and so its history, carry on. Afterwards Plaid is asked whether the login reads
  again; if so it is `active` again and refreshed at once. Only the login's owner can repair it.
  `/portal/accounts` says which accounts wait on it (`needs_sign_in`, and `login_id` for the
  owner); the Dashboard asks the owner to sign in again and tells anyone else whose login it is.
- **A credit card's limits and what is due** (`card_details`, `services/card_details.py`): the
  daily refresh and a card's first pull read the limit and available credit from the account's
  balances and, with one `/liabilities/get` per login, the cash advance limit, the payment due, the
  minimum, the last payment and the overdue flag; each is `None` where the institution does not send
  it and none is guessed. A refusal of liabilities (not offered, not ready) never fails a refresh:
  the balance-based figures are kept. `PortalAccount.card` carries them for an account in view (so a
  shared account's card is seen by exactly who sees the account); a card with nothing owed has no
  due date. The payment-due nudge names the **statement balance** (`last_statement_balance`, what the due date asks for) and says "owed now" for the balance, which also holds what was charged since; with no statement balance it says only "owed now". APRs and the statement date are not kept (the institution tested sends neither). Nothing
  in `perf` reads it.
- **Checking a login for accounts not seen before** (`PlaidLinkService.discover_new` /
  `discover` / `discover_mine`, routes `POST /portal/links/plaid/discover` for every one of the
  viewer's own active logins and `POST /portal/links/plaid/{id}/discover` for one): the stored key
  asks Plaid what the login shares now, and each account with no `brokerage_accounts` row gets one,
  `unmapped`. **A known account is never touched** (name, status, account and sleeve stay as they
  were), mapped or not, and repeating is safe. Nothing is added until the client confirms
  (`confirm`, as after a link). `PortalConnection.waiting_accounts` counts a login's `unmapped`
  rows (own logins only), so an abandoned link dialog shows up too. A login that is not `active`
  is counted (`needs_sign_in`), not read; a key that does not open is a 503 in plain words. Plaid
  shares only the accounts chosen when the login was made, so a new account at an institution may
  need `POST …/repair?select_accounts=true` (update mode with `account_selection_enabled`) first.
- Tests never reach Plaid: they pass a fake client to `PlaidLinkService` / `PlaidRefreshService`.

## How far a record can be trusted

`services/account_health.py` gives every account one state, on `/portal/accounts` as `health`:
**complete**, **provisional** (a difference in the last `SETTLE_DAYS` that may clear as
transactions post) or **incomplete** (a transaction is missing), with plain reasons and
`download_from`. A holdings difference is provisional only when holdings agreed before it and it
began in the last `SETTLE_DAYS`; one there since the very first record is history missing. Three checks feed it: the opening (`reconciliation["opening_problems"]`,
written by `OpeningPositionService.refresh`), the holdings check, and `cash_check`, which compares
each day the institution recorded cash with what the history works back to. A day that left part
of its total unpriced (options folded in, before contracts were listed) is not compared: its cash
was read as the settlement fund alone, short of what a margin account keeps beside it. In **any account**, a run of differing days spanning no more than `TIMING_DAYS` (4) with an agreeing
day on each side is not a gap (`account_health._past_timing`): an institution's cash can show a
movement a day or a weekend apart from the date its transaction carries (a bank's weekend deposit;
a settlement fund's month-end dividend, dated the last day and in the cash the next), and the
movements between the two agreeing days are all on file. The check changes no figure, so the rule
holds for investment accounts too. **A day also agrees when its figure is its close less exactly
that day's dividends and interest** (`account_health._income_by_day`, to the cent): income the
institution dates one day and shows in its cash the next, such as a settlement fund's month-end
dividend reinvested into itself. It holds on the first day compared, where the timing run cannot
(it needs an agreeing day before), and the opening, which never works back through a cash
difference, reads the same check. The record is worked
back from today, so the latest day always agrees and an earlier day that differs means a movement
after it is missing; every day before it is out by that amount, so **an opening is never worked
back through a cash difference**. That hold-back is the cash difference itself, said once: the opening
records it (`account_health.CASH_HELD_BACK`), and the health reasons and `gap_details` give it
as the cash difference with "The start of the history is worked out once the cash agrees", never
as a second fault at the start of the history. A rebuilt day worth less than nothing in an account not owed
money is incomplete too (shares and cash cannot be). The holdings check's `download_from` is the
last day holdings agreed, and none when even the first record differs: then all of the account's
activity is what to download. The rail marks an incomplete account, the Dashboard says which to
repair and from when, and System status lists it (alert wording names no account). Nothing here
changes a figure, but **no figure over time is shown from an incomplete record** (the Dashboard's
past year and the Performance tab say why instead), and **no nudge may be built on an account
that is not complete.**

**The details are asked for, never sent with the list.** `GET /portal/accounts/{id}/record-gaps`
(`account_health.gap_details`, any account in view, shared ones included) gives the holdings that
differ (symbol, the institution's shares against ours), the cash that differs on its last day (the
institution's figure, ours and the difference) and what the start of the history could not be worked
back from. It is read only and reuses the same checks as `health`, so the two never disagree; the
screens fetch it only when the viewer opens "Show what is missing".

**Accounts added together keep their whole record.** An account joining a set on a later day
brings what it held (`Day.brought`, part of `net_flow`): money in for the set, never a gain or a
loss, in the returns and the summary's gain alike (`PerformanceStatsService.daily`). The summary
and each period state it on its own (`brought`, inside `net_flow`), so a screen shows it as "Added
to the record" and never as a deposit.

**Options the custodian values on an account's first recorded day (listed as contracts, or left
in its total) that no trade on file holds open** (opened before the history, or sent without a
symbol) cannot be valued on any earlier
day, so its record starts on that day (`PerformanceBuildService._options_unexplained_from`).
Every rebuild works this out again: history added later that names the options (a custodian's
file) gives the account its full record back.

## Market data: the `md` schema

Reference data about securities and indices (`app/md/`, `DATA_MODEL.md` § "The `md` schema"),
separate from client data in `public` and `perf`. Plan, design, operation and limitations:
`../docs/MARKET_DATA.md` (the `docs/` folder is local only, not in the repository). Rules:

- **Current vs history.** A current table has one row per thing; a `_hist` table holds dated rows.
  Write both in the same transaction; a current table must always be rebuildable from its history.
- **Its jobs run only in the market-data worker** (`python -m app.md.worker`, the `md-worker`
  container), never in the web process or its scheduler. Each run goes through
  `md.jobs.tracked_run` (a Postgres advisory lock and a `md.job_run` row) and is listed in
  `md.schedule.MD_JOBS`, which System status reads. The worker never runs migrations.
- **Keep every fetched file** in `md.source_file` before reading it, so a reader can be fixed and
  the files read again. **One exception, FRED's nightly answers:** each macro run deletes the
  `fred` files more than 90 days old (`macro.KEEP_ANSWERS_DAYS`) of the series it read
  successfully, and keeps every first whole read (`<code> from 1776-07-04`) for good. A daily
  series' week-long read holds its whole history, so kept for ever they would add about 300 MB a
  year, in the database and every backup, for a few new values a night; the first read and the
  last 90 days are enough to fix a reader, and FRED can be asked again
  (`smriti/decisions/2026-12-31-fred-nightly-answers-kept-90-days.md`). A series that failed keeps
  its files; no other source and no macro table is touched.
- **Never apply a file that looks wrong**: outside the index's member range, or older than what is
  on file. Report it and leave membership as it was.
- **Nothing in `perf` reads `md`, now or later**; returns and valuations are untouched by market
  data. The app keeps its own prices in `perf.daily_price` and `md` will hold its own. Neither
  reads the other, and the two are never mixed in one calculation.
- **The portfolio engine reads `md` only through views made for it** (`md.security_list`,
  `md.security_close`, `md.index_close`; `DATA_MODEL.md` § "The `md` schema"), as its own login,
  never `md_reader`, which can read `md.security` and so the symbols clients hold. Those views offer
  every security ever in an index and every tracked fund, and never one added only because a client
  holds it. Such a view's comment starts
  "For the portfolio engine", which is how its login script grants it; changing one of its
  columns changes the engine's contract. A view over all securities (such as `day_return`)
  is never marked.
- **Keep `md` able to run on another machine.** No foreign keys or SQL joins between `md` and
  `public` or `perf`. Outside the package, import only `app.md.read` and `app.md.schedule` (the CLI
  is the exception); inside it, only `app.md` and `app.utils`. `worker.py` alone also opens the app's database, to hand
  `seed_securities` the list from `held_symbols`. `tests/test_md_separation.py` holds all this. A
  client screen that needs `md`'s data reads a small copy the app owns, refreshed by a job; it never
  depends on `md` being reachable. System status reads `md` through `read.py` and says so if it
  cannot (`MdUnavailable`).
- **`md` stands on its own:** it opens sessions through `md.database.MdSession` (`MD_DATABASE_URL`
  when set, the app's database otherwise), reads its settings from `md.config` (the same `.env`
  names, never `app.config`), and its tables use `md.base.MdModel`, in their own metadata, not the
  app's `Base`. A new `md` setting goes in `md/config.py`; a new `md` table extends `MdModel`.
- **`md` has its own migrations** (`migrations_md/`, run with `alembic -n md ...`). Its version
  table is inside the schema, so a dump of `md` carries it. A new `md` table goes there, never in
  `migrations/`. The backend applies both histories at start.
- **The model holds any market (`md.market`); every securities feed is American** (index levels also
  include Indian indices, in rupees; no Indian security is collected). A ticker is unique within a
  market, so a lookup by ticker must name one: today's jobs filter on `US_MARKET`. A security belongs
  to one market and has its own `currency`. Price tables key on the security and record the currency.
  Returns and tax lots have no currency handling, so nothing foreign may reach `perf`.
- **Daily closes (`md/closes.py`, `md.price_daily_hist`) are prices as traded, never adjusted,** and
  a day on file is never overwritten. Each close is dated by its own last trade (`last_trade_time`,
  Eastern), and a close from a day not yet over (before 5 PM Eastern) is not stored. Webull's daily
  bars are forward-adjusted with no option to turn that off, so these cannot be fetched later.
  Who is priced: every US security ever in an index (it stays priced after leaving) and every
  tracked fund (`md.tracked_fund`, `md-track-fund`). Snapshot requests take 100 symbols and one
  category; a symbol Webull does not know refuses the whole request (`WebullInvalidSymbols`), so
  it is dropped and the request repeated.
- **Adjusted history (`md/adjusted.py`, `md.price_adj_daily`) is what every return reads:** Webull's
  daily bars, adjusted for splits and dividends (a total return), about five years deep. When the
  source rewrites a series, the window is fetched again and older days on file are rescaled by the
  same factor; never mix these with prices as traded (`price_daily_hist`).
- **Macro series (`md/macro.py`, `md.macro_series`, `md.macro_value_hist`) come from FRED with every
  revision**, each value kept with the days it was known (`known_from`, `known_to`), so a question about
  a past day reads only what was published by then and a first reading is never lost. One list:
  `macro.SERIES` (code and area: growth, inflation, policy, conditions); names and units are FRED's. The
  job `md_macro_series` (7:00 PM Eastern on weekdays; FRED, not Webull, so the quiet hours do not apply)
  reads revisions from a week before its last run; a first run reads the whole history.
  **A series not read lately is a "needs a look" line** (`macro.stale_series`, through
  `md.read.stale_macro_series`): each series in `SERIES` whose `fetched_at` (set only when it is read
  in full) is more than four market days old, named with the day it was last read, never a count of
  days. Never the job's last run, which is recorded even when every series failed (a bad or missing
  key). Nothing when no series was ever read. It does not notice FRED answering with a series it
  has stopped updating. `FRED_API_KEY`
  is sent in each request's address, so **never log a request's address or an HTTP error's text**:
  log the error's type and status code only. Without a key the job is skipped. Every answer is kept in
  `md.source_file`, named by series and the day its read starts (`GDPC1 from 1776-07-04`), so a later
  read never replaces a whole history; a nightly read's answers are kept 90 days, the first whole
  read for good (above). **FRED's limits shape the reads:** at most 2,000 vintage dates in
  one request's real-time period, counting the one in force on its first day, so a series is read in
  windows of `VINTAGES` (1,900) vintages, each ending the day before the next begins so a value carried
  across joins up into one row (a daily series has a vintage nearly every day); and its vintage list is
  always fetched whole, since FRED answers a server error to a window with none. The weekly stress
  indexes (NFCI, STLFSI4) are re-estimated across their whole history every week, so they hold most of
  the rows (about 1.3 million of 1.5 million at the first load, 166 MB with the index).
- **Shiller's S&P data (`md/shiller.py`, job `md_shiller`, the 6th of each month, or `md-shiller`)**:
  price, dividends, earnings, CPI and CAPE since 1871, from shillerdata.com (the Yale copy stopped in
  2023; the file's address changes with each upload, so it is found from the page). Stored as macro
  series of area `valuation` (`SHILLER_P`, `_D`, `_E`, `_CPI`, `_CAPE`), each value known from the day it
  was fetched, so a later file's change is a revision. A file of fewer than 1,000 months is reported
  as a failed run and nothing changes. Read with `xlrd` (the file is old binary Excel).
- **Fund companies' figures and BlackRock's forecasts (`md/fund_figures.py`, `md-fund-figures`) are
  fetched by hand before an engine run, never on a schedule**, each file kept and each figure stored as
  a macro series known from the day it was fetched: a bond fund's yield to maturity (`FUND_YTM_<fund>`;
  iShares: its bonds' yields weighted by their share of the fund, from the download's Holdings sheet;
  State Street: its product file's figure) and BlackRock's US-dollar assets' expected returns over 10
  years (`SURVEY_BLK_<asset>`, area `survey`). Which asset stands for which of the engine's classes is
  the engine's choice. Personal use only, as for the companies' other files.
- **Funds' older closes (`md/backfill.py`, `md.price_adj_backfill`) are loaded by hand, never on a
  schedule** (`python -m app.cli md-backfill [--symbol X] [--check-only]`): Yahoo's adjusted closes
  for the years before Webull's, kept apart from `price_adj_daily` and joined to it only in the view
  `md.security_close`, for a fund whose checks pass (`price_adj_backfill_check`). The checks: the
  returns where both sources have closes (the newest `SETTLE_DAYS` left out, while a fresh dividend
  reaches both), no impossible move or long gap before Webull, and the fund company's yearly NAV
  returns over the whole span, annualised (`md/issuer.py`: iShares' fund download, State Street's
  NAV history and distributions; a year alone can differ by ten points in a crisis, when a fund
  trades at a discount to NAV, so the span decides). The companies' files are fetched only by this
  command, kept in `md.source_file`, and for personal use only (their terms allow personal,
  non-commercial use). Invesco's (PICB, DBC) refuse scripts and Vanguard's are not read: those funds
  join on the price checks alone. **Webull's adjusted series misses some dividends** (monthly payers in
  2023-25): where the company sides with Yahoo, the fund joins and the Market data page names it.
  Webull's rows are never rewritten here.
- **Index levels in `md` (`md/levels.py`, `md.index_level_hist`)** come from the Yahoo feed the app
  uses (`utils/yahoo_chart.py`, shared); a level is a price return, and every result says its basis.
  **One list of indices: `levels.INDEX_LEVELS_INFO`** (code, Yahoo symbol, name, country,
  currency, group, volatility); `LEVELS` is derived from it, and `/api/v1/research/indices` serves
  it to the page, so add an index there only, and only if Yahoo serves its history. It holds the
  US indices and 21 NSE indices (Nifty 50, Nifty 500 as Yahoo's `^CRSLDX`, Nifty Financial
  Services as `NIFTY_FIN_SERVICE.NS`, India VIX…). An index is **shown and asked for with a
  leading `^`** (`^SPX`, `^NSEI`) and **stored without it**: `performance.series` treats `^X` as
  the index always, and plain `X` as a security first, then an index; the Market data page
  flags an index code that is also a ticker. Results say what an index is
  (`insights._subject_notes`): an `INR` level is a return in rupees, before currency moves; a
  volatility index (VIX, India VIX) is expected volatility, never called a return or a gain.
  **Each market runs on its own clock** (`levels.MARKET_CLOCK`): a US close is final after 5 PM
  New York time, an Indian one after 4:30 PM IST. The US indices are fetched by
  `md_index_levels` (9:15 PM and 6:15 AM Eastern); the Indian ones by `md_index_levels_in`, on
  weekdays at 6:00 PM in Asia/Kolkata time (`schedule._india_levels_trigger`), so US clock
  changes never move it. `md-index-levels --market US|IN` runs one; without it, both. Volatility indices stay out of the Overview's stock indices.
  Yahoo is free and unofficial: an index can stop arriving while the run still succeeds, so
  `levels.stale_levels` names any index with no new level for more than 4 weekdays (or none at
  all) on the Market data page and on System status, and so in the alerts.
- **Returns are computed, never stored by period,** with `utils/returns.py` (shared with the
  portfolio figures: ISO weeks, calendar months, a period from the last close before it). Ad-hoc SQL
  uses `md.day_return` (a view) and `md.week_return` / `md.month_return` (materialized, refreshed by
  `md_refresh_returns`). `md/performance.py` answers the API (`/api/v1/research/returns`,
  `seasonality`, `consistent-months`, `movers`), reading `md.month_return` on Postgres for questions
  across many stocks. A group's figures use today's members and say so (`survivorship`).
- **How the asset classes moved together** (`md/asset_classes.py`, `GET /api/v1/research/asset-classes?period=all|3y|6m|3m|1m`
  and `GET /api/v1/research/stocks-and-treasuries`, both in `insights.TOOLS`): the 18 classes of the paper's
  policy and the Nasdaq-100 (QQQ), each through one tracked fund (`ASSET_CLASSES`, a display list that stands apart from the engine's
  own), as the correlations of their monthly total returns over every month all have (from July 2010,
  PICB's first full month) or the last 36, or of their **daily** total returns over the last 6, 3 or 1
  months (`SHORT_MONTHS`: monthly ones would be too few), read on the days every fund has a close, with
  each class's return (yearly for the monthly windows; over the period for the daily ones, never
  annualised), its volatility as a yearly rate and the average within and across families. Every answer
  says its `frequency`, `observations` and `chance_band`: how large a correlation two unrelated series
  reach by chance over that many returns (one time in 20, Fisher's approximation); and SPY against TLT over each rolling 36 months. Prices are
  Webull's adjusted closes and, for a fund whose backfill check passed, Yahoo's older closes scaled to
  meet them on Webull's first day: the join `md.security_close` makes for the engine, done the same way
  in Python so tests run it (the engine's view is not read). The figures match the engine's own run.
  **A fund whose closes miss dividends is said** (`dividends_missed` per class: the years of the period
  in which the fund company shows Webull's adjusted closes missed some, from
  `price_adj_backfill_check.webull_off_years`, as the Market data page names them), with a note, until
  the closes are corrected; its return there runs low.
  Describes the past only; fewer than 12 common months (36 for the line), or 15 common days, is a 404.
- **What moved an index** (`insights.index_contributors`, `GET /api/v1/research/index-contributors`):
  each member's weight at the start of the week times its return, for the indices whose fund's
  weights are stored (`md.index_weight_hist`: SP500, R1000, R2000; others answer 404). A stored day
  on or before the week's start is used (`weights_basis: "stored"`); otherwise the nearest later
  one is worked back by each member's return (`"worked_back"`, an approximation the notes say).
  The weights are the fund's, a close stand-in for the index's own. `python -m app.cli
  md-index-weights` stores them from the files already kept; each membership run stores the day's.
- **Index data is never pruned.** A history limit may apply only to stock and ETF prices in `md`.
- **The app and `md` spell tickers differently** (`BRK B`, `BRK.B`). Convert through
  `utils/symbols.py`; Webull answers `INVALID_SYMBOL` to `BRK.B`. Once `symbol_aliases` exists,
  match them only through it, never by comparing the text. Its upkeep job scans every table that
  stores symbols, so a new table that stores symbols must be added to the scan. Do not rewrite
  stored trades to match.
- **Tests never reach the network**: replace `md.sources.fetch` with the test's files. In SQLite
  the `md` schema maps to the default one (`tests/conftest.py`), so `md` table names must not
  repeat a `public` or `perf` table name.
- **Webull from market-data jobs goes through `md.webull.WebullClient`**: paced per endpoint at
  about half the lowest documented limit (fundamentals 30 a minute, others 120), outside 8:30 AM to
  6:00 PM Eastern on weekdays. A 429 raises `WebullRefused`: stop that part of the job for the run;
  never retry in a loop. Requests are counted into `md.job_run.requests`.
- **The SEC needs a contact email** (`SEC_CONTACT_EMAIL`); without it SEC lookups are skipped.
  Never write that address into a tracked file.
- Sectors are the 11 GICS sectors (`md.sector`). Precedence for sector: manual > iShares > Webull
  industry's sector > SEC code; for industry: manual > Webull > SEC. A Webull industry's sector is
  worked out from its index members (`ishares_majority`), not written by hand.
- By hand: `python -m app.cli md-index-membership`, `md-identifiers [--names-only]`, `md-classification
  [--refresh]`, `md-daily-closes`, `md-adjusted-history`, `md-backfill [--symbol XYZ] [--check-only]`, `md-macro-series`, `md-index-levels`, `md-refresh-returns`,
  `md-track-fund [--symbol XYZ --group gold] [--remove]`, `md-track-fund --file app/md/tracked_funds.txt [--apply]` (the list of tracked funds; each ticker is checked with Webull first, so a typo never becomes a security, and nothing changes without `--apply`), and `md-set-sector --symbol XYZ --sector IT --industry "…"` (never overwritten).
- **The Market data page (`/app/market-data`)** reads `GET /api/v1/admin/market-data/status`
  (`app/md/status_report.py`, through `read.market_data_status`): jobs, indices, coverage, tables and
  what is not built, with its own `attention` list. It is advisor-only, because the counts include
  symbols from holdings. A planned table goes in `PLANNED_TABLES` and leaves the list by itself once
  its model exists. A new `md` job only needs adding to `MD_JOBS` to appear there.
- **Security names:** the identifiers job (`identifiers.fill_names`) names a security still called by
  its ticker from its SEC company, else Webull's instrument name, and index files rename one the
  same way (`membership._security_for`). A real name is never replaced. Trademark marks (®, ™) are
  dropped. `md-identifiers --names-only` reads only Webull's instrument list (one request per page)
  to name securities still called by their ticker, without the SEC and FIGI lookups.

### Research and chatbot guardrails

Research (`/api/v1/research`, the Research page) and the planned chatbot read market data and
must never change anything. Two independent layers hold this; keep both.

- **Research reads `md` only through `md.database.ReadSession`.** Its engine makes every
  transaction read-only (`default_transaction_read_only=on`; `PRAGMA query_only` in SQLite) and
  connects as `MD_READ_DATABASE_URL` when set: the `md_reader` login, which has `SELECT` on the
  `md` schema and no rights at all on `public` or `perf`. On the server `docker-compose.yml` builds
  that address from `MD_READER_USER` (default `md_reader`) and `MD_READER_PASSWORD`; the script and
  the grants migration read the same name, so never write the name into code. Unset, or with no password in it, it uses `md`'s own
  URL, still read-only (`MdSettings.read_url`). Every function in `read.py`'s research section opens it through `_read()`.
- **Never use `MdSession`, `SessionLocal`, `get_db` or an engine** in `md/performance.py`,
  `md/insights.py` or `api/routes/research.py`, and never join client data into research.
  `tests/test_research_guardrails.py` scans for this and checks a write is refused.
- **`md_reader` is created by hand once per server** (`deploy/create-md-reader.sh`, password
  `MD_READER_PASSWORD` in `deploy/.env`, never in the repository). The `md` migration
  `c6a9d4e2f8b1` grants it `SELECT` and default privileges, so a new `md` table is readable
  without a new grant. Never grant it a write.
- **One registry: `insights.TOOLS`.** Each entry is a name, a description, JSON Schema parameters
  (`additionalProperties: false`) and a function; `GET /api/v1/research/tools` serves the list. A
  chatbot calls only these, never free SQL, and has no write path. A new insight is a function
  here plus a route, whose answer carries its basis (`total` or `price`), its sample (years or
  days) and `notes` in plain words; no advice wording.
- **Macro view shows the engine's macro scores and works none out** (`GET /api/v1/research/economy`,
  `services/engine_macro.py`): the portfolio engine scores the macro data with its own rules and publishes
  them to the view `saa.macro_page`; this reads it in a read-only transaction and answers
  `published: false` when the view is missing (the engine not set up), empty or unreadable, so Achalara
  works without the engine. Never copy the engine's rules into the backend. The answer says which version
  of the engine's rules the scores follow (`rules_version`, `rules_since`, `rules_change`, from the
  latest day's `rules`; a day published before versions were kept is version 1), and the page says it. For the table it reads back
  through what was published, never rescoring: each indicator's figure a month (28 days) and a year
  before the latest day, its percentile among the last ten years' published figures, one a month (the last on file in each, so
  the evening run's daily rows never outweigh the monthly years before them; from 24 of them),
  and since when its signal and each area's score have been unchanged, with each area's count of
  indicators at +1, 0 and −1. **A page that stops updating is a "needs a look" line** on System status
  (`StatusService._engine_macro`, through `engine_macro.latest_day`): the latest published day more than
  four market days old (`ENGINE_STALE_AFTER_MARKET_DAYS`); nothing when the engine is not set up. The line
  carries the day and no count of days, so its alert does not change, and resolve, from one day to the next. Tests never reach the view:
  the autouse `no_engine_page` fixture replaces `engine_macro._rows`. It is not in `insights.TOOLS` (the
  owner put the chatbot off).
- **Access:** research is shared reference data (`_SHARED_READ_PREFIXES` in `deps.py`): any
  signed-in user may `GET` it, nothing else. The Market data job page
  (`/api/v1/admin/market-data/status`) stays advisor-only.

## Reading Plaid's own answer

`services/plaid_inspector.py` asks Plaid one read question for a login and returns the answer as
Plaid sent it, for an admin working out why a figure looks wrong. Two doors, one service:
`python -m app.cli plaid-raw` (on the server, nothing leaves it but the JSON printed) and, admin only,
`GET /api/v1/admin/plaid/logins` (the logins, never a key) and `GET /api/v1/admin/plaid/logins/{id}/raw?product=` (`account_id=` cuts the answer to one account, after Plaid replies, so the connector the refresh uses is untouched).
Rules: only `accounts`, `holdings`, `investment_transactions`, `transactions` (from an empty cursor, never
saved) and `liabilities`; the access key is never in an answer; `SECRET_KEYS` (full account and routing
numbers) are removed wherever they appear; a long list keeps the newest rows and says how many there were
(`trimmed`); the answer is never stored or logged, only which login and which question. The routes are
`require_admin` on top of the router's own guard: an advisor or a client is refused. A new question goes in
`PRODUCTS` only if it reads. Tests cannot reach Plaid: they hand the service a fake client.

## System status

`GET /api/v1/admin/status` (`StatusService`) is what the advisor's System status page shows.
Its `attention` list is the plain-language summary of what needs a person; add a new check
there, not on the screen. A scheduled job must be wrapped in `run_log.tracked("<job id>")` and
listed in `status_service.JOBS` with its name and its times in plain words (`schedule`, shown in the
Runs column; a test fails when the scheduler and the list differ), or the page cannot show it. A job
with no run on record shows "No run on record yet": a job that has never run is not "missed" and is
not made up at start-up, so a new job, or one whose days have not come since runs began to be kept,
waits for its next scheduled time (the Plaid refresh runs Tuesday to Saturday only). Run one by hand
with `python -m app.cli plaid-refresh` or `sector-copy`; neither writes a run to the record. Each finished run is also kept in
`job_runs` (`services/job_history.py`), so the page still knows a job's last run after a restart;
recent warnings are in memory only and start empty at each restart. **A run missed while the
server was down is made up at start-up** (`scheduler.catch_up`, two minutes after start): a job
whose time passed with no run started since, within the grace `scheduler._schedule` gives it
(Plaid refresh three hours, until the market opens; the others most of a day). Add a new job to
`_schedule`, with its grace, never straight to the scheduler. The backup's result comes from a file the server's
`deploy/backup.sh` writes into `STATUS_DIR`.

**Alerts leave the app** (`services/alerts.py`, a Telegram bot when configured), so they carry
only the wording `StatusService` marks as safe: a "needs a look" line that names a client or an
account must be added with an `alert=` twin that does not. Never log the bot token; it is part
of the address the message is posted to.

A Plaid login's state is as fresh as its last morning refresh, which records
`status_checked_at`, and `disabled_at` when Plaid says the login needs signing in again. Each
account with an incomplete record is a "needs a look" line (`account_health`).

## What "Done" Looks Like

- Route returns real data, not a placeholder or empty list
- A corresponding test exists and passes (`backend/venv/bin/pytest backend/tests`)
- Edge cases handled in the service layer (empty results, zero positions, etc.)
- No TODO/FIXME comments remain
- Any schema change has an Alembic migration, `DATA_MODEL.md` is updated, and `../openapi.yaml` is updated
