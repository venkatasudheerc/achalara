# The portfolio engine is its own project in `saa/`

Status: Accepted
Decided by: the project owner, 2026-12-26

## Decision

The self-driving portfolio engine (saa, strategic asset allocation) lives in this repository, in a
top-level folder `saa/` beside `backend/` and `frontend/`. Three rules keep it separate:

- **No shared code.** Neither `backend/` nor `saa/` imports the other.
- **Data is the only link.** The engine reads market data through a read-only login and writes only
  to its own schema. It has no access to client tables.
- **It runs separately.** If the engine fails or is switched off, Achalara keeps working.

## Why

The owner did not want Achalara to become one large monolith. The two also do different jobs:
Achalara records what clients own and how it performed, and has to stay stable. The engine
researches what a portfolio should look like, will change often, and never needs client data.

## What was turned down

- **A package inside `backend/app`:** less setup, but it ties the engine to the app.
- **A separate repository now:** it would need its own data feeds, sign-in, alerts, backups and
  deployment. Moving `saa/` out later stays possible.

## What it costs

More setup in the first phase, and a little repeated code, such as return formulas.
