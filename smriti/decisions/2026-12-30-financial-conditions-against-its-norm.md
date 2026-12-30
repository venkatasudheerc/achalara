# Financial conditions: the Chicago Fed index read against its own 10-year norm

Status: Accepted
Decided by: the project owner, 2026-12-30

## Decision

The engine's `financial_conditions` rule stops reading the Chicago Fed's National
Financial Conditions Index (NFCI) as a level against fixed lines (+1 stressed at or above 0.00, −1
loose at or below −0.40). It reads how far the index sits from its own 10-year median, measured in
a spread of the same ten years that one crisis does not dominate: the interquartile range divided
by 1.349 (for a normal distribution, the standard deviation). As known on the day:

- **+1 stressed** at or above **+1.25** of that spread above the median;
- **−1 loose** at or below **−0.50** of it;
- 0 in between;
- **no signal** until ten years of weekly readings are on file (520), as the Baa rule waits for
  2,500 days.

This is a new version of the engine's macro rules (version 2; version 1 is the rules of
2026-12-28). The other two conditions rules (St. Louis Fed stress, Baa credit spread), and every
other rule, are unchanged.

**Past months.** Every month end the engine has published is scored again under version 2, from
what was known at each date, and stored beside version 1's scores, which are kept on file as they
were published. The page reads the latest version and says which version is in use.

## Why

**A fixed line at 0.00 is reached only in severe stress.** The index is built to average zero over
its whole history since 1971, a history that includes the far more volatile 1970s and 1980s. As
known at each date, it was never at or above 0.00 at any month end from May 2011 on, so the
"stressed" line is in practice out of reach and the "loose" line at −0.40 is where the index
usually sits: the rule read loose at 87% of those month ends and stressed at none, March 2020 and
2022 included.

**Against its own norm, as the credit rule does.** The Baa rule already scores the spread against
its 10-year median, so that "normal" means the last ten years. The same reading suits this index.

**A spread that one crisis does not distort.** How far the index moves has changed with the
decade, so the gap from the median needs a scale. The 10-year standard deviation, the first draft's
scale, carries a crisis for ten years: as known, it was 0.70 to 0.78 from 2011 to 2017 and only came
down through 2018 (0.55 to 0.73) and 2019 (0.25 to 0.49), to about 0.16 to 0.20 from mid-2020.
Read that way, November 2011 (a gap of +0.56) scored 0 while June 2022 (a gap of +0.42) scored +1,
and 2018 and 2019, with the same average index (about −0.8), read loose in 1 month and 11 months.
The interquartile range ignores the most extreme quarter of readings on each side, so a short crisis
moves it far less: on it, November 2011 scores +1 like June 2022, and 2018 and 2019 both read loose
in 11 months.

## The cut-offs

**Chosen with hindsight.** They are set from the long-run distribution of the gap, on the latest
vintage of the index (re-estimated each week over its whole history), weekly, from December 1980,
the first date with ten years behind it, to December 2026. That is knowledge no reading in the past
had: the cut-offs are a choice made today, applied to each date as known.

**Where they sit.** Stress comes as sharp rises far above the norm and easing as a shallow drift
below it, so the two lines are not mirror images. The upper line is set near the 85th percentile of
the gap and the lower near the 20th, each rounded to a quarter:

| Span (latest vintage, weekly) | 20th percentile | 85th percentile | Cut-offs, rounded | Weeks stressed / loose |
|---|---|---|---|---|
| 1981 to 2026 | −0.50 | +1.20 | +1.25 / −0.50 | 14% / 20% |
| 1981 to 2010 alone | −0.53 | +1.27 | +1.25 / −0.50 | 15% / 23% |
| 2011 to 2026, for reference | −0.41 | +1.05 | | |

1981 to 2010 alone gives the same cut-offs, so they do not depend on the last fifteen years.

## Four versions side by side

Every month end from January 2007 to 28 December 2026 (240) was scored four ways, with the other two
conditions rules as the engine has them; the area score is the plain average of the signals on file.

- **Old:** the level, +1 at or above 0.00, −1 at or below −0.40.
- **Standard deviation:** the gap in 10-year standard deviations, +1 at or above +1.0, −1 at or below −0.5 (the first draft).
- **Interquartile (proposed):** the gap in 10-year interquartile range / 1.349, +1 at or above +1.25, −1 at or below −0.50.
- **Index points:** the gap itself, +1 at or above +0.30, −1 at or below −0.15.

**Shares of month ends** (index signal loose / between / stressed; area loose / between / stressed;
then the number of times the index signal changed):

| Span | Version | Index signal | Area | Signal changes |
|---|---|---|---|---|
| As known, May 2011 on (188) | Old | 87 / 13 / 0% | 87 / 12 / 1% | 10 |
| | Standard deviation | 24 / 67 / 9% | 49 / 46 / 5% | 27 |
| | Interquartile | 44 / 47 / 9% | 57 / 37 / 5% | 41 |
| | Index points | 44 / 48 / 7% | 68 / 26 / 6% | 25 |
| 2016 on (132) | Old | 86 / 14 / 0% | 86 / 13 / 1% | 8 |
| | Standard deviation | 29 / 58 / 13% | 62 / 31 / 7% | 23 |
| | Interquartile | 46 / 42 / 12% | 65 / 28 / 7% | 27 |
| | Index points | 34 / 59 / 7% | 68 / 27 / 5% | 19 |
| 2007 to 2026 (240) ¹ | Old | 75 / 15 / 10% | 72 / 20 / 8% | 17 |
| | Standard deviation | 21 / 62 / 17% | 41 / 47 / 12% | 30 |
| | Interquartile | 36 / 47 / 17% | 48 / 40 / 12% | 48 |
| | Index points | 36 / 47 / 17% | 56 / 31 / 13% | 30 |

Index points read stressed far less often than the two scaled versions since 2016 (7% against 13%
and 12%). The area still leans loose under every version, since the St. Louis and Baa rules do too.

**Selected months** (NFCI as known; gap from its 10-year median; each version's signal, then its
area score; ¹ before NFCI's first vintage, see "Known at each date"):

| Month end | NFCI | Gap | In sd | In IQR | Signal: old / sd / IQR / points | Area: old / sd / IQR / points |
|---|---|---|---|---|---|---|
| Sep 2008 ¹ | 1.71 | +2.19 | +5.5 | +5.7 | +1 / +1 / +1 / +1 | +1.00 / +1.00 / +1.00 / +1.00 |
| Oct 2008 ¹ | 2.28 | +2.76 | +5.8 | +7.2 | +1 / +1 / +1 / +1 | +1.00 / +1.00 / +1.00 / +1.00 |
| Dec 2008 ¹ | 2.06 | +2.54 | +4.3 | +6.6 | +1 / +1 / +1 / +1 | +1.00 / +1.00 / +1.00 / +1.00 |
| Nov 2011 | −0.01 | +0.56 | +0.8 | +1.4 | 0 / 0 / +1 / +1 | 0.00 / 0.00 / +1.00 / +1.00 |
| Feb 2018 | −0.79 | −0.25 | −0.4 | −0.6 | −1 / 0 / −1 / −1 | −1.00 / −0.50 / −1.00 / −1.00 |
| Dec 2019 | −0.79 | −0.19 | −0.8 | −0.6 | −1 / −1 / −1 / −1 | −1.00 / −1.00 / −1.00 / −1.00 |
| Mar 2020 | −0.17 | +0.43 | +1.8 | +1.6 | 0 / +1 / +1 / +1 | +0.50 / +1.00 / +1.00 / +1.00 |
| Apr 2020 | −0.23 | +0.37 | +1.5 | +1.4 | 0 / +1 / +1 / +1 | 0.00 / +0.50 / +0.50 / +0.50 |
| Jun 2022 | −0.14 | +0.42 | +2.6 | +3.5 | 0 / +1 / +1 / +1 | 0.00 / +0.50 / +0.50 / +0.50 |
| Oct 2022 | −0.11 | +0.45 | +2.5 | +3.4 | 0 / +1 / +1 / +1 | 0.00 / +0.50 / +0.50 / +0.50 |
| Mar 2023 | −0.12 | +0.43 | +2.3 | +2.6 | 0 / +1 / +1 / +1 | 0.00 / +0.33 / +0.33 / +0.33 |
| Dec 2023 | −0.54 | −0.02 | −0.1 | −0.1 | −1 / 0 / 0 / 0 | −0.67 / −0.33 / −0.33 / −0.33 |
| Nov 2026 | −0.44 | +0.06 | +0.4 | +0.5 | −1 / 0 / 0 / 0 | −0.67 / −0.33 / −0.33 / −0.33 |
| 28 Dec 2026 | −0.44 | +0.07 | +0.4 | +0.5 | −1 / 0 / 0 / 0 | −0.67 / −0.33 / −0.33 / −0.33 |

The old rule's scores here agree with what the engine published, area and signal, at all 132 month
ends from January 2016.

## How sensitive the loose line is

Since 2016 (132 month ends), the share read loose and the number of signal changes, with the
stressed line held where each version has it:

| Version | Loose line | Loose | Changes |
|---|---|---|---|
| Old (level) | −0.40 | 86% | 8 |
| | −0.50 | 79% | 11 |
| | −0.60 | 49% | 12 |
| Standard deviation | −0.40 | 42% | 33 |
| | −0.50 | 29% | 23 |
| | −0.60 | 17% | 17 |
| Interquartile | −0.40 | 55% | 23 |
| | −0.50 | 46% | 27 |
| | −0.60 | 34% | 29 |
| Index points | −0.10 | 45% | 28 |
| | −0.15 | 34% | 19 |
| | −0.20 | 27% | 17 |

Every scaled version is sensitive to where the loose line sits: a tenth of a spread moves the share
read loose by 9 to 13 points. The index has stayed close below its median for most of the last
decade, so the lower line runs through the middle of where it usually sits. Each scaled version
also changes its signal about three times as often as the old rule.

## Known at each date

- **NFCI** vintages are on file from 25 May 2011. From then on every month uses the index as it
  stood that day, with its median and spread worked out from that same vintage. The index is
  re-estimated over its whole history every week, so today's figures for a past month differ:
  March 2020 read −0.17 at the month end, where today's vintage peaks near +0.30.
- **Before May 2011** (January 2007 to April 2011, 52 months, 2008 among them), a reading as known
  is not possible. Those months use the earliest vintage on file (May 2011) as a stand-in for all
  three series, are marked ¹, and count only in the 2007 to 2026 span.
- **St. Louis Fed (STLFSI4)** vintages start 10 November 2022 (the index was redefined in 2022). As
  in the engine, months before then have no St. Louis signal, and the area is the average of the
  other two.
- **Baa spread** vintages start 27 January 2014, so between May 2011 and December 2013 it has no
  signal here. The published page begins in 2016, so nothing published is affected.
- **The cut-offs** come from the latest vintage (see "The cut-offs"): hindsight, by design.
- **Month ends only:** a stress that rises and fades inside a month (mid-March 2023) can be missed
  by any rule read this way.

## Minimum history

The signal needs ten years of weekly readings (520) in the vintage read on the day, the counterpart
of the Baa rule's 2,500 days. Every vintage on file reaches back to 1971, so no month here falls
short (the fewest at any month end is 522); the requirement matters for a source with a shorter
history, or a future vintage cut back.

## The St. Louis Fed's +1.00 line

Left as it is. In the 50 month ends known so far (since November 2022) the index ranged from −0.98
to +0.34 and never reached +1.00. Over its full history in today's vintage (1993 to 2026) it was at
or above 1.00 in 8% of weeks (1998, 2001 to 2002, 2007 to 2011, 2016, 2020 and one week of March
2023), so the line is reached in real stress, unlike the NFCI's 0.00 in the as-known record. Since
2011 it read at or above 1.00 in 2% of weeks and at or below −0.50 in 37%, so it too leans loose.
To be looked at again once more history is known at its dates.

## What was turned down

- **The 10-year standard deviation** (the first draft): one crisis sets the scale for ten years, as
  above.
- **The gap in index points** (+0.30, −0.15): its meaning shifts with the decade's volatility, and
  since 2016 it reads stressed in 7% of month ends, against 12% to 13% for the scaled versions.
- **Keeping the level and moving the lines:** it still reads the index against an average set by
  the 1970s and 1980s.
- **Copying the Baa rule's cut-offs (+1.0, −0.3):** chosen for a different series.
- **The Chicago Fed's adjusted index (ANFCI)**, which removes what the state of the economy
  explains: it answers a different question (conditions given the economy, not conditions as they
  are), and it is not on file in market data.

## Known costs

- **The interquartile range is less distorted, not undistorted.** As known, it was 0.44 to 0.56
  from 2013 to 2017 and has been 0.12 to 0.18 since 2021, a fall of about two thirds where the
  standard deviation fell by about four fifths. A ten-year window that spans a change of regime still
  carries it.
- **More changes of signal:** 27 since 2016, against 23 for the standard deviation and 8 for the
  old rule, because a small spread since 2021 lets small moves cross a line. 10 of the index
  signal's 28 spells since 2016 last one month, and the area's label changes 23 times, against 13
  under the old rule.
- **The loose line is sensitive** (see above): its place is a judgment, set here by the long-run
  20th percentile.
