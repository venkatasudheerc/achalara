# Smriti: the team brain

*Smriti* is Sanskrit for "memory", or "that which is remembered".

What everyone working on Achalara shares: people, Claude sessions on a laptop and Claude sessions
in the cloud. If it is not in this repository, assume the others cannot see it. A chat, a session's
own memory and the `docs/` folder on one computer are all private to whoever has them.

This page is loaded into every Claude session, so keep it short.

## Where knowledge lives

| You need | Read |
|---|---|
| The rules for the part you are changing | `CLAUDE.md` at the root, and in `backend/`, `frontend/` or `saa/` |
| Why something is the way it is | `smriti/decisions/`, one file per decision |
| What others are changing now | `python3 smriti/in_flight.py` |
| What is built and what is next | `ROADMAP.md` |
| The tables, and the API | `backend/DATA_MODEL.md`, `openapi.yaml` |

## Every piece of work

1. **Before starting:** fetch, branch from the latest `main`, read the decisions that touch your
   area, and run `python3 smriti/in_flight.py`. It lists unmerged branches and the files they share
   with yours. It sees only what has been pushed, so ask about anything unpushed.
2. **If someone else is in the same files,** say so and agree who goes first. Never push to,
   rebase or delete a branch another person or session started, unless Sai asks for it. Claude's
   settings refuse the usual force-push commands, so Sai runs that step.
3. **While working:** when Sai settles a question that later work must follow, write it down as a
   decision in the same pull request. Do not leave it in a chat or a code comment alone.
4. **Before a pull request:** run `check-impact`, `update-docs` and `python3 smriti/check.py`.
5. **When handing over unfinished work,** say in the pull request what is done, what is left and
   what was not checked. The next session starts from that and nothing else.

## Guardrails

"Checked" means a machine refuses it. "Agreed" means only care holds it, so take more of it.

| Guardrail | Held by |
|---|---|
| `main` changes only through a pull request | Checked: GitHub ruleset |
| Only Sai merges. Claude never merges, even where its GitHub login could | Agreed |
| No keys, passwords, `.env` files, database dumps or real email addresses in the repository | Checked: `smriti/check.py` in CI, for the shapes it knows |
| No real client's name, account, holdings, trades or figures, in code, tests, docs or pull requests | Agreed: invent every example. Excel and database files are refused outside `tests/fixtures/`, but nothing can tell whether their contents are real |
| `backend/` and `saa/` share no code; market data stays apart from the app | Checked: `smriti/check.py`, `backend/tests/test_md_separation.py` |
| Research never writes, and never reads client data | Checked: `backend/tests/test_research_guardrails.py` |
| Tests never reach an outside service | Checked: `pytest.ini` leaves out `live` tests |
| Claude does not force-push, push to `main`, or open a `.env` file | Checked in part: `.claude/settings.json` stops the usual commands, not every way round |
| Nothing touches the production server, its database or its settings unless Sai asks for that step | Agreed |
| Every figure is computed by code. An AI may explain a figure, never produce one | Agreed |
| A guardrail is never loosened to make a change pass. Changing one is its own pull request, with a decision | Agreed |

## Writing a decision

Add `smriti/decisions/YYYY-MM-DD-short-name.md`, copying the headings of an existing one. A file for
each keeps two sessions from editing the same page.

- **Only what a person decided.** A recommendation nobody has answered has `Status: Proposed`, and
  no one builds on it as if it were settled.
- **Never rewrite an accepted decision.** Add a new one, and set the old one's status to
  `Replaced by <file>`.
- This repository is public. Decisions follow the same privacy rules as every other file.
