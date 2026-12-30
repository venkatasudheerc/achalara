# The fund company's own returns settle whether older closes are joined

Status: Accepted
Decided by: the project owner, 2026-12-27

## Decision

A fund's older closes from Yahoo join Webull's only when the fund company's own yearly returns
(at NAV) agree with them over the whole span both cover, annualised. The companies' files (iShares'
fund downloads; State Street's NAV history and distributions) are fetched only when
`md-backfill` is run by hand, never on a schedule, kept in `md.source_file`, and used only for
the household's own research: their terms allow personal, non-commercial use and forbid
reproduction.

Where the company agrees with Yahoo and Webull's own adjusted closes do not, the fund still joins,
and the Market data page names the funds whose Webull series misses something. Webull's rows are
not rewritten; correcting them is a separate step.

Funds whose company publishes nothing a script can read (Invesco's PICB and DBC refuse scripts;
Vanguard's VNQ is not read) join on the price checks alone.

## Why

Two sources that disagree need a third to say which is right. On the first load the companies
sided with Yahoo every time: Webull's adjusted series missed dividends of four monthly-paying bond
funds in 2023-25, so keeping such funds out would have punished the source that was right.

## What was turned down

- **No fund-company check:** nothing would settle which source is right when they disagree.
- **Keeping a fund out whenever the sources disagree:** BIL, HYG, LQD and AGG would lose their
  older years because of Webull's gaps, not Yahoo's.
- **Comparing year by year:** in a crisis a fund trades at a discount to its NAV that unwinds a
  year later (bond funds in 2008-09), so single years differ by up to ten points with nothing wrong.
