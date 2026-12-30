"""The engine's commands: ``python -m saa <command>``.

  status                      what the engine's login can and cannot do (fails if it can read client data)
  migrate                     bring the saa schema to the latest migration
  policy [--policy ID]        show a policy's latest version (or --version N)
  policy add-paper --approved-by NAME
                              store the paper's policy as a new version of "paper"
  freeze [--policy ID] [--as-of DATE] [--known-by DATE] [--note TEXT]
                              freeze a run's inputs (refused, with every reason, if incomplete)
  prompt show NAME | prompt add NAME --file PATH --approved-by NAME
                              an agent's stored instructions (kept in saa.prompt, never in the repository)
  macro RUN [--ask]           the macro scores from a run's frozen macro values; --ask: the macro agent's reading
  publish-macro [--day D] [--since D]
                              the macro scores as known on a day, published for Achalara's Research page
  runs                        the runs frozen so far
  verify RUN                  whether today's data still gives a run's frozen inputs
  returns RUN                 each asset class's expected return by every method, from a run's inputs
  report RUN [--store]        the whole run: estimates, the 19 candidates, the ensembles, each checked
  risk RUN                    the risk report of the benchmark and of equal weights, from a run's inputs
"""
import argparse
import sys
from datetime import date
from pathlib import Path

from saa import db
from saa.status import check

_HERE = Path(__file__).resolve().parents[1]


def _status(args) -> int:
    with db.engine().connect() as conn:
        status = check(conn)
    print("\n".join(status.lines()))
    return 0 if status.ok else 1


def _migrate(args) -> int:
    from alembic import command
    from alembic.config import Config

    config = Config(str(_HERE / "alembic.ini"))
    config.set_main_option("script_location", str(_HERE / "migrations"))
    command.upgrade(config, "head")
    return 0


def _policy(args) -> int:
    from saa.policy import PolicyError, add_paper, describe, rules

    with db.session() as session:
        try:
            if args.action == "add-paper":
                if not args.approved_by:
                    print("Say who approves it: --approved-by NAME", file=sys.stderr)
                    return 2
                version = add_paper(session, args.approved_by)
                session.commit()
                print(f"Stored the paper's policy as version {version} of paper.")
                found = rules(session, "paper", version)
            else:
                found = rules(session, args.policy, args.version)
        except PolicyError as exc:
            print(exc, file=sys.stderr)
            return 1
        print("\n".join(describe(found)))
    return 0


def _freeze(args) -> int:
    from saa.inputs import Refused, freeze
    from saa.policy import PolicyError, rules

    with db.session() as session:
        try:
            found = rules(session, args.policy, args.version)
            frozen = freeze(session, found, args.as_of, args.note, args.known_by)
        except PolicyError as exc:
            print(exc, file=sys.stderr)
            return 1
        except Refused as refused:
            print("Not frozen. The inputs are not complete:", file=sys.stderr)
            for reason in refused.reasons:
                print(f"  - {reason}", file=sys.stderr)
            return 1
        session.commit()
        print("\n".join(frozen.lines()))
    return 0


def _runs(args) -> int:
    from saa.models import Run

    with db.session() as session:
        runs = session.query(Run).order_by(Run.frozen_at).all()
        if not runs:
            print("No runs frozen yet.")
        for run in runs:
            print(
                f"{run.id}  policy {run.policy_id} v{run.version}  as of {run.as_of.isoformat()}"
                f"  frozen {run.frozen_at:%Y-%m-%d %H:%M}" + (f"  {run.note}" if run.note else "")
            )
    return 0


def _verify(args) -> int:
    from saa.inputs import verify
    from saa.models import Run
    from saa.policy import rules

    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        same, message = verify(session, run, rules(session, run.policy_id, run.version))
        session.rollback()
    print(message)
    return 0 if same else 1


def _risk(args) -> int:
    import pandas as pd

    from saa import frame, risk
    from saa.models import Run
    from saa.policy import rules

    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        found = rules(session, run.policy_id, run.version)
        inputs = frame.load(session, run, found)
    months = inputs.common(found.symbols)
    cash = next((a.symbol for a in found.assets if a.code == "cash"), None)
    universe = inputs.universe
    portfolios = {
        "Benchmark": inputs.benchmark,
        "Equal weights": pd.Series(1 / len(universe), index=universe),
    }
    for title, weights in portfolios.items():
        figures = risk.report(weights, months, inputs.benchmark, cash)
        print("\n".join(figures.lines(title)))
        print()
    return 0


def _returns(args) -> int:
    from saa import frame, returns
    from saa.models import Run
    from saa.policy import rules

    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        inputs = frame.load(session, run, rules(session, run.policy_id, run.version))
    print(f"Expected returns a year over the next 10, from run {run.id} (inputs as of {run.as_of}):")
    print("\n".join(returns.lines(returns.estimate(inputs))))
    return 0


def _report(args) -> int:
    import resource
    import time

    from saa import pipeline
    from saa.models import Run
    from saa.policy import rules

    started = time.monotonic()
    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        result = pipeline.work_out(session, run, rules(session, run.policy_id, run.version))
        print("\n".join(pipeline.lines(result)))
        if args.store:
            try:
                pipeline.store(session, result)
            except ValueError as exc:
                print(exc, file=sys.stderr)
                return 1
            session.commit()
            print("\nStored with the run.")
    counts = pipeline.summary(result)
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / 1024 / 1024 if sys.platform == "darwin" else peak / 1024
    print(
        f"\n{counts['candidates']} candidates and {counts['ensembles']} ensembles ({counts['made']} made, "
        f"{counts['refused']} refused) in {time.monotonic() - started:.1f} s, at most {peak_mb:.0f} MB of memory."
    )
    return 0


def _prompt(args) -> int:
    from saa import prompts

    with db.session() as session:
        try:
            if args.action == "add":
                if not args.file or not args.approved_by:
                    print("Give the text's file and who approved it: --file PATH --approved-by NAME", file=sys.stderr)
                    return 2
                text = Path(args.file).read_text(encoding="utf-8")
                version = prompts.add(session, args.name, text, args.approved_by, args.note)
                session.commit()
                print(f"Stored version {version} of {args.name}.")
                return 0
            found = prompts.get(session, args.name, args.version)
        except prompts.PromptError as exc:
            print(exc, file=sys.stderr)
            return 1
        print(f"{found.name} version {found.version}, approved by {found.approved_by} on {found.created_at:%Y-%m-%d}:\n")
        print(found.text)
    return 0


def _macro(args) -> int:
    from saa import frame, macro_scores
    from saa.models import Run
    from saa.policy import rules

    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        inputs = frame.load(session, run, rules(session, run.policy_id, run.version))
        if args.ask:
            from saa import macro_agent, prompts

            try:
                reading = macro_agent.read(session, inputs)
            except prompts.PromptError as exc:
                print(exc, file=sys.stderr)
                return 1
            session.commit()
            print("\n".join(macro_agent.lines(reading)))
            return 0 if reading.accepted else 1
    scores = macro_scores.score(inputs)
    print(f"Macro scores from run {run.id}, as known on {scores.known_by}:")
    for area in macro_scores.AREAS:
        print(f"\n{area}: {scores.area(area)}")
        for s in scores.signals:
            if s.rule.area != area:
                continue
            if s.figure is None:
                print(f"  {s.rule.code:22} no figure on file")
                continue
            print(f"  {s.rule.code:22} {s.figure.value:>9.2f} {s.rule.unit:5} {s.signal:+d}  ({s.figure.observed}; {s.rule.said})")
    for name, fact in scores.facts.items():
        print(f"\n{name}: {fact}")
    return 0


def _publish_macro(args) -> int:
    import time

    from saa import clock, publish

    started = time.monotonic()
    days = publish.month_ends(args.since, clock.today()) if args.since else []
    days.append(args.day or clock.today())
    with db.session() as session:
        for day in days:
            row = publish.publish(session, day)
        session.commit()
        print("\n".join(publish.lines(row)))
    if len(days) > 1:
        print(f"({len(days)} days published, the month ends since {args.since} and {days[-1]})")
    print(f"In {time.monotonic() - started:.1f} s.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m saa", description="The portfolio engine.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("status").set_defaults(run=_status)
    commands.add_parser("migrate").set_defaults(run=_migrate)
    policy = commands.add_parser("policy")
    policy.add_argument("action", nargs="?", choices=["show", "add-paper"], default="show")
    policy.add_argument("--policy", default="paper")
    policy.add_argument("--version", type=int)
    policy.add_argument("--approved-by")
    policy.set_defaults(run=_policy)
    freeze = commands.add_parser("freeze")
    freeze.add_argument("--policy", default="paper")
    freeze.add_argument("--version", type=int)
    freeze.add_argument("--as-of", type=date.fromisoformat)
    freeze.add_argument("--note")
    freeze.add_argument("--known-by", type=date.fromisoformat, help="macro values as known on this day (default today)")
    freeze.set_defaults(run=_freeze)
    commands.add_parser("runs").set_defaults(run=_runs)
    risk_cmd = commands.add_parser("risk")
    risk_cmd.add_argument("run_id", metavar="RUN")
    risk_cmd.set_defaults(run=_risk)
    returns_cmd = commands.add_parser("returns")
    returns_cmd.add_argument("run_id", metavar="RUN")
    returns_cmd.set_defaults(run=_returns)
    report_cmd = commands.add_parser("report")
    report_cmd.add_argument("run_id", metavar="RUN")
    report_cmd.add_argument("--store", action="store_true", help="keep the results with the run (once)")
    report_cmd.set_defaults(run=_report)
    prompt_cmd = commands.add_parser("prompt")
    prompt_cmd.add_argument("action", choices=["show", "add"])
    prompt_cmd.add_argument("name")
    prompt_cmd.add_argument("--file")
    prompt_cmd.add_argument("--approved-by")
    prompt_cmd.add_argument("--note")
    prompt_cmd.add_argument("--version", type=int)
    prompt_cmd.set_defaults(run=_prompt)
    macro_cmd = commands.add_parser("macro")
    macro_cmd.add_argument("run_id", metavar="RUN")
    macro_cmd.add_argument("--ask", action="store_true", help="ask the macro agent for the regime (calls Claude; kept in saa.agent_call)")
    macro_cmd.set_defaults(run=_macro)
    publish_cmd = commands.add_parser("publish-macro")
    publish_cmd.add_argument("--day", type=date.fromisoformat, help="the day to score, as known then (default today)")
    publish_cmd.add_argument("--since", type=date.fromisoformat, help="also every month end since this day")
    publish_cmd.set_defaults(run=_publish_macro)
    verify = commands.add_parser("verify")
    verify.add_argument("run_id", metavar="RUN")
    verify.set_defaults(run=_verify)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
