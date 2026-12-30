# The engine's equilibrium returns come from the policy's benchmark

Status: Accepted
Decided by: the project owner, 2026-12-28 (a Phase 1 choice)

## Decision

The equilibrium return method, and the Black-Litterman portfolio built on it, start from the
policy's own benchmark (its 60/40 portfolio), with risk aversion 2.5, as `saa/CLAUDE.md` states.
The policy benchmark is the starting point, chosen deliberately: a review that suggests another is
a change of method for the owner to decide, not a fix.

## Why

The policy is what the engine is asked to beat; starting from it keeps every method comparable with
the benchmark the policy names.
