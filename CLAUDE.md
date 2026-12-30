# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

@backend/CLAUDE.md
@frontend/CLAUDE.md
@smriti/README.md

## Project Overview

**Achalara** is a multi-client, multi-strategy investment portfolio management system for advisory firms. It tracks trades through a `Client → Account → Sleeve` hierarchy, calculates portfolio performance (MWR/TWR), links accounts through Plaid, adds history from the custodian's own files, and fetches live prices via Webull.

See `ROADMAP.md` for what is built and what is next, and `backend/INFRA.md` to run it locally.

## Starting the full stack

```bash
# Terminal 1 — backend infra + server
cd backend && docker-compose up -d
source venv/bin/activate && uvicorn app.main:app --reload --port 8000

# Terminal 2 — frontend dev server
cd frontend && npm run dev          # http://localhost:5173

# Regenerate typed API client after any openapi.yaml change
cd frontend && npm run gen:api      # copies ../openapi.yaml → src/api/schema.d.ts
```

## Monorepo Layout

```
Achalara/
├── CLAUDE.md              # this file — shared context
├── openapi.yaml           # OpenAPI 3.0 spec — source of truth for the API contract
├── README.md              # what Achalara is, and where to read next
├── ROADMAP.md             # built, next, deferred, technical debt
├── smriti/                # Smriti, the team brain: what every person and session shares: how we work, guardrails, decisions
├── docs/                  # local only, never in GitHub (the folder is git-excluded)
│   ├── OPEN_ITEMS.md      # action items, and gaps the frontend works around
│   ├── DATABASE_MODEL.md  # the full database model, indexes, performance concerns
│   ├── MARKET_DATA.md     # market data plan, design, running it, limitations
│   ├── idea.md            # the original vision
│   └── archive/           # superseded write-ups, e.g. the architecture review of 2026-10-11
├── backend/
│   ├── CLAUDE.md          # backend-specific guidance (read before touching backend code)
│   ├── app/               # FastAPI application
│   ├── migrations/        # Alembic migrations
│   ├── tests/             # pytest suite
│   ├── bruno/             # Bruno API collection
│   ├── INFRA.md           # running it locally: first run, start/stop, troubleshooting
│   └── ...
├── frontend/
│   ├── CLAUDE.md          # frontend-specific guidance (read before touching frontend code)
│   └── ...                # React + TypeScript app (Phase 5)
└── saa/                   # the portfolio engine, a separate project: its own schema, login and container
    ├── CLAUDE.md          # its boundaries and commands (read before touching saa code)
    ├── saa/               # the package (`python -m saa status | migrate`)
    ├── migrations/        # its own Alembic history, in the saa schema
    └── sql/               # create_login.sql: its database login and schema
```

**`openapi.yaml` at the root is the contract between frontend and backend.** The backend exposes it at `/docs`; the frontend generates a typed API client from it. Never duplicate endpoint definitions — update `openapi.yaml` when the backend API changes.

## The Sleeve Model (most important concept — applies to both layers)

Read `backend/DATA_MODEL.md` before touching models, performance calculations, or any UI that displays portfolio data. The hierarchy is:

```
Client ──< Account ──< Sleeve >── Strategy        (Sleeve = account × strategy instance)
                          ├──< Trade
                          └──< Position
```

- A **Strategy** is a firm-wide *definition* ("Growth", "Income") — global, reusable, no `account_id`/`client_id`. Names are unique case-insensitively; `POST /strategies` returns 409 on a duplicate.
- A **Sleeve** is one strategy *as run in one account* — the join between `Account` and `Strategy`. Sleeves own trades and positions. `UNIQUE(account_id, strategy_id)`.
- Trades/positions reference `sleeve_id`. Client is derived via `sleeve → account.client_id`.

This hierarchy must be reflected consistently in both the backend API routes and the frontend navigation / data-fetching logic.

## Cross-Cutting Conventions

- **No hardcoded secrets** anywhere — backend uses `.env` via `config.py`; frontend uses env vars via Vite's `import.meta.env`.
- **All IDs are UUIDs** (string, 36 chars). Never assume numeric IDs.
- **Timestamps are tz-aware** ISO-8601 strings in API responses.
- **`openapi.yaml` is the single source of truth** for request/response shapes. If you add or change an endpoint, update `openapi.yaml` too.
- **Every change is checked for its impact, backend and frontend.** Every change or bug fix is
  checked for cross impacts across the backend, and every backend change is carried through to
  the frontend (types, hooks, screens, every role and state), in the same change. Run the
  `check-impact` skill (`.claude/skills/check-impact/SKILL.md`) before `update-docs` and before
  any commit; the pull request says what was checked under "Impact".
- **Docs move with the code.** Before committing a change in behaviour, run the `update-docs` skill
  (`.claude/skills/update-docs/SKILL.md`): it maps each kind of change to the docs that describe it.
- **A new setting follows the settings beside it.** Before adding one, read how its neighbours are
  set in `deploy/.env.example`, `deploy/docker-compose.yml` and `config.py`, and do it the same way.
  `.env` holds only first-hand values (a user name, a password, a key); anything built from them,
  such as a database address, is built in `docker-compose.yml` (as `DATABASE_URL` is from
  `POSTGRES_USER` and `POSTGRES_PASSWORD`), never stored beside its parts. A credential is a name
  and a password, listed together with the other logins. A value used in more than one place (a
  login's name in a script, a migration and compose) is one setting with a default, never the same
  literal written in each.

## Working with the owner

How every session works, people and Claude alike:

- **Do the analysis before asking.** Before putting a choice to Sai, test the realistic options
  where possible (fetch the file, run the query, try the call), then give one table of pros, cons
  and a recommendation, and only then ask.
- **State risks plainly, the silent ones first.** Say what breaks, how badly and how quietly; say
  so when a step is low risk. A rule that quietly drops real rows is worse than a loud crash.
- **Thin, provisional code until a real payload is seen.** Test the structure first and exact
  field paths once real data has been read. Pin every new dependency.
- **Look at every screen before reporting it.** Screenshots at 390 and 1440 wide, light and dark,
  read as the family member who will use the page would read it.
- **Check what is staged before every commit** (`git diff --cached --stat`): every file must belong
  to the branch's one concern.
- **Finish, rebase, then open the pull request.** Complete the work, bring the branch up to the
  latest `main`, run the suites on it, then ask before pushing.
- **A review finding that conflicts with a decision is raised, not applied**
  (`smriti/decisions/2026-12-30-review-findings-are-checked-against-decisions.md`).

## Git and pull requests

- **`mine` is the GitHub remote on Sai's computer. In a fresh clone or a cloud session the same
  remote is `origin`:** read `mine` as `origin` there, here and in the skills.
- Work on a branch, push it to the `mine` remote, never to `main`; a ruleset makes `main`
  pull-request only, and only Sai merges. Ask before pushing a branch or opening a pull request.
- **Before every push to a branch with a pull request, check that it is still open:**
  `gh pr view <number> --json state -q .state` (where only GitHub's REST API works,
  `gh api repos/<owner>/<repo>/pulls/<number> -q '.state, .merged'`). Once it is `MERGED` or `CLOSED`, commits pushed to
  that branch reach nobody. Put the follow-up on a new branch from the latest `main`
  (`git fetch mine && git switch -c <new> mine/main`, then `git cherry-pick` the commits) and open a
  new pull request.
- After a pull request is opened, tell Sai about every further commit pushed to it before it is
  merged, so it is not merged without them.
- One concern per branch. Run the full backend suite (and `npm run build` for frontend changes)
  on the branch as it will merge, then scan for private data before pushing (`update-docs` § 4).
- **Nothing private reaches GitHub, in any text.** The repository is public, and so are commit
  messages, pull request titles and descriptions, and review and issue comments; a description's
  edit history keeps what was taken out. None of them may hold a client's data or production's:
  no name, account number or last four, ticker held, share count, price, balance, dollar figure
  or trade date. Describe a check by what it showed ("agree holding by holding, to the cent"),
  never by its figures, and write examples with invented tickers (`XYZ`) and round numbers, even
  when a real case prompted the change. Read every message and body once for this before
  `git commit`, `gh pr create`, `gh pr edit` or `gh pr comment` (`update-docs` § 4).
