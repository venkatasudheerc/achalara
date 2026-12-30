# Performance is measured per sleeve and per account, never per position

Status: Accepted
Decided by: the project owner, 2026-10-11

## Decision

Returns are worked out for a sleeve, an account, and the sets built from them (a client, a
strategy, a group of accounts), never for a single position. A position's gain is shown, but no
position has a return series of its own.

The split of each period's result into realised gains, unrealised gains and income was considered
and left out of the stored record; it can be added later as three columns.

## Why

A position closed and opened again later would otherwise bring its old history back with it. A
sleeve or an account is the unit whose money in and out is known, so its return is well defined.

## What it costs

No "return on this holding" figure. A holding shows its gain against its cost.
