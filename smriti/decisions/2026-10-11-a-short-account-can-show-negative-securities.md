# An account that sells short can show negative securities and large cash

Status: Accepted
Decided by: the project owner, 2026-10-11

## Decision

In a margin account that sells short, the securities held can be worth less than nothing on a day
(the shorts outweigh what is owned) while cash is large (it holds the proceeds of the sales). That is
correct, not a data error. Where no money was ever invested in a sleeve (only shorts or written
options), it quotes no return at all rather than a meaningless one.

## Why

The short sales are real positions; reading the negative value as a fault would hide them.
