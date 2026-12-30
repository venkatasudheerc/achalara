# A review finding that conflicts with a decision is raised, not applied

Status: Accepted
Decided by: the project owner, 2026-12-30

## Decision

Every review finding, from a person, a session or a tool, is checked against the decisions here and
the rules in the `CLAUDE.md` files before anything changes. A finding that conflicts with a decision
is taken to the project owner, saying which decision and why, and the code stays as it is until the
owner decides. Changing the decision is then a new decision file, never an edit of an accepted one.

## Why

A review sees the code, not always why it is so. Applying its fixes as they come would undo choices
made on purpose without anyone deciding to.
