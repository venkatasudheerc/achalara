# The portfolio engine runs on demand, in production

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

Nothing in the engine runs all the time. A full run (freeze the inputs, compute the candidates,
run the agents, write the proposal) starts, runs and exits, quarterly and by hand, in production,
in the quiet hours of the night. Its own feeds (the macro series) are fetched by a short nightly run of the
engine, the older price history is loaded once, and both are kept in the `saa` schema
(`2026-12-27-saa-tables-live-in-the-saa-schema.md`). Webull's nightly prices stay with `md-worker`.

How it is started is settled in its own pull request. The starting point: a one-off container
started by a cron line on the server, as the backup is, never by the backend's scheduler; a hard
memory limit on that container; its result written as a status file the way the backup's is. The
first production run waits until a full run has been measured on a laptop.

## Why

Production collects market data every night, and a laptop copy does not, so the engine's inputs
are best there. Running only on demand keeps the small server free for the app. Starting it
outside the backend keeps Achalara working whatever the engine does.

## What was turned down

- **A container that runs all day:** it holds memory the app needs, for work done four times a year.
- **Running only on a laptop:** its market data is incomplete. Moving there later stays possible,
  since the engine reads only database views.
