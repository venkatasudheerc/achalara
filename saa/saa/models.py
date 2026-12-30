"""The engine's tables, all in the ``saa`` schema.

A policy is the rulebook a person gives the engine: what it may hold, what it aims
for, and how far it may stray from its benchmark. Each version is kept, approved
by a named person, and never changed (a trigger refuses it: see the migration);
a run names the version it follows. Nothing here names a client or an account.

A run freezes its inputs: the daily returns of every fund in its policy's universe
and the macro values as they were known on its day. Webull rewrites past adjusted
prices, so without this copy an old run could not be checked. Frozen rows are
never changed either.
"""
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Column,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Integer,
    Numeric,
    String,
    Text,
)

from saa.base import SCHEMA, SaaModel


def _uuid() -> str:
    return str(uuid.uuid4())


def _now() -> datetime:
    return datetime.now(timezone.utc)


class Policy(SaaModel):
    """A goal the engine allocates for (the household's retirement money, say)."""

    __tablename__ = "policy"

    id = Column(String(40), primary_key=True)  # a short name: paper, retirement, …
    name = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class PolicyVersion(SaaModel):
    """One version of a policy's rules, as a person approved it."""

    __tablename__ = "policy_version"

    policy_id = Column(String(40), ForeignKey(f"{SCHEMA}.policy.id"), primary_key=True)
    version = Column(Integer, primary_key=True)
    approved_by = Column(String(200), nullable=False)
    approved_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    note = Column(Text)


class PolicyAsset(SaaModel):
    """An asset class the version may hold, and the fund that stands for it."""

    __tablename__ = "policy_asset"
    __table_args__ = (
        ForeignKeyConstraint(
            ["policy_id", "version"],
            [f"{SCHEMA}.policy_version.policy_id", f"{SCHEMA}.policy_version.version"],
        ),
    )

    policy_id = Column(String(40), primary_key=True)
    version = Column(Integer, primary_key=True)
    code = Column(String(40), primary_key=True)  # us_large_cap, …
    name = Column(String(100), nullable=False)
    group = Column(String(20), nullable=False)  # equity | fixed_income | other
    symbol = Column(String(30), nullable=False)  # as md.security_list spells it


class PolicyBenchmark(SaaModel):
    """The version's benchmark, as funds and weights (60/40 is SPY and AGG)."""

    __tablename__ = "policy_benchmark"
    __table_args__ = (
        ForeignKeyConstraint(
            ["policy_id", "version"],
            [f"{SCHEMA}.policy_version.policy_id", f"{SCHEMA}.policy_version.version"],
        ),
    )

    policy_id = Column(String(40), primary_key=True)
    version = Column(Integer, primary_key=True)
    symbol = Column(String(30), primary_key=True)
    weight = Column(Numeric(8, 6), nullable=False)


class PolicyLimit(SaaModel):
    """One of the version's limits. A hard limit is never broken: a portfolio that
    breaks one is refused. A soft one may be missed only with a written reason."""

    __tablename__ = "policy_limit"
    __table_args__ = (
        ForeignKeyConstraint(
            ["policy_id", "version"],
            [f"{SCHEMA}.policy_version.policy_id", f"{SCHEMA}.policy_version.version"],
        ),
    )

    policy_id = Column(String(40), primary_key=True)
    version = Column(Integer, primary_key=True)
    code = Column(String(40), primary_key=True)  # real_return, volatility, …
    hard = Column(Boolean, nullable=False)
    low = Column(Numeric(10, 6))  # empty: no floor
    high = Column(Numeric(10, 6))  # empty: no ceiling
    description = Column(String(300), nullable=False)


class Run(SaaModel):
    """One run of the engine: its policy version, its day, and its frozen inputs."""

    __tablename__ = "run"
    __table_args__ = (
        ForeignKeyConstraint(
            ["policy_id", "version"],
            [f"{SCHEMA}.policy_version.policy_id", f"{SCHEMA}.policy_version.version"],
        ),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    policy_id = Column(String(40), nullable=False)
    version = Column(Integer, nullable=False)
    as_of = Column(Date, nullable=False)  # the last day whose prices it uses
    # What was known: macro values published by this day (the day of the freeze, unless a
    # run for an earlier day asks for that day, so nothing published after it gets in).
    known_by = Column(Date, nullable=False)
    frozen_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    # A digest of every frozen row, so a later check can tell whether the inputs
    # would come out the same today.
    digest = Column(String(64), nullable=False)
    note = Column(Text)


class RunReturn(SaaModel):
    """A fund's daily total return as a run froze it (from md.security_close)."""

    __tablename__ = "run_return"

    run_id = Column(String(36), ForeignKey(f"{SCHEMA}.run.id", ondelete="CASCADE"), primary_key=True)
    symbol = Column(String(30), primary_key=True)
    day = Column(Date, primary_key=True)
    ret = Column(Numeric(16, 10), nullable=False)  # 0.01 is 1%
    source = Column(String(20), nullable=False)  # webull | yahoo


class RunMacro(SaaModel):
    """A macro value as it was known on the run's day (from md.macro_value)."""

    __tablename__ = "run_macro"

    run_id = Column(String(36), ForeignKey(f"{SCHEMA}.run.id", ondelete="CASCADE"), primary_key=True)
    code = Column(String(60), primary_key=True)
    observed = Column(Date, primary_key=True)
    value = Column(Numeric(20, 6), nullable=False)
    known_from = Column(Date, nullable=False)


class RunEstimate(SaaModel):
    """A class's expected return by one method, as a run worked it out (or none, and why)."""

    __tablename__ = "run_estimate"

    run_id = Column(String(36), ForeignKey(f"{SCHEMA}.run.id", ondelete="CASCADE"), primary_key=True)
    symbol = Column(String(30), primary_key=True)
    method = Column(String(40), primary_key=True)  # one of returns.METHODS, or blend
    value = Column(Numeric(12, 8))  # a year; empty where the method had no input
    why = Column(String(500), nullable=False)


class RunPortfolio(SaaModel):
    """A candidate or an ensemble a run worked out, with its figures and verdict."""

    __tablename__ = "run_portfolio"

    run_id = Column(String(36), ForeignKey(f"{SCHEMA}.run.id", ondelete="CASCADE"), primary_key=True)
    name = Column(String(40), primary_key=True)
    kind = Column(String(20), nullable=False)  # candidate | ensemble
    group = Column(String(30), nullable=False)
    does = Column(String(300), nullable=False)
    why_not = Column(String(300))  # set when it could not be made
    expected_return = Column(Numeric(12, 8))
    expected_volatility = Column(Numeric(12, 8))
    tracking_error = Column(Numeric(12, 8))
    max_drawdown = Column(Numeric(12, 8))  # over the months on file
    stress_fall = Column(Numeric(12, 8))  # the 2008 test's (stress.py)
    stress_note = Column(String(300))  # which funds' weights were spread, and for how long
    refused = Column(Boolean)  # broke a hard limit
    verdict = Column(String(300))


class RunWeight(SaaModel):
    """One fund's weight in a run's candidate or ensemble."""

    __tablename__ = "run_weight"
    __table_args__ = (
        ForeignKeyConstraint(
            ["run_id", "name"], [f"{SCHEMA}.run_portfolio.run_id", f"{SCHEMA}.run_portfolio.name"], ondelete="CASCADE"
        ),
    )

    run_id = Column(String(36), primary_key=True)
    name = Column(String(40), primary_key=True)
    symbol = Column(String(30), primary_key=True)
    weight = Column(Numeric(12, 10), nullable=False)


class Prompt(SaaModel):
    """An agent's instructions, kept here rather than in the repository (the owner's
    choice while it is public). A version is never changed or removed: a change is a
    new version, approved by a named person, and each call names the version it used."""

    __tablename__ = "prompt"

    name = Column(String(40), primary_key=True)  # macro, …
    version = Column(Integer, primary_key=True)
    text = Column(Text, nullable=False)
    approved_by = Column(String(200), nullable=False)
    created_at = Column(DateTime(timezone=True), nullable=False, default=_now)
    note = Column(Text)


class AgentCall(SaaModel):
    """One call to Claude for a run: what was sent, what came back, and whether code
    accepted it. Never changed afterwards."""

    __tablename__ = "agent_call"
    __table_args__ = (
        ForeignKeyConstraint(["prompt_name", "prompt_version"], [f"{SCHEMA}.prompt.name", f"{SCHEMA}.prompt.version"]),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    run_id = Column(String(36), ForeignKey(f"{SCHEMA}.run.id", ondelete="CASCADE"), nullable=False)
    agent = Column(String(40), nullable=False)  # macro
    prompt_name = Column(String(40), nullable=False)
    prompt_version = Column(Integer, nullable=False)
    model_asked = Column(String(60), nullable=False)
    model_served = Column(String(60))  # differs when a fallback answered
    effort = Column(String(10), nullable=False)
    sent = Column(Text, nullable=False)  # the figures given, as JSON
    answer = Column(Text)  # the reply's text as it came
    stop_reason = Column(String(30))
    input_tokens = Column(Integer)
    output_tokens = Column(Integer)
    request_id = Column(String(80))
    accepted = Column(Boolean, nullable=False)  # code checked the answer against what it was given
    problem = Column(Text)  # why not accepted
    called_at = Column(DateTime(timezone=True), nullable=False, default=_now)


class MacroPublished(SaaModel):
    """The engine's macro scores for one day, as known that day, published for
    Achalara's Research page (through the view saa.macro_page, which shows the latest
    rules version). One row a day for each version of the rules: publishing again the
    same day under the same version replaces it, and an older version's rows are kept."""

    __tablename__ = "macro_published"

    day = Column(Date, primary_key=True)
    rules_version = Column(Integer, primary_key=True, default=1)
    scores = Column(Text, nullable=False)  # macro_scores.Scores.as_dict(), as JSON
    published_at = Column(DateTime(timezone=True), nullable=False, default=_now)
