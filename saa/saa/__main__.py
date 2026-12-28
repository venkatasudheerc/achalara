"""The engine's commands: ``python -m saa <command>``.

  status                      what the engine's login can and cannot do (fails if it can read client data)
  migrate                     bring the saa schema to the latest migration
  policy [--policy ID]        show a policy's latest version (or --version N)
  policy add-paper --approved-by NAME
                              store the paper's policy as a new version of "paper"
  freeze [--policy ID] [--as-of DATE] [--known-by DATE] [--note TEXT]
                              freeze a run's inputs (refused, with every reason, if incomplete)
  runs                        the runs frozen so far
  verify RUN                  whether today's data still gives a run's frozen inputs
  returns RUN                 each asset class's expected return by every method, from a run's inputs
  candidates RUN              every optimiser's portfolio, checked against the policy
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


def _candidates(args) -> int:
    import resource
    import time

    from saa import check, frame, optimise, returns, risk
    from saa.models import Run
    from saa.policy import rules

    started = time.monotonic()
    with db.session() as session:
        run = session.get(Run, args.run_id)
        if run is None:
            print(f"No run {args.run_id}", file=sys.stderr)
            return 1
        found = rules(session, run.policy_id, run.version)
        inputs = frame.load(session, run, found)
    estimates = returns.estimate(inputs)
    ctx = optimise.context(inputs, estimates)
    candidates = optimise.run_all(ctx)
    sigma_all = risk.covariance(inputs.common(found.symbols))
    inflation = returns.Methods(inputs).inflation
    print(f"Candidates from run {run.id} ({ctx.months.index[0]:%Y-%m} to {ctx.months.index[-1]:%Y-%m}):")
    print(f"{'':26}{'return':>8}{'vol':>7}{'track':>7}{'fall':>7}  verdict; largest weights")
    for c in candidates:
        if c.weights is None:
            print(f"{c.method.name:26}  not available: {c.why_not}")
            continue
        f = check.figures(c.weights, found, ctx.mu, sigma_all, ctx.months, inflation)
        verdict = check.check(f, found)
        top = ", ".join(f"{s} {w:.0%}" for s, w in c.weights.sort_values(ascending=False).head(4).items() if w >= 0.005)
        print(
            f"{c.method.name:26}{f.expected_return:>8.2%}{f.expected_volatility:>7.2%}{f.tracking_error:>7.2%}"
            f"{f.max_drawdown:>7.1%}  {verdict.summary()}; {top}"
        )
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    peak_mb = peak / 1024 / 1024 if sys.platform == "darwin" else peak / 1024
    print(f"\n{len(candidates)} methods in {time.monotonic() - started:.1f} s, at most {peak_mb:.0f} MB of memory.")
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
    candidates_cmd = commands.add_parser("candidates")
    candidates_cmd.add_argument("run_id", metavar="RUN")
    candidates_cmd.set_defaults(run=_candidates)
    verify = commands.add_parser("verify")
    verify.add_argument("run_id", metavar="RUN")
    verify.set_defaults(run=_verify)
    args = parser.parse_args(argv)
    return args.run(args)


if __name__ == "__main__":
    sys.exit(main())
