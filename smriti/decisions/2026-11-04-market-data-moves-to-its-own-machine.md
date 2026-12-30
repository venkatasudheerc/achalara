# Market data will move to a machine of its own

Status: Accepted
Decided by: the project owner, 2026-11-04

## Decision

Everything runs on the one server for now. At some later point, market data (`md`) moves to its own
machine, paired with an open-weight language model, while the app stays on the server. No date is
set.

Until then, nothing may tie `md` to the app's database: no foreign keys or joins across them, and no
live call from a client screen to `md` (the rules in `backend/CLAUDE.md`, "Market data"). If `md` also
stays on the server for the app, a setting may limit the server's copy of stock prices to three
years (`MD_HISTORY_YEARS`) while the other copy keeps more. Index data is never pruned.

## Why

The owner's direction for market data and research.

## What it costs

A screen that needs market data reads a small copy the app keeps, refreshed by a job, rather than
`md` itself.
