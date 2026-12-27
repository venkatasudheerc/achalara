# Older fund prices come from Yahoo once; Webull stays the nightly source

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

The engine's fund prices are Webull's adjusted closes wherever Webull has them, and Yahoo's
adjusted closes before that, loaded once by the engine, with each download kept. Yahoo's prices
are a table in the `saa` schema; a view there joins them with `md`'s fund closes, scaling Yahoo's to meet Webull's on the first day both have.

A fund is joined only if both checks pass, else it keeps only Webull's years and is listed for a
look:

- its daily and yearly returns agree with Webull's where both exist;
- its yearly total returns agree with those the fund's company publishes, which also checks the
  years before Webull's.

## Why

Webull serves only about five years of daily bars: one market regime, too short for return
estimates or a stress test that needs 2008. Yahoo has each fund's history from launch, but it is
unofficial, with no agreement or support, so it is not built into a daily path. The app already
uses Yahoo the same way for index levels.

## What was turned down

- **Webull alone:** five years cannot support a strategic allocation.
- **Yahoo for every day:** it can change or stop without notice.
- **A paid source:** not needed at family scale; revisit if the engine ever serves anyone else.
