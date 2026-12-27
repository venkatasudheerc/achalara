# The engine's proposals are seen by the admin only

Status: Proposed
Decided by: not yet; proposed 2026-12-27

## Decision

The Allocations page sits in the staff workspace's admin-only group, and its routes under
`/api/v1/admin`. A client login, the spouse's included, does not see it.

## Why

Target weights are advice, and the client screens allow no advice wording. Showing them on a
client login would be a deliberate exception for family, made as its own decision.

## What was turned down

- **Showing it on the spouse's own login now:** it breaks the client screens' rule as a side
  effect.
