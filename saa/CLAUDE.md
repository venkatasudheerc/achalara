# CLAUDE.md: the portfolio engine

Guidance for `saa/` (strategic asset allocation). **Nothing is built yet:** this file holds the
boundaries the build starts from. Why it is separate:
`../smriti/decisions/2026-12-26-saa-is-its-own-project.md`.

## Boundaries

- **No shared code with `backend/`,** in either direction. A formula needed on both sides is copied
  and tested on both. `../smriti/check.py` fails on an import across the line.
- **Never read client data:** nothing from `public` or `perf`, including symbols clients hold. An
  engine that needs client data is a new decision for the owner, not a workaround.
- **Write only to the `saa` schema,** through the engine's own migrations.
- **Achalara must work without the engine.** Nothing in `backend/` or `frontend/` may fail because
  the engine is stopped, missing or wrong.

## How it works

- **Code computes every number.** An AI agent judges and explains. It never does arithmetic, and
  its answer is checked against the figures it was given.
- **The output is a proposal** for a person to approve. Nothing here places a trade.
- **Tests use invented data and never call a paid or outside service.**

Do not import this file from the root `CLAUDE.md`. Claude reads it when it opens a file here, and
sessions working on the app do not need it.
