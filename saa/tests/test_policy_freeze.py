"""The policy and frozen runs, on Postgres: versions only ever added, runs frozen whole.

Market data's views are stood in for by invented tables in an md schema of the
test database, with the same columns, granted to the engine's login.
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.orm import Session

from saa.inputs import Refused, freeze, verify
from saa.models import PolicyLimit, Run, RunReturn
from saa.policy import PAPER_ASSETS, PolicyError, add_paper, add_version, rules

pytestmark = pytest.mark.postgres

FUNDS = [a[3] for a in PAPER_ASSETS] + ["AGG"]
LAST = date(2026, 12, 24)


@pytest.fixture
def market(admin, engine_login):
    """Invented closes for every fund and a few macro values, as md's views give them."""
    with engine_login.connect() as conn:
        login = conn.execute(text("select current_user")).scalar_one()
    with admin.begin() as conn:
        made = conn.execute(text("select to_regnamespace('md') is null")).scalar_one()
        if made:
            conn.execute(text("create schema md"))
        conn.execute(text("create table md.security_close (symbol text, price_date date, adj_close numeric, currency text, source text)"))
        conn.execute(text("create table md.macro_value (code text, observed date, value numeric, known_from date, known_to date)"))
        for table in ("security_close", "macro_value"):
            conn.execute(text(f"comment on table md.{table} is 'For the portfolio engine: a stand-in'"))
        days = [LAST - timedelta(days=i) for i in range(30) if (LAST - timedelta(days=i)).weekday() < 5]
        for n, symbol in enumerate(FUNDS):
            for i, day in enumerate(sorted(days)):
                source = "yahoo" if i < 5 else "webull"
                conn.execute(
                    text("insert into md.security_close values (:s, :d, :c, 'USD', :src)"),
                    {"s": symbol, "d": day, "c": 50 + n + i * 0.1, "src": source},
                )
        conn.execute(text("insert into md.macro_value values ('ZZCPI', '2026-10-01', 3.1, '2026-11-13', '2026-12-09')"))
        conn.execute(text("insert into md.macro_value values ('ZZCPI', '2026-10-01', 3.2, '2026-12-10', null)"))
        conn.execute(text("insert into md.macro_value values ('ZZCPI', '2026-11-01', 3.0, '2026-12-28', null)"))
        conn.execute(text(f"grant usage on schema md to {login}"))
        conn.execute(text(f"grant select on md.security_close, md.macro_value to {login}"))
    yield
    with admin.begin() as conn:
        conn.execute(text("drop table md.security_close, md.macro_value"))
        conn.execute(text(f"revoke usage on schema md from {login}"))
        if made:
            conn.execute(text("drop schema md"))


@pytest.fixture
def session(engine_login, admin):
    with Session(engine_login) as s:
        yield s
        s.rollback()
    # Stored versions cannot be removed by anyone using the tables as meant; tests clear
    # them as the owner, with the guard set aside for that alone.
    with admin.begin() as conn:
        conn.execute(text("set session_replication_role = replica"))
        for table in ("macro_published", "agent_call", "prompt", "run_weight", "run_portfolio", "run_estimate", "run_macro", "run_return", "run", "policy_limit", "policy_benchmark", "policy_asset", "policy_version", "policy"):
            conn.execute(text(f"delete from saa.{table}"))


def test_the_papers_policy_is_version_one_and_a_change_is_a_new_version(session):
    assert add_paper(session, "someone") == 1
    first = rules(session, "paper")
    assert first.version == 1 and len(first.assets) == 18
    assert first.symbols[-1] == "AGG" and len(first.symbols) == 19
    hard = {l.code for l in first.limits if l.hard}
    assert hard == {"universe", "long_only", "tracking_error"}
    assert add_paper(session, "someone") == 2
    assert rules(session, "paper").version == 2 and rules(session, "paper", 1).version == 1


def test_a_stored_version_is_never_changed_or_removed(session):
    add_paper(session, "someone")
    session.commit()
    limit = session.query(PolicyLimit).filter_by(code="volatility").one()
    limit.high = Decimal("0.5")
    with pytest.raises(DBAPIError, match="never changed"):
        session.flush()
    session.rollback()
    with pytest.raises(DBAPIError, match="never changed"):
        session.execute(text("delete from saa.policy_version"))
    session.rollback()


def test_a_version_needs_an_approver_and_a_whole_benchmark(session):
    with pytest.raises(PolicyError, match="approved"):
        add_paper(session, " ")
    with pytest.raises(PolicyError, match="100%"):
        add_version(session, "zz", "Invented", "someone", PAPER_ASSETS, [("SPY", Decimal("0.5"))], [])


def test_a_freeze_copies_returns_and_the_macro_values_known_that_day(market, session):
    add_paper(session, "someone")
    frozen = freeze(session, rules(session, "paper"), note="test", known_by=LAST)
    session.commit()
    run = frozen.run
    assert run.as_of == LAST and len(frozen.funds) == 19
    first, days, sources = frozen.funds["SPY"]
    assert days == sum(sources.values()) and set(sources) == {"yahoo", "webull"}
    # Known on 24 December: October's revised reading; November's came on the 28th.
    assert run.known_by == LAST
    macro = session.execute(text("select code, observed, value from saa.run_macro where run_id = :r"), {"r": run.id}).all()
    assert macro == [("ZZCPI", date(2026, 10, 1), Decimal("3.200000"))]
    assert verify(session, run, rules(session, "paper")) == (True, "Today's data gives exactly the inputs this run froze.")
    row = session.query(RunReturn).filter_by(run_id=run.id).first()
    row.ret = Decimal("0")
    with pytest.raises(DBAPIError, match="never changed"):
        session.flush()
    session.rollback()


def test_a_missing_fund_refuses_the_run_with_its_reasons(market, session, admin):
    add_paper(session, "someone")
    session.commit()
    with admin.begin() as conn:
        conn.execute(text("delete from md.security_close where symbol = 'PICB'"))
        conn.execute(text("delete from md.security_close where symbol = 'GLD' and price_date > '2026-12-10'"))
    with pytest.raises(Refused) as refused:
        freeze(session, rules(session, "paper"), known_by=LAST)
    reasons = refused.value.reasons
    assert "PICB: no prices in market data" in reasons
    assert any(r.startswith("GLD: its last close is") for r in reasons)
    assert session.query(Run).count() == 0


def test_a_runs_results_are_stored_once_and_never_changed(market, session):
    import pandas as pd

    from saa import pipeline, returns
    from saa.models import RunPortfolio

    add_paper(session, "someone")
    found = rules(session, "paper")
    run = freeze(session, found, known_by=LAST).run
    estimate = returns.ClassReturns("cash", "Cash", "BIL", {"yield": returns.Estimate(0.04, "invented")})
    portfolio = pipeline.Portfolio("equal_weight", "candidate", "heuristic", "invented", pd.Series({"BIL": 1.0}))
    result = pipeline.Result(run, found, [estimate], [portfolio])
    pipeline.store(session, result)
    session.commit()
    with pytest.raises(ValueError, match="already stored"):
        pipeline.store(session, result)
    stored = session.query(RunPortfolio).filter_by(run_id=run.id).one()
    stored.verdict = "changed"
    with pytest.raises(DBAPIError, match="never changed"):
        session.flush()
    session.rollback()


def test_a_prompt_only_gains_versions(session):
    from saa import prompts
    from saa.models import Prompt

    assert prompts.add(session, "zzagent", "First instructions.", "someone") == 1
    with pytest.raises(prompts.PromptError, match="already has this text"):
        prompts.add(session, "zzagent", "First instructions.", "someone")
    assert prompts.add(session, "zzagent", "Second instructions.", "someone") == 2
    assert prompts.get(session, "zzagent").version == 2 and prompts.get(session, "zzagent", 1).text == "First instructions."
    session.commit()
    found = session.get(Prompt, ("zzagent", 1))
    found.text = "rewritten"
    with pytest.raises(DBAPIError, match="a change is a new version"):
        session.flush()
    session.rollback()


def test_a_macro_reading_is_kept_whether_accepted_or_not(market, session):
    import json
    from types import SimpleNamespace

    from saa import frame, macro_agent, prompts
    from saa.models import AgentCall

    add_paper(session, "someone")
    prompts.add(session, "macro", "Invented instructions.", "someone")
    found = rules(session, "paper")
    run = freeze(session, found, known_by=LAST).run
    inputs = frame.load(session, run, found)
    sent = {}

    def reply(body):
        def create(**kwargs):
            sent.update(json.loads(kwargs["messages"][0]["content"]))
            return SimpleNamespace(
                content=[SimpleNamespace(type="text", text=json.dumps(body(sent)))],
                stop_reason="end_turn", model="claude-opus-5-5",
                usage=SimpleNamespace(input_tokens=900, output_tokens=200), _request_id="req_invented",
            )
        return SimpleNamespace(beta=SimpleNamespace(messages=SimpleNamespace(create=create)))

    def faithful(given):
        return {
            "regime": "expansion", "confidence": "low", "runner_up": None,
            "areas": {a: {"score": v["score"], "reading": "Invented."} for a, v in given["areas"].items()},
            "figures_relied_on": [], "narrative": "Invented, with no numbers.",
        }

    accepted = macro_agent.read(session, inputs, reply(faithful))
    assert accepted.accepted and accepted.answer["regime"] == "expansion"

    def unfaithful(given):
        body = faithful(given)
        body["narrative"] = "Growth will be 9.9% next year."
        return body

    refused = macro_agent.read(session, inputs, reply(unfaithful))
    session.commit()
    assert not refused.accepted and "says 9.9" in refused.call.problem
    calls = session.query(AgentCall).filter_by(run_id=run.id).order_by(AgentCall.called_at).all()
    assert [c.accepted for c in calls] == [True, False]
    assert calls[0].prompt_version == 1 and calls[0].request_id == "req_invented"
    assert set(json.loads(calls[0].sent)) == {"known_by", "areas", "facts"}


def test_publishing_keeps_one_row_a_day_and_the_view_reads_it(market, session):
    import json

    from saa import macro_scores, publish

    # A row an older version of the rules published: kept on file, not shown once a newer one exists.
    session.execute(text("insert into saa.macro_published (day, rules_version, scores, published_at) "
                         "values (:d, 1, '{}', now())"), {"d": LAST})
    publish.publish(session, LAST)
    row = publish.publish(session, LAST)  # again the same day: replaced, not added
    session.commit()
    rows = session.execute(text("select day, scores, rules_version from saa.macro_page")).all()
    assert [(r.day, r.rules_version) for r in rows] == [(LAST, macro_scores.RULES_VERSION)]
    scores = json.loads(rows[0].scores)
    assert scores["known_by"] == LAST.isoformat() and set(scores["areas"]) == {"growth", "inflation", "policy", "conditions"}
    assert scores["rules"]["version"] == macro_scores.RULES_VERSION and scores["rules"]["since"] == "2026-12-30"
    kept = session.execute(text("select rules_version from saa.macro_published order by rules_version")).scalars().all()
    assert kept == [1, macro_scores.RULES_VERSION]
    assert row.day == LAST
    session.execute(text("delete from saa.macro_published"))
    session.commit()
