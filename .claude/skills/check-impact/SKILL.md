---
name: check-impact
description: Check what a change touches before it is called done. Use for every backend change, enhancement or bug fix (models, migrations, services, routes, access rules, jobs, readers, settings) and before committing or opening a pull request: it finds the backend's cross impacts, and carries every backend change through to the frontend (types, hooks, screens, roles, states), with the checks that prove both.
---

# Check the impact of a change

A change is not done when the line you meant to change works. It is done when everything that
reads, writes or shows what you changed still works, and the screens people use show it
correctly. Two guardrails, both always:

1. **Every change or bug fix is checked for cross impacts across the backend.**
2. **Every backend change is carried through to the frontend**: validated there, and enhanced
   where the screens need it.

Run this before `update-docs` and before any commit. Write what you found in the pull request
description under "Impact" (and tell Sai when something could not be checked).

## 0. A wrong figure from a feed: read the feed's whole answer first

When an account's figure is wrong and it came from a feed (Plaid) or a custodian's file, do not
fix the one row or number in front of you. A narrow fix leaves the next kind of row to break the
account again, and each fix looks like the last one failed. Before proposing anything:

- **Read every kind of row the source sends for that account**, not only the one that is wrong:
  each type, subtype and name, how the reader reads it (`outcome`), how many, and the cash each
  moved. For Plaid, group `brokerage_activities` by `payload->>'type'`, `payload->>'subtype'`,
  `payload->>'name'` and `outcome`. Read the holdings and balances too, with their dates
  (`python -m app.cli plaid-raw --product holdings`); a balance and its holdings can be from
  different days.
- **Ask, for each kind, what it really is** (money in, income, a move within the account, a
  trade) and whether reading it that way leaves cash and shares where the institution has them.
  One row can be two events: a plan sends a contribution or a reinvested dividend as one
  purchase, where a brokerage account sends two rows.
- **Check against the custodian's own file** for the weeks both cover, where one is on file.
- **Expect each kind of account to differ.** A 401(k), a 529 and a cash management account do
  not send what a brokerage account sends. A rule written for one kind is not right for another
  until its rows have been read.
- **Write one change for every kind found**, listed in one table (what the row is, how it is read
  now, how it should be), and say in the pull request which kinds were read.
- **Never call a record complete from one screen.** A check compares only the days recorded; an
  account whose first recorded day is recent hides earlier rows, and a row that posts later can
  undo it. Say which days the checks compared, and what is still unread.

## 0b. The institution's figure is newer than the record

Plaid often has a newer figure than the daily record holds: a bank or card balance read
since the last recorded day (days are recorded on market-day mornings only), a plan's
balance a day ahead of its holdings, a sale or assignment in the holdings before its
transaction arrives. The screen must agree with the institution; the record must stay true
to its own days. Keep the two apart:

- **The value now is the institution's latest figure.** Show what it reports today (the
  headline, the rail, net worth), never an older recorded day that lags it.
- **The difference is said, never folded in.** Keep the newer figure beside the record
  (`brokerage_accounts.cash_balance` with `balance_at`, `latest_balance` with
  `not_in_holdings`, pending rows) and say on screen what it is and when it was read ("Balance
  as <bank> reported it on <date> at <time>", "Includes $X … its holdings of <date> don't list
  yet"). Every total built from it (a tile, a cash column, Analysis) either adds the same
  difference or says it leaves it out, so no two figures on screen disagree silently.
- **Never write it into the record.** Recorded days, returns, the ledger, the opening and the
  health checks stay on the days the institution reported. Never turn the gap into cash, a
  gain or a made-up holding; it clears by itself when the holdings or transactions catch up.
- **Count nothing twice.** A newer total already holds the day's price move and new money;
  anything else priced live must come off the difference (`PortalService.positions`' live move).
- **A gap from timing is not a missing transaction.** Before reading a difference as history
  missing, ask whether the institution has simply moved on (an expiry or assignment the feed
  has not sent yet, a payday not yet recorded). Say so, and say what will close it (the next
  refresh, or a custodian's file when the feed sends such rows without a symbol).

## 1. Say what changed

```sh
R=$(git remote | grep -x mine || echo origin); git fetch $R main; git diff --stat $R/main...HEAD; git status --short
python3 smriti/in_flight.py    # other branches touching the same files
```

Read the diff, not just the names. List each change in **behaviour**: a column added or its
meaning changed, a rule (who sees what, what counts as a gain, what is a duplicate), a route's
request or response, a job's time or effect, a reader's mapping, a setting.

## 2. Backend: find everything it touches

For each change, find its readers and writers and decide, one by one, whether each still holds.
Search, do not remember:

```sh
grep -rn "<column|function|constant|route path>" backend/app backend/tests
```

| When this changes | Check these |
|---|---|
| A model, column or migration | Every query on the table (`grep -rn "Model\.\|<table>" backend/app`); services that build from it (rebuild, ledger, health, status, portal); the fresh-start and earlier migrations' assumptions; `upgrade` **and** `downgrade` run on a copy of the local database; tests that build the table by hand |
| Who may see or do what (`deps.py`, `AuthService`, guardrails, roles) | Every router's mount and route that bypasses the path rule (portal, `/trades/*`, `/auth/*`); admin, advisor and client each, and a staff preview (`as_client`); that a client never reaches another client's data; `tests/test_roles.py`, `test_auth.py`, `test_portal*.py` |
| A rule in a calculation (performance, opening position, cash, health, tax lots) | Every caller of the function and every screen figure built on it; observed days stay fact; opening trades stay derived and out of activity, matching and dedup (`NOT_OPENING`); the money-weighted and time-weighted returns, the summaries' opening value, monthly periods; a rebuild of the local accounts compared before and after (counts and since-inception figures), and why each difference is right |
| A feed or file reader (Plaid, the custodian's report) | Ingestion's dedup (`_ID_AUTHORITATIVE_SOURCES`, report keys), the cash ledger (`cash_amount`, `is_external_flow`), routing to sleeves, skipped rows counted, the record's health; a payload recorded from a real response where one exists |
| A route or its request/response | `openapi.yaml` (the contract test fails otherwise), every caller in `frontend/src/api/`, the access rule for it |
| A job or its schedule | `scheduler.py`, `status_service.JOBS` and System status, what it writes and what reads that, a server that was down at that time |
| A setting | `config.py`, `deploy/.env.example`, `docker-compose.yml`, what happens when it is empty |
| Anything `saa/` reads or writes (an `md` view, the `saa` schema, its database login) | Both sides of `smriti/decisions/2026-12-26-saa-is-its-own-project.md`: the engine still reads what it expects, still cannot reach `public` or `perf`, and Achalara still works with the engine stopped |
| Deleting anything (data, a column, a route, a feature) | Everything that referenced it (backend, frontend, tests, docs, `openapi.yaml`); production data the deploy will touch, with a dry run against a copy of the local database inside a rolled-back transaction |

Then prove it:

- `backend/venv/bin/pytest backend/tests -q` — the **whole** suite, never only the file you
  touched.
- A test for the new behaviour and one for the case that must not change, each failing without
  the change (check that once).
- `backend/venv/bin/python -m flake8 --select=F <changed files>`.
- For anything under `saa/`: `cd saa && .venv/bin/pytest` with a test database (see
  `saa/CLAUDE.md`), and `python -m saa status` there, which fails if its login can read client data.
- Where a change moves figures, run it on the local data and compare before and after.

## 3. Frontend: carry every backend change through

A backend change is not finished until the frontend has been checked against it. For each
change to a route, response field, rule or role:

1. **Find the consumers.** `grep -rn "<route|field>" frontend/src` — the endpoint wrapper
   (`src/api/endpoints/`), the hand-written type (`src/api/types.ts`), the hook
   (`src/hooks/`), and every screen that reads it.
2. **Regenerate and align types.** `cd frontend && npm run gen:api`, then make `types.ts` match
   `openapi.yaml` exactly (field names, nullability, enums such as roles).
3. **Decide what the screens need**, and do it in the same change:
   - a new field the person should see or act on (show it where it belongs, in plain words);
   - a removed or renamed field or route (nothing may still call it);
   - a new rule or refusal (the button is hidden where the API refuses it, and a refusal's
     message is shown, not swallowed);
   - every role that can reach the screen: admin, advisor, client, and an admin or advisor
     previewing a client (`?as=`); the preview must show exactly what the client sees;
   - every state: loading, empty, error, incomplete or provisional records, and none of the
     figures shown where the record is not trusted;
   - every chart: no two axis labels the same, dates (not repeated month names) where the range
     is a few months, and a year on a label that could be mistaken for another year
     (`lib/chartTicks.ts`).
4. **Prove it.** `cd frontend && npm run build`; screenshots of each changed screen at 390 and
   1440, light and dark (`ACHALARA_SESSION=<token> node scripts/screens.mjs <out> <route…>`),
   looked at as the family member who will read it (`feedback` memory: the UX bar).

If a backend change needs no frontend change, say why in the Impact notes (for example, an
internal refactor with identical responses).

## 4. Report

In the pull request (and to Sai):

- **Impact**: what else the change touched, backend and frontend, and how each was checked.
- **Not checked**: anything that could not be, and why (no real data, needs the server).
- **Changed on purpose**: figures or behaviour that differ afterwards, with the reason.

Then run `update-docs`.
