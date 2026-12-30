"""One whole run: expected returns, the 19 candidates, the ensembles, each checked.

Reads only the run's frozen inputs. ``store`` keeps the results with the run, once:
they are never changed afterwards (the migration's trigger refuses it), so what
the engine worked out for a run cannot be rewritten.
"""
from dataclasses import dataclass, field
from typing import Dict, List, Optional

import pandas as pd
from sqlalchemy import insert
from sqlalchemy.orm import Session

from saa import check, ensemble, frame, optimise, returns, risk
from saa.models import Run, RunEstimate, RunPortfolio, RunWeight
from saa.policy import Rules


@dataclass
class Portfolio:
    name: str
    kind: str  # candidate | ensemble
    group: str  # the method's group, or "ensemble"
    does: str
    weights: Optional[pd.Series]
    why_not: Optional[str] = None
    figures: Optional[check.Figures] = None
    verdict: Optional[check.Verdict] = None


@dataclass
class Result:
    run: Run
    rules: Rules
    estimates: List[returns.ClassReturns]
    portfolios: List[Portfolio] = field(default_factory=list)
    span: str = ""

    def of(self, kind: str) -> List[Portfolio]:
        return [p for p in self.portfolios if p.kind == kind]


def work_out(db: Session, run: Run, rules: Rules) -> Result:
    inputs = frame.load(db, run, rules)
    estimates = returns.estimate(inputs)
    ctx = optimise.context(inputs, estimates)
    sigma_all = risk.covariance(inputs.common(rules.symbols))
    inflation = returns.Methods(inputs).inflation
    all_months = inputs.monthly
    result = Result(run, rules, estimates, span=f"{ctx.months.index[0]:%Y-%m} to {ctx.months.index[-1]:%Y-%m}")

    def judged(p: Portfolio) -> Portfolio:
        if p.weights is not None:
            p.figures = check.figures(p.weights, rules, ctx.mu, sigma_all, ctx.months, inflation, all_months)
            p.verdict = check.check(p.figures, rules)
        return p

    for c in optimise.run_all(ctx):
        result.portfolios.append(judged(Portfolio(c.method.name, "candidate", c.method.group, c.method.does, c.weights, c.why_not)))
    allowed = [p for p in result.of("candidate") if p.verdict is not None and not p.verdict.refused]
    pool = ensemble.Pool(
        weights={p.name: p.weights for p in allowed},
        tracking_error={p.name: p.figures.tracking_error for p in allowed},
        ctx=ctx,
    )
    for c in ensemble.combine(pool):
        result.portfolios.append(judged(Portfolio(c.ensemble.name, "ensemble", "ensemble", c.ensemble.does, c.weights, c.why_not)))
    return result


WORDS = 300  # the length of saa.run_portfolio's text columns (why_not, does, stress_note)


def fit(text: Optional[str], length: int = WORDS) -> Optional[str]:
    """Text for a column of ``length`` characters: shortened, ending in an ellipsis, so a long
    solver message never fails the store on Postgres."""
    if text is None or len(text) <= length:
        return text
    return text[: length - 1] + "…"


def store(db: Session, result: Result) -> None:
    """Keep a run's results with it, once."""
    run_id = result.run.id
    if db.query(RunPortfolio).filter(RunPortfolio.run_id == run_id).first() is not None:
        raise ValueError("this run's results are already stored; they are never changed")
    db.execute(
        insert(RunEstimate),
        [
            {"run_id": run_id, "symbol": r.symbol, "method": name, "value": e.value, "why": e.why[:500]}
            for r in result.estimates
            for name, e in r.estimates.items()
        ]
        + [{"run_id": run_id, "symbol": r.symbol, "method": "blend", "value": r.blend, "why": "the plain average of the methods that ran"} for r in result.estimates],
    )
    for p in result.portfolios:
        f, v = p.figures, p.verdict
        db.add(
            RunPortfolio(
                run_id=run_id,
                name=p.name,
                kind=p.kind,
                group=p.group,
                does=p.does[:300],
                why_not=fit(p.why_not),
                expected_return=None if f is None else f.expected_return,
                expected_volatility=None if f is None else f.expected_volatility,
                tracking_error=None if f is None else f.tracking_error,
                max_drawdown=None if f is None else f.max_drawdown,
                stress_fall=None if f is None or f.stress is None else f.stress.fall,
                stress_note=None if f is None or f.stress is None else f.stress.said()[:300],
                refused=None if v is None else v.refused,
                verdict=None if v is None else v.summary()[:300],
            )
        )
    db.flush()
    rows = [
        {"run_id": run_id, "name": p.name, "symbol": s, "weight": float(w)}
        for p in result.portfolios
        if p.weights is not None
        for s, w in p.weights.items()
        if w > 1e-9
    ]
    if rows:
        db.execute(insert(RunWeight), rows)
    db.flush()


def lines(result: Result) -> List[str]:
    out = [f"Run {result.run.id}: prices to {result.run.as_of}, known by {result.run.known_by}; estimates over {result.span}."]
    for kind, title in (("candidate", "Candidates (19 methods)"), ("ensemble", "Ensembles (of the candidates within every hard limit)")):
        out += ["", title, f"{'':26}{'return':>8}{'vol':>7}{'track':>7}{'fall':>7}{'2008':>7}  verdict; largest weights"]
        for p in result.of(kind):
            if p.weights is None:
                out.append(f"{p.name:26}  not available: {p.why_not}")
                continue
            f = p.figures
            top = ", ".join(f"{s} {w:.0%}" for s, w in p.weights.sort_values(ascending=False).head(4).items() if w >= 0.005)
            fall_2008 = f"{f.stress.fall:>7.1%}" if f.stress is not None else f"{'':>7}"
            out.append(
                f"{p.name:26}{f.expected_return:>8.2%}{f.expected_volatility:>7.2%}{f.tracking_error:>7.2%}"
                f"{f.max_drawdown:>7.1%}{fall_2008}  {p.verdict.summary()}; {top}"
            )
    out += ["", "return and vol: expected, from the blended estimates and the covariance; track: expected tracking error",
            "against the benchmark; fall: the deepest fall over the months on file (risk.DEFINITIONS); 2008: the fall",
            "from 2007-10 to 2009-03, a fund with no price in a month having its weight spread across the others",
            "that month (stress.py). The drawdown limit reads the deeper of the two."]
    return out


def summary(result: Result) -> Dict[str, int]:
    made = [p for p in result.portfolios if p.weights is not None]
    return {
        "candidates": len(result.of("candidate")),
        "ensembles": len(result.of("ensemble")),
        "made": len(made),
        "refused": sum(1 for p in made if p.verdict.refused),
    }
