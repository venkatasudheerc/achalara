# The engine reads market data only through views made for it

Status: Accepted
To be revisited: yes (see "To be revisited" below)
Decided by: the project owner, 2026-12-27

## Decision

The portfolio engine reads `md` only through the views whose comment starts "For the portfolio
engine" (`md.security_list`, `md.security_close`, `md.index_close`, `md.macro_series_list`,
`md.macro_value`), as its own login, never the tables and never `md_reader`. Changing one of those
views' columns changes the engine's contract.

## Why

The views offer every security ever in an index and every tracked fund, and never one added only
because a client holds it, so the engine cannot learn what clients hold
(`2026-12-27-saa-reads-every-index-member.md`).

## To be revisited

The owner accepted views-only access for now and will look at it again, for example when the
engine's universe grows to single stocks.
