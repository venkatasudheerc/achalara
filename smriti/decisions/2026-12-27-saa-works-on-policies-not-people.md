# The engine works on policies, never on people

Status: Proposed
Decided by: not yet; proposed 2026-12-27

## Decision

Everything in the `saa` schema is keyed by a policy (an id and its versions): each run and each
proposal names the policy version it was made for. Nothing in `saa` names a person, a client or an
account. If Achalara later links a person to a policy, that link is kept in Achalara's own tables.

## Why

It lets the engine serve more than one household without ever reading client data, which
`saa/CLAUDE.md` forbids.

## What was turned down

- **One policy for the household:** simpler at first, and a migration to change later.
