# Every table made for the portfolio engine lives in the `saa` schema

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

Any new table created for the engine goes in the `saa` schema, through the engine's own
migrations. That includes the data it alone needs: the older fund prices from Yahoo, the macro
series, the frozen inputs of each run, the policy, runs, proposals and decisions. Its view that
joins Yahoo's prices with Webull's is in `saa` too.

`md` is not changed for the engine except to offer what it already holds: views over its own
tables (fund closes, index levels), made by `md`'s migrations, and tracking two more funds, which
adds rows, not tables. The engine fetches its own feeds, in its own on-demand runs, keeping each
download in its own table, never in `md.source_file`.

## Why

Keeping everything the engine makes in one schema keeps the engine separable: it can be moved,
dropped or rebuilt without touching `md` or the app, and `md` stays reference data the app
relies on.

## What was turned down

- **New `md` tables filled by `md-worker`** (the integration plan of 2026-12-26): it ties market
  data's worker and migrations to the engine.

## What it costs

The engine needs its own small fetch-and-keep code, copied rather than shared, since `saa/` and
`backend/` share no code. Research cannot show the macro series without a copy of its own.
