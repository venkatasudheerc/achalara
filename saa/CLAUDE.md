# CLAUDE.md: the portfolio engine

Guidance for `saa/` (strategic asset allocation). Why it is separate:
`../smriti/decisions/2026-12-26-saa-is-its-own-project.md`. **Built so far: Phase 0** (its schema,
login, migrations, container and CI; the policy; freezing a run's inputs) and Phase 1's risk
figures (`frame.py`, `risk.py`), return methods (`returns.py`), the 19 optimisers (`optimise.py`) and
the policy checker (`check.py`), the ensembles (`ensemble.py`) and one command for a whole run
(`pipeline.py`, `python -m saa report`), with the 2008 stress test (`stress.py`). **Phase 1 is done.**
Phase 2 so far: the Claude client (`claude.py`), prompts and calls (`prompts.py`, `saa.prompt`,
`saa.agent_call`), the macro scores (`macro_scores.py`, rules approved by the owner on 2026-12-28)
and the macro agent (`macro_agent.py`, built but not used: the owner put the AI agent and the
chatbot off, 2026-12-28). The engine publishes its macro scores for Achalara's Macro view page
(`publish.py`).

## Decisions

Why the engine is the way it is, in `../smriti/decisions/`. Read the ones that touch your change
first; a change of any of them is a new decision, never an edit of an accepted one.

| Decision | What it settles | Status |
|---|---|---|
| `2026-12-26-saa-is-its-own-project.md` | Its own project in `saa/`, no code shared with `backend/` | Accepted |
| `2026-12-27-saa-is-for-the-owners-household-on-paper.md` | The owner's household, on paper money; no advice, no trades | Accepted |
| `2026-12-27-saa-works-on-policies-not-people.md` | Keyed by a policy and its version, never a person; version 1 is the paper's | Accepted |
| `2026-12-27-market-facts-in-md-engine-records-in-saa.md` | Market facts once in `md`; only the engine's own records in `saa` | Accepted |
| `2026-12-27-saa-reads-every-index-member.md` | Reads every index member and tracked fund, never what a client holds | Accepted |
| `2026-12-27-saa-prices-yahoo-history-webull-nightly.md` | Older fund prices from Yahoo once, Webull nightly, joined in a view | Accepted |
| `2026-12-27-fund-company-returns-settle-older-closes.md` | The fund company's own returns settle which older closes are joined | Accepted |
| `2026-12-27-saa-runs-on-demand-in-production.md` | Nothing runs all the time; a container per run | Accepted |
| `2026-12-27-saa-build-stops-at-the-macro-agent.md` | The build stops at the macro agent; what follows is brainstormed first | Accepted |
| `2026-12-28-the-macro-page-is-the-engines.md` | The engine scores the macro data; Achalara only displays it | Accepted |
| `2026-12-27-engine-reads-only-its-views.md` | Reads `md` only through the views made for it | Accepted, to be revisited |
| `2026-12-28-black-litterman-from-the-policy-benchmark.md` | Equilibrium returns start from the policy's benchmark, on purpose | Accepted |
| `2026-12-30-a-fix-never-in-production-is-a-correction.md` | When a fix to a rule needs no new version | Accepted |
| `2026-12-30-financial-conditions-against-its-norm.md` | Macro rules version 2: the Chicago Fed index against its 10-year norm | Accepted |
| `2026-12-27-saa-proposals-are-seen-by-the-admin.md` | Proposals seen by the admin only | Proposed: nothing builds on it |

## Boundaries

- **No shared code with `backend/`,** in either direction. `../smriti/check.py` fails on an import
  across the line. The engine's risk and return figures come from its own libraries; a function is
  copied, and tested on both sides, only if a figure must match Achalara's exactly.
- **Never read client data:** nothing from `public` or `perf`, including symbols clients hold. An
  engine that needs client data is a new decision for the owner, not a workaround. Its database
  login makes this a fact, not a promise: it has no rights there, and `python -m saa status` fails
  if it ever does.
- **Write only to the `saa` schema,** through the engine's own migrations. Market facts (prices,
  macro series) are not kept here but once, in `md`, read through `md` views marked for the engine
  (`md.security_list` and `md.security_close`: every security ever in an index, and the tracked
  funds, with older years from Yahoo for funds whose checks passed, marked by `source`;
  `md.index_close`; `md.macro_series_list` and `md.macro_value`, each value with the days it was
  known, so a run reads only what was published by its date), never `md`'s tables. `status` fails if the login can read
  anything else in `md`.
- **Everything is keyed by a policy and its version,** never by a person. A stored version is
  never changed or removed, and a run's frozen inputs are never changed (a run may be removed
  whole). The engine's login owns the schema, so a grant cannot hold this: the trigger
  `saa.refuse_change` does. A change of rules is a new version, added only by
  `python -m saa policy`, with the name of the person who approved it. Version 1 of `paper` is the
  paper's policy (`policy.PAPER_*`): a starting point, not the household's own rules.
- **A run computes only from what it froze** (`inputs.freeze`): every fund's daily total return and
  the macro values as known on its day, read from `md`'s views. It is refused, with every reason,
  when a fund has no prices or stopped updating (`STALE_DAYS`), or no macro value was known.
- **Achalara must work without the engine.** Nothing in `backend/` or `frontend/` may fail because
  the engine is stopped, missing or wrong. The backend never runs the engine's migrations.

## How it works

- **Code computes every number.** An AI agent judges and explains. It never does arithmetic, and
  its answer is checked against the figures it was given.
- **The output is a proposal** for a person to approve. Nothing here places a trade.
- **Tests use invented data and never call a paid or outside service.**
- **Figures follow one set of conventions** (`risk.py`): total returns; estimates from monthly
  returns over the months every fund has (from July 2010 with the paper's policy, PICB's first full
  month); a year is 12 months; portfolios rebalanced monthly; cash is the cash class's fund. Every
  report carries its definitions. A calculation reads only a run's frozen rows (`frame.load`).
- **The engine's day is New York's** (`clock.today`): its container runs on UTC, so an evening run at
  00:45 UTC would otherwise be filed under the next day. Every default day comes from there.
- **A run knows what was published by its `known_by` day** (today when frozen, unless a run for
  an earlier day names that day) and uses prices to its `as_of` day, the last close every fund has.
- **Expected returns: a class gets only the methods that have inputs** (`returns.py`): historical
  premium (all), bond yield (Treasuries, cash and investment-grade corporates from FRED), building
  block and CAPE (US large cap, from Shiller), equilibrium (from the policy's benchmark, risk
  aversion 2.5), survey (BlackRock's capital market assumptions, through `returns.SURVEY`, which says
  where a class is only a near match). The yield method prefers a fund's own yield to maturity
  (`FUND_YTM_<fund>`). Nothing is made up to fill a gap; the blend is the plain average of those
  that ran. Before a run, fetch the fund figures by hand (`python -m app.cli md-fund-figures`), then
  freeze. Every choice a method makes is stated in `METHODS`.
- **Optimisers give long-only, fully invested weights and apply no limit themselves** (`optimise.py`):
  the checker does (`check.py`). A candidate that breaks a hard limit is kept on record, refused; a
  soft miss is flagged, with its side (above, below). Every limit in a policy needs a check in
  `check.CHECKS`, or checking fails. A method that cannot run (no data, no solver answer: Clarabel,
  then SCS, or any other failure, recorded by its type) says why and the others still run. Settings (target volatility, resamples and their
  seed) are stated in `optimise.METHODS`.
- **A run's results are stored once and never changed** (`pipeline.store`, `saa.run_estimate`,
  `run_portfolio`, `run_weight`, under the same trigger as its inputs). Ensembles combine only the
  candidates within every hard limit; choosing among them is judgment, not built. Regime-conditional
  and composite-score weighting say they are not available (the macro reading; scoring rules not
  designed).
- **The 2008 stress test spreads, never invents** (`stress.py`, the owner's choice of 2026-12-28): from
  October 2007 to March 2009, a fund with no price in a month (PICB before June 2010; BWX and EMB in
  late 2007) has its weight spread across the others in proportion that month, and the result says
  which and for how long. The drawdown limit reads the deeper of that fall and the fall over the
  months on file.
- **Claude is asked through `claude.ask` only**: Claude Opus 5.5 at effort `high`, an answer
  constrained to a JSON schema, a server-side fallback on refusal (the answer records which model
  served it). Only market and macro figures are sent, never anything about clients. Every call is
  stored in `saa.agent_call` (prompt version, figures sent, raw answer, model, tokens, request id,
  and whether code accepted it), never changed.
- **Prompts live in `saa.prompt`, never in the repository** (the owner's choice while it is public):
  `python -m saa prompt add NAME --file PATH --approved-by NAME`, a new version each time; keep the
  file under the local `docs/`, never in a committed path.
- **The macro scores are rules in code** (`macro_scores.RULES`): each indicator's figure, its two
  thresholds and which side is +1 (`up`). An agent reads them and computes nothing. **The rules have a
  version** (`RULES_VERSION`, each described in `RULES_VERSIONS`): a change of any rule is a new version,
  decided by the owner in `smriti/decisions/`. Version 2 (2026-12-30) reads the Chicago Fed index against
  its 10-year median in its interquartile range / 1.349 (+1 at or above +1.25, −1 at or below −0.50, no
  signal under 520 weekly readings or with no spread;
  `smriti/decisions/2026-12-30-financial-conditions-against-its-norm.md`).
  **A figure reads its series by date, never by row** (`Series.calendar`, `Series.change`): a year's change
  is the latest period against the same period a year before, and an average needs each of its calendar
  months or weeks. Where one was never published (the CPI and unemployment have no October 2025), there
  is no figure and no signal; nothing is estimated.
- **The macro agent judges and explains; code checks it** (`macro_agent.check`): its answer has a
  fixed shape (`SCHEMA`: regime, confidence, runner-up, each area's score and reading, the figures it
  relies on, a narrative). It is accepted only if each area's score is code's, each quoted figure is
  one it was given at the value given, and every number in its words is one it was given (dates,
  years and quarter labels aside). A refused answer is kept, with why. Nothing uses the regime yet.
- **The macro page is the engine's; Achalara only displays it** (`publish.py`, the owner's choice of
  2026-12-28): `python -m saa publish-macro` scores market data's macro values as known that day with
  the engine's own rules, and keeps one row a day for each version of the rules in
  `saa.macro_published` (the same day again under the same version replaces it; an older version's
  rows are kept as published), each row's JSON saying its version (`rules`). Achalara reads the view
  `saa.macro_page`, which shows only the latest version, read-only; that view's columns are the
  contract. A short run each weekday evening (a cron line, `deploy/DEPLOY.md`); `--since` fills in
  past month ends from what was known at each, and after a change of rules scores them again under
  the new version. The rules are never copied into the backend.
- **Nothing runs all the time.** The container starts for a run and exits
  (`docker compose run --rm saa <command>`); it gets only its own login, never `deploy/.env`.

## Layout

| Path | What |
|---|---|
| `saa/` (the package) | `config.py` (its own settings, from `saa/.env` or the environment), `db.py`, `base.py` (`SaaModel`, schema `saa`), `models.py` (policy and runs), `policy.py` (versions, the paper's), `inputs.py` (freezing and verifying a run), `frame.py` (a run's inputs as tables: daily, monthly, the months every fund has), `risk.py` (risk figures, each with its definition in `DEFINITIONS`), `returns.py` (expected returns by method, each described in `METHODS`), `optimise.py` (the 19 ways of building a portfolio, in `METHODS` with their groups and settings), `check.py` (a candidate against its policy's limits), `ensemble.py` (the seven ways of combining the candidates within every hard limit), `pipeline.py` (a whole run, and storing its results once), `stress.py` (the fall from October 2007 to March 2009), `status.py`, `__main__.py` |
| `saa/recession.py`, `research/` | Research only, run by hand (`python -m saa.recession`): whether the chance of a recession in the next 12 months could be shown, tested on what was known each month. Not a command of a run, no page, nothing stored; the findings are in `research/recession-probability.md` |
| `migrations/` | Its own Alembic history; version table `saa.alembic_version` |
| `sql/create_login.sql` | The login and the `saa` schema it owns; safe to run again (it also gives tables back after a restore) |
| `tests/` | `test_offline.py` needs nothing; `test_login_rights.py` needs Postgres (marked `postgres`) |
| `requirements.txt` | Its own pins, Python 3.11; nothing follows `backend/`'s |

## Commands

Run from `saa/`. The environment lives at `saa/.venv/`.

```bash
python3.11 -m venv .venv && .venv/bin/pip install -r requirements.txt

# Once per database: the login and schema (locally, a database made for it)
docker exec pms-db psql -U postgres -c "create database saa_test"
docker exec -i pms-db psql -q -U postgres -d saa_test \
  -v engine=saa_engine -v pw=<password> -v db=saa_test < sql/create_login.sql

export SAA_DATABASE_URL=postgresql://saa_engine:<password>@localhost:5432/saa_test
.venv/bin/python -m saa migrate        # or: .venv/bin/alembic upgrade head
.venv/bin/python -m saa status         # what the login can reach; fails if it can read client data
.venv/bin/python -m saa policy add-paper --approved-by "<name>"   # the paper's policy as a new version
.venv/bin/python -m saa policy [--policy paper] [--version N]      # a version in plain lines
.venv/bin/python -m saa freeze [--as-of 2026-12-24] [--note TEXT]  # freeze a run's inputs
.venv/bin/python -m saa runs                                      # the runs frozen so far
.venv/bin/python -m saa verify <run id>   # whether today's data still gives the run's inputs
.venv/bin/python -m saa risk <run id>     # risk figures of the benchmark and of equal weights
.venv/bin/python -m saa returns <run id>  # each class's expected return by every method
.venv/bin/python -m saa report <run id> [--store]  # the whole run: estimates, 19 candidates, ensembles, checked
.venv/bin/python -m saa macro <run id> [--ask]  # the macro scores; --ask: the agent's reading (calls Claude)
.venv/bin/python -m saa prompt show macro # a stored prompt
.venv/bin/python -m saa publish-macro [--day D] [--since 2016-01-01]  # publish the macro page's scores

# Tests: the Postgres ones also need the owner's address, on a database made for tests
SAA_TEST_ADMIN_URL=postgresql://postgres:<password>@localhost:5432/saa_test .venv/bin/pytest

# A new migration
.venv/bin/alembic revision --autogenerate -m "description"
```

On the server: `deploy/create-saa-login.sh`, then `docker compose run --rm saa migrate | status`
(`deploy/DEPLOY.md`). CI runs the same on Postgres (job "Portfolio engine on Postgres").

Do not import this file from the root `CLAUDE.md`. Claude reads it when it opens a file here, and
sessions working on the app do not need it.
