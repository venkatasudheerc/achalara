# CLAUDE.md: the portfolio engine

Guidance for `saa/` (strategic asset allocation). Why it is separate:
`../smriti/decisions/2026-12-26-saa-is-its-own-project.md`. **Built so far: the skeleton** (its
schema, login, migrations, container and CI); no tables or calculations yet.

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
- **Everything is keyed by a policy and its version,** never by a person.
- **Achalara must work without the engine.** Nothing in `backend/` or `frontend/` may fail because
  the engine is stopped, missing or wrong. The backend never runs the engine's migrations.

## How it works

- **Code computes every number.** An AI agent judges and explains. It never does arithmetic, and
  its answer is checked against the figures it was given.
- **The output is a proposal** for a person to approve. Nothing here places a trade.
- **Tests use invented data and never call a paid or outside service.**
- **Nothing runs all the time.** The container starts for a run and exits
  (`docker compose run --rm saa <command>`); it gets only its own login, never `deploy/.env`.

## Layout

| Path | What |
|---|---|
| `saa/` (the package) | `config.py` (its own settings, from `saa/.env` or the environment), `db.py`, `base.py` (`SaaModel`, schema `saa`), `models.py`, `status.py`, `__main__.py` |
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

# Tests: the Postgres ones also need the owner's address, on a database made for tests
SAA_TEST_ADMIN_URL=postgresql://postgres:<password>@localhost:5432/saa_test .venv/bin/pytest

# A new migration
.venv/bin/alembic revision --autogenerate -m "description"
```

On the server: `deploy/create-saa-login.sh`, then `docker compose run --rm saa migrate | status`
(`deploy/DEPLOY.md`). CI runs the same on Postgres (job "Portfolio engine on Postgres").

Do not import this file from the root `CLAUDE.md`. Claude reads it when it opens a file here, and
sessions working on the app do not need it.
