# The macro page is the engine's; Achalara only displays it

Status: Accepted
Decided by: the project owner, 2026-12-28

## Decision

The macro rules belong to the portfolio engine: they are how it decides strategy, so they are
neither moved into market data nor copied into the backend. The engine scores the macro data with
them and publishes the result each weekday evening, after market data loads the macro series, in a
short run of a few seconds; Achalara shows it on a page of its own, Macro view, apart from the
stock-based Market patterns (a summary first, the details a scroll or a click away), and works no
score out. Every signed-in user sees it, family logins
included.

The AI macro agent and the research chatbot are put off: the agent's code is built and tested but
not used, no prompt is stored and nothing calls Claude; the page is not one of the chatbot's tools.

## Why

One home for the rules keeps the engine and the page from ever disagreeing, and keeps a rule change
to one place. A daily publish keeps the page as fresh as the data behind it, where publishing only
with each quarterly run would leave it months old.

## What was turned down

- **Moving the rules into market data, or copying them into the backend:** the rules are the
  engine's strategy, not market facts.
- **Publishing only with each run, or by hand:** the page would lag the data by weeks or months.
- **Showing the agent's regime and narrative now:** put off until the agent's use is designed.
