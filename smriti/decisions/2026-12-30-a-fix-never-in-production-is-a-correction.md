# A fix to a rule that never reached production is a correction, not a new version

Status: Accepted
Decided by: the project owner, 2026-12-30

## Decision

The engine's macro rules have versions (`macro_scores.RULES_VERSION`): a change of what a rule
measures, or of its thresholds, is a new version, decided in a file here, and the old version's
published scores are kept. A fix that makes a rule do what it always said it did, made before any
score under it reached production, is a correction: no new version and no decision file. The past
is scored again (`publish-macro --since`) and the correction is described in its pull request.

The first case: a year's change counted back twelve rows rather than twelve months, so a month
never published (the CPI has no October 2025) made a year thirteen months. Each series is now read
by date, and where the month a year before is missing there is no figure and no signal; nothing is
estimated.

## Why

A version keeps two readings of the past apart for people who saw the first. Before production,
nobody saw it, so a second version would only keep a wrong reading on file.

## What it costs

Local copies scored before the correction differ from the corrected history until they are scored
again.
