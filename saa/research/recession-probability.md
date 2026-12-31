# Can the Macro view show the chance of a recession in the next 12 months?

Research only, 2026-12-31: nothing here changes a page, the API, the database or a schedule. The
code is `saa/saa/recession.py` (`python -m saa.recession` prints the report below from the database);
its tests are `saa/tests/test_recession.py`. The figures are from a copy of market data's FRED series
loaded on 28 December 2026, with the 10-year less 3-month spread to 24 December.

**Verdict: don't show it.** Tested month by month on what was known at the time, the estimate was no
better than always saying the average rate of recessions known then, and its stated chances ran high:
months it put at 20–40% were followed by a recession 18% of the time, and at 60% or more, never. With
four recessions to learn from, the test cannot tell a useful model from a lucky one either way.

## The model

A probit of "a recession in any of the next 12 months" on the month's average of `T10Y3M`, the
10-year less 3-month Treasury spread (from January 1982). Then one more input at a time, `NFCI` (the
Chicago Fed's financial conditions index) and `BAA10Y` (Baa corporate yields less the 10-year
Treasury), kept only if it clearly improves results on months the model had not seen.

## Testing it fairly

- **Each month's estimate is fitted only on what was known at the end of that month.** Each input is
  read as known then. FRED's vintages start in 2014 for `T10Y3M` and `BAA10Y` and in May 2011 for
  `NFCI`. Before that, each value is taken as first stored. The spreads are market prices, revised
  almost never, so that changes nothing for them. `NFCI` is re-estimated every week, so its values
  before 2011 carry hindsight, which flatters it.
- **Recessions are counted only once announced.** FRED's vintages of `USREC` start in May 2011.
  Before that, what was known is rebuilt from the NBER's announcement dates, in `USREC`'s convention:
  the months after the peak through the trough, and while the trough is not yet called, every month
  since the peak. From June 2011 the rebuilt months agree with FRED's vintages at every month end
  (186 checked), including when the 2020 recession and its end became known.
- **A recent month is never read as "no recession".** A month counts as calm only 12 months later,
  because the NBER took up to 12 months to call a peak (December 2007, called on 1 December 2008).
  Until then it is left out of the fit.
- **The comparison is always guessing the average rate known then:** the share of the months in each
  fit that a recession followed. Both are scored on 1985 to 2024 by the Brier score and log loss.
  2024 is the last month whose next 12 are settled. Log loss reads estimates between 0.1% and 99.9%.
- **The range of uncertainty** comes from a bootstrap of 24-month blocks, 2,000 draws, because each
  month's outcome overlaps the next 11. The range of today's estimate uses Newey-West errors over 12
  lags.

## Results: the spread alone, 1985 to 2024

| | All months (480) | Without 2020 (467) |
|---|---:|---:|
| Brier score, model | 0.168 | 0.155 |
| Brier score, average rate known then | 0.165 | 0.149 |
| Brier skill (90% range) | −0.02 (−0.26 to +0.19) | −0.04 (−0.30 to +0.16) |
| Log loss, model | 0.519 | 0.492 |
| Log loss, average rate known then | 0.526 | 0.489 |
| Log loss gain (90% range) | +0.007 (−0.064 to +0.112) | −0.003 (−0.074 to +0.091) |

"Without 2020" leaves out the months whose next 12 hold the 2020 recession (March 2019 to March 2020),
from the fits and from the scores. Either way the model is level with the plain average, and the range
runs from clearly worse to somewhat better.

### Before each recession

| Recession began | 12 months before | 6 | 3 | 1 | Highest in the 12 months |
|---|---:|---:|---:|---:|---:|
| August 1990 | 34% | 29% | 26% | 27% | 35% |
| April 2001 | 38% | 47% | 37% | 29% | 48% |
| January 2008 | 56% | 46% | 34% | 24% | 59% |
| March 2020 | 40% | 46% | 36% | 42% | 48% |

No recession was missed at 30%: each was preceded by a run at 30% or more. But no estimate before
one ever passed 60%, and in three of the four the estimate fell as the recession came closer. Once a recession is under
way the Federal Reserve cuts rates and the spread widens, so the months inside 2001 and 2008 were put
below 10%.

### Every run at 30% or more

| From | To | Highest | What followed |
|---|---|---:|---|
| Jan 1985 | Sep 1986 | 68% | false alarm |
| Nov 1986 | Mar 1987 | 37% | false alarm |
| Feb 1989 | Jan 1990 | 35% | the 1990 recession |
| Nov 1992 | Nov 1992 | 30% | false alarm |
| Mar 1995 | Mar 1996 | 54% | false alarm |
| Nov 1996 | Dec 1996 | 37% | false alarm |
| Feb 1997 | Feb 1997 | 30% | false alarm |
| Jul 1997 | Apr 1999 | 49% | false alarm |
| Mar 2000 | Feb 2001 | 48% | the 2001 recession |
| Aug 2005 | Oct 2007 | 59% | the 2008 recession |
| Nov 2018 | Dec 2020 | 48% | the 2020 recession |
| Jul 2022 | Nov 2025 | 74% | false alarm so far; the later months are not settled yet |

Seven runs were false alarms and four came before a recession. 1985–86 is partly the early fits,
which knew only the 1981–82 recession. 2022–25 holds the highest estimates of the whole test, from the deepest inversion
in it, with no recession through 2025.

### Does a stated chance come true that often?

| Estimate | Months | Average estimate | A recession followed | Separate spells |
|---|---:|---:|---:|---:|
| 0% to 10% | 63 | 7% | 19% | 8 |
| 10% to 20% | 144 | 15% | 12% | 21 |
| 20% to 40% | 170 | 29% | 18% | 26 |
| 40% to 60% | 82 | 47% | 26% | 15 |
| 60% to 100% | 21 | 67% | 0% | 4 |

**A stated 30% came true about 18% of the time, and 60% or more never did.** The months within a
band are not independent: they come in the spells counted, a few per recession, so these rates are
rough. The direction is clear, though: above 20%, the estimates ran high.

## One more input at a time, 1992 to 2024

Below, the spread alone's log loss less the log loss with the added input: above 0, the input
helped. It was to be kept only if the 90% range sits above 0 both with and without 2020.

| Input | All months | 90% range | Without 2020 | 90% range | Kept |
|---|---:|---|---:|---|---|
| NFCI | +0.092 | −0.035 to +0.246 | +0.144 | +0.031 to +0.287 | no |
| BAA10Y | −0.041 | −0.159 to +0.126 | −0.044 | −0.164 to +0.123 | no |

`NFCI` helps without 2020, and less clearly with it. Its values before 2011 carry hindsight (see
above), so even that gain is likely overstated. `BAA10Y` does not help.

## Today

Here the fit uses every month known now. The latest month is December 2026 to the 24th, with the
spread averaging 0.59 points.

- Fitted on every month: **24%** (90% range 14% to 37%).
- Fitted without 2020: **20%** (90% range 11% to 34%).

That range covers only the uncertainty in the fit. The test above says how much a figure from this
model has meant: about as much as the average rate.

## Is four recessions enough?

No. Since 1982 there are four recessions, and the first fits had only the end of a fifth. The block
bootstrap's ranges run from clearly worse than the average to somewhat better, so the data cannot
settle whether the spread helps. A tight rule for keeping an input (`NFCI`) cannot be met either.

**A longer history would help, and could be built from two monthly FRED series:** `GS10`, the 10-year
Treasury from April 1953, and `TB3MS`, the 3-month Treasury bill from 1934. Together they give the
same spread from 1953, adding the recessions of 1957–58, 1960–61, 1969–70, 1973–75 and 1980, plus all
of 1981–82: ten in all.

Two things would need care:
- **`TB3MS` is a discount yield.** It should be put on the same footing as the 10-year (a
  bond-equivalent yield) before taking the spread.
- **The NBER made no announcements before 1979,** so "known then" before 1980 would rest on an
  assumed delay. Twelve months, as here, is the natural choice, and it should be stated.

Neither series is added here.

## What this does not change

The macro scores, their rules and the Macro view's wording ("Describes; does not forecast") are
untouched. This is a test of whether a forecast could be shown, and its answer is no, not on this
evidence.
