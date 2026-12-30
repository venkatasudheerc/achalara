# The engine's build stops at the macro agent, for now

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

The engine is built as far as the macro agent, and no further without the owner:

1. Data and policy (`md` views, Yahoo's older prices, macro series; the policy and freezing in `saa`).
2. The calculations, with no AI: return estimates, covariance, the candidate portfolios, the risk
   report and the policy checker.
3. The macro agent: code scores the economy; the agent names the regime and explains it, computing
   nothing.

Everything after it (the asset-class agents, the CIO memo, debate and voting, running in
production, the Allocations page, the paper portfolio, self-improvement, comparing the household's
accounts with targets) is brainstormed with the owner before anything is planned or built.

## Why

The steps up to the macro agent are well understood and useful on their own. The rest needs the
owner's judgment on how the engine should decide, and on what the household wants from it.

## What was turned down

- **Planning all of the paper's phases at once:** about 12 to 14 weeks of work, much of it on
  questions the owner has not yet thought through.
