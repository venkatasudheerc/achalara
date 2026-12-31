# FRED's nightly answers are kept for 90 days

Status: Accepted
Decided by: the project owner, 2026-12-31

## Decision

Market data keeps every fetched file in `md.source_file`, with one exception. After each macro run,
the files from FRED (`source = 'fred'`) more than 90 days old are deleted, for the series that run
read successfully. Each series' first whole read (`<code> from 1776-07-04`) is kept for good. A
series that failed keeps every file until it is read again. Nothing else is deleted: no other
source (Shiller's file, Yahoo's, the fund companies'), and no row of `md.macro_series` or
`md.macro_value_hist`.

## Why

Each nightly run asks FRED for the revisions of the last week. For a daily series (rates, spreads),
FRED's answer to that holds the series' whole history, since every date has a value valid that
week: about 16,000 observations for the 10-year Treasury yield, daily since 1962, of which about
five are new. Kept for ever, the 26 series' answers add about 1.1 MB a night, some 300 MB a year in
the database and in every backup, against about 25 MB a year of revisions actually stored. The first whole read and
the last 90 days are enough to fix a reader and read again, and FRED can always be asked again for
anything older.

## What was turned down

- **Keeping every answer for ever:** the backups would grow by about 300 MB a year each, for copies
  of the same history.
- **Keeping each answer cut to the dates that changed:** smaller still, but the kept copy would no
  longer be exactly what FRED sent, which is the point of keeping it.
