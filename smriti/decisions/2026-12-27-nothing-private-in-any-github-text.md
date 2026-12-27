# Nothing private in any text that reaches GitHub

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

No client's data and nothing read from production goes into any text on GitHub: tracked files,
commit messages, pull request titles and descriptions, and review and issue comments. That means
no name, account number or last four, ticker held, share count, price, balance, dollar figure or
date of a real trade. A check run on real data is described by what it showed, never by its
figures, and examples use invented tickers and round numbers. Whoever writes the text reads it
once for this before it is committed or posted (`CLAUDE.md`, `update-docs` § 4).

## Why

The repository is public. The rule already covered files, but a pull request description carried
a real share count from a production check, and a draft of a doc carried a real ticker and trade
taken from local output. A description's edit history keeps what is taken out, so text posted on
GitHub cannot really be taken back.

## What was turned down

- **Making the repository private now:** on the free plan its rulesets would stop being
  enforced and its Actions minutes would be limited; put off until that is settled.
- **A scan alone:** no pattern can tell a real share count or a held ticker from an invented one.
