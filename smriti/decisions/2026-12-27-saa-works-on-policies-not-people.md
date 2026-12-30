# The engine works on policies, never on people

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

Everything in the `saa` schema is keyed by a policy (an id and its versions): each run and each
proposal names the policy version it was made for. Nothing in `saa` names a person, a client or an
account. If Achalara later links a person to a policy, that link is kept in Achalara's own tables.

A policy is the rulebook the engine follows and can never change: what it may hold, what it aims
for (return, volatility, worst fall) and how far it may stray from 60/40. Hard rules are never
broken; soft ones may be missed only with a written reason for the owner to answer. A new rule is a
new version, and old runs keep the version they followed.

Version 1 is the policy of the paper the engine follows (Ang, Azimbayev and Kim, *The
Self-Driving Portfolio*, 2026): its 18 asset classes; inflation plus 3 to 4% a year; 8 to 12%
volatility; a worst fall of 25%; tracking error against 60/40 of at most 6%. The universe and the
tracking error are hard, the rest soft. It is a starting point to build and test against; the
household's own rules follow as a later version.

## Why

It lets the engine serve more than one goal or household without ever reading client data, which
`saa/CLAUDE.md` forbids. Starting from the paper's policy lets the engine be built and checked
before the household's own rules are worked out.

## What was turned down

- **One policy for the household:** simpler at first, and a migration to change later.
- **Working out the household's rules first:** it would hold up the build; nothing reaches real
  money, so a starting version costs nothing.
