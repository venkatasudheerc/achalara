# Where rebuilt days meet recorded ones, the difference is never a gain or loss

Status: Accepted
Decided by: the project owner, 2026-10-11 (the mechanism replaced since, the principle kept)

## Decision

An account's record has days the institution recorded (observed) and days worked out from trades and
prices (reconstructed). Where the two disagree, the difference is never counted as a gain or a loss.

**The mechanism of 2026-10-11 is superseded.** It set the step where reconstructed days met the
first observed day aside as a valuation adjustment, excluded from returns. Opening positions replaced
it (`services/opening_position.py`): what an account held before its history is worked back from the
institution's recorded holdings and stored as opening trades, so the reconstructed days already end
where the institution's do.

**Where the opening cannot be worked back** (a security works back below zero shares, or cash below
zero: a transaction is missing), the account opens empty, the reason is recorded, and its record is
incomplete (`account_health`). The difference then sits in the first day's opening value, never in a
day's return, and no figure over time is shown from an incomplete record.

## Why

A difference between what the history adds up to and what the institution reports is a gap in the
record, not something the investments earned.

## Checked

2026-12-30, on invented accounts whose opening could not be worked back (shares the trades cannot
explain; cash short of the history): every day's return factor was 1, the difference went into the
opening value, and the opening problem was recorded.
