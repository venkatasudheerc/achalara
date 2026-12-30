# The engine may read every index member and tracked fund; stock selection comes later

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

The engine may read the symbols and price history of every security market data follows through
an index (every one ever in the S&P 500 or the Russell indices, about 3,000 stocks) and every
tracked fund, through `md` views. It never sees a security added to market data only because a
client holds it.

The engine's universe is to grow from the 18 asset classes to stocks. Only the data is opened now:
Phase 1 stays on the 18 classes, and how the engine chooses among stocks is designed with the owner
after the macro agent. Stocks' history is Webull's, about five years and growing; Yahoo's older
years stay for the funds alone.

## Why

The owner wants the engine to work with stocks as well as asset classes. Index members and funds
cover nearly every stock worth considering and reveal nothing about what the household holds, so
the rule that the engine never reads symbols clients hold still stands.

## What was turned down

- **Every security in market data:** it includes those added because a client holds them, which a
  run could pass to Claude's API.
- **Designing stock selection now:** thousands of stocks over five years need a different model
  from the 18 classes' optimisers, and it is past the macro agent, where the owner brainstorms first.
- **Yahoo's older years for every stock:** a large load on an unofficial source, biased toward
  survivors before market data began collecting.
