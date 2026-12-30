# There is no household level above clients

Status: Accepted
Decided by: the project owner, 2026-11-14 (correcting a plan of 2026-11-08)

## Decision

A household is not a record above its members. Each person is a client, and a household is simply
one of the clients in the family, beside each member's own. Family members see one another's
accounts only through sharing, except the tax figures of a confirmed joint return. Sharing is
`account_access`, set by each account's owner; a client may also group the accounts they see (My
groups). Nothing is combined because people live together.

## Why

Who sees an account is the owner's choice, person by person. A level above the clients would either
show every member's accounts to the others, or need its own sharing rules beside the ones each
owner already sets.

## What was turned down

- **A household record that owns its members' accounts** (the plan of 2026-11-08): it would decide
  visibility for the owners.

## What it costs

A view of "the whole household" is a selection of accounts the viewer may see, not a stored total.
