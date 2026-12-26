# Shared knowledge and guardrails live in the repository

Status: Proposed
Decided by: nobody yet. Merging the pull request that adds this file accepts it; set the status to
Accepted in that pull request.

## Decision

What everyone needs to know is kept in `smriti/` and the `CLAUDE.md` files. A guardrail is checked by
a machine wherever it can be. The owner asked for this before work on `saa/` starts.

## Why

People and several Claude sessions work here at once, some on a laptop and some in the cloud. They
share the repository and nothing else. Until now part of the knowledge was in `docs/`, which is on
one computer, and in one session's memory. The privacy scan was a command someone had to remember.

## What was turned down

- **A document outside the repository:** it drifts from the code, and not every session can open it.
- **One long log file:** sessions working in parallel would conflict in it.
