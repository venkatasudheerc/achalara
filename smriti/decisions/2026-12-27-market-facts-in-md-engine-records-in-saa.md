# Market facts live once in `md`; the engine's own records live in `saa`

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

Market facts are kept once, in the `md` schema, whoever needs them: fund prices (Webull's, and
Yahoo's older years with their source) and the macro series. They are added through `md`'s own
migrations and fetched by `md-worker` with the code it already has (the Yahoo reader, every
download kept in `md.source_file`, runs tracked in `md.job_run`). The engine reads them only
through `md` views, with its own login.

The `saa` schema holds only the engine's own records: the policy and its versions, the returns
each run froze, runs, prompts, outputs, proposals, decisions and the paper portfolio. It holds no
price history. A run's frozen returns are a record of that run, never read as prices or updated.

The tracked funds list notes which funds the engine relies on (each keeps its own group, such as
`bond` or `gold`, since a fund has only one), and freezing a run refuses to start when any of them
lacks a recent price, so removing one from tracking cannot go unnoticed.

## Why

One copy of each fact: the same prices in two schemas could drift apart, and fetching them for the
engine would mean copying `md`'s fetch code, since `saa/` and `backend/` share no code. Research
can use the longer history and the macro series later. The engine stays separable, because it
reads views and does not care where their rows live.

## What was turned down

- **Yahoo's history and the macro series in `saa`**, fetched by the engine (proposed the same
  day): about five years of fund prices in two schemas, and `md`'s fetch code copied.
- **A fingerprint of each run's inputs in place of frozen returns:** no copy at all, but a run
  could not be reproduced if the data truly changed. Webull rewrites past adjusted prices.
