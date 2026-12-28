"""Policies and their versions: adding one, and reading one.

A version is never changed once stored (the database refuses it); a change of
rules is a new version, approved by a named person. Version 1 of the policy
``paper`` is the one in the paper the engine follows: Ang, Azimbayev and Kim,
"The Self-Driving Portfolio", Financial Analysts Journal, 2026.
"""
from dataclasses import dataclass
from decimal import Decimal
from typing import List, Optional, Sequence, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from saa.models import Policy, PolicyAsset, PolicyBenchmark, PolicyLimit, PolicyVersion

PAPER = "paper"
PAPER_NAME = "The paper's policy (Ang, Azimbayev and Kim, 2026)"

# (code, name, group, fund)
PAPER_ASSETS: List[Tuple[str, str, str, str]] = [
    ("us_large_cap", "US large cap", "equity", "SPY"),
    ("us_small_cap", "US small cap", "equity", "IWM"),
    ("us_value", "US value", "equity", "IWD"),
    ("us_growth", "US growth", "equity", "IWF"),
    ("intl_developed", "International developed", "equity", "EFA"),
    ("emerging_markets", "Emerging markets", "equity", "EEM"),
    ("short_treasuries", "Short-term Treasuries", "fixed_income", "SHY"),
    ("intermediate_treasuries", "Intermediate Treasuries", "fixed_income", "IEF"),
    ("long_treasuries", "Long-term Treasuries", "fixed_income", "TLT"),
    ("ig_corporates", "Investment-grade corporates", "fixed_income", "LQD"),
    ("hy_corporates", "High-yield corporates", "fixed_income", "HYG"),
    ("intl_sovereigns", "International sovereign bonds", "fixed_income", "BWX"),
    ("intl_corporates", "International corporates", "fixed_income", "PICB"),
    ("em_debt", "USD emerging-market debt", "fixed_income", "EMB"),
    ("reits", "REITs", "other", "VNQ"),
    ("gold", "Gold", "other", "GLD"),
    ("commodities", "Commodities", "other", "DBC"),
    ("cash", "Cash", "other", "BIL"),
]

PAPER_BENCHMARK: List[Tuple[str, Decimal]] = [("SPY", Decimal("0.6")), ("AGG", Decimal("0.4"))]

# (code, hard, low, high, description); returns and risk are a year's, 0.06 is 6%.
PAPER_LIMITS: List[Tuple[str, bool, Optional[Decimal], Optional[Decimal], str]] = [
    ("universe", True, None, None, "Only the asset classes listed, each through its fund"),
    ("long_only", True, Decimal("0"), Decimal("1"), "Each weight from 0% to 100%, adding to 100%"),
    ("tracking_error", True, None, Decimal("0.06"), "Expected tracking error against the benchmark at most 6% a year"),
    ("real_return", False, Decimal("0.03"), Decimal("0.04"), "Expected return of inflation plus 3% to 4% a year"),
    ("volatility", False, Decimal("0.08"), Decimal("0.12"), "Expected volatility of 8% to 12% a year"),
    ("max_drawdown", False, Decimal("-0.25"), None, "A worst fall from a high of no more than 25%"),
]


class PolicyError(ValueError):
    """A version that cannot be stored, said plainly."""


@dataclass
class Rules:
    """One version of a policy, as the engine reads it."""

    policy_id: str
    version: int
    approved_by: str
    assets: List[PolicyAsset]
    benchmark: List[PolicyBenchmark]
    limits: List[PolicyLimit]

    @property
    def symbols(self) -> List[str]:
        """Every fund the version needs: the universe's and the benchmark's."""
        out = [a.symbol for a in self.assets]
        return out + [b.symbol for b in self.benchmark if b.symbol not in out]


def add_version(
    db: Session,
    policy_id: str,
    name: str,
    approved_by: str,
    assets: Sequence[Tuple[str, str, str, str]],
    benchmark: Sequence[Tuple[str, Decimal]],
    limits: Sequence[Tuple[str, bool, Optional[Decimal], Optional[Decimal], str]],
    note: Optional[str] = None,
) -> int:
    """Store a new version of a policy (made the first time); its number."""
    if not approved_by.strip():
        raise PolicyError("A version needs the name of the person who approved it")
    if not assets:
        raise PolicyError("A version needs at least one asset class")
    if len({a[0] for a in assets}) != len(assets) or len({a[3] for a in assets}) != len(assets):
        raise PolicyError("Each asset class and each fund may appear once")
    if sum((w for _, w in benchmark), Decimal(0)) != Decimal(1):
        raise PolicyError("The benchmark's weights must add up to 100%")
    for code, _, low, high, _ in limits:
        if low is not None and high is not None and low > high:
            raise PolicyError(f"Limit {code}: its floor is above its ceiling")
    if db.get(Policy, policy_id) is None:
        db.add(Policy(id=policy_id, name=name))
        db.flush()
    latest = db.query(func.max(PolicyVersion.version)).filter(PolicyVersion.policy_id == policy_id).scalar()
    version = (latest or 0) + 1
    db.add(PolicyVersion(policy_id=policy_id, version=version, approved_by=approved_by.strip(), note=note))
    db.flush()
    for code, asset_name, group, symbol in assets:
        db.add(PolicyAsset(policy_id=policy_id, version=version, code=code, name=asset_name, group=group, symbol=symbol))
    for symbol, weight in benchmark:
        db.add(PolicyBenchmark(policy_id=policy_id, version=version, symbol=symbol, weight=weight))
    for code, hard, low, high, description in limits:
        db.add(
            PolicyLimit(
                policy_id=policy_id, version=version, code=code, hard=hard, low=low, high=high, description=description
            )
        )
    db.flush()
    return version


def add_paper(db: Session, approved_by: str) -> int:
    """Store the paper's policy as a new version of ``paper`` (version 1 the first time)."""
    return add_version(
        db,
        PAPER,
        PAPER_NAME,
        approved_by,
        PAPER_ASSETS,
        PAPER_BENCHMARK,
        PAPER_LIMITS,
        note="The policy of the paper the engine follows; a starting point, not the household's own.",
    )


def rules(db: Session, policy_id: str, version: Optional[int] = None) -> Rules:
    """A version of a policy (the latest when none is named)."""
    if version is None:
        version = db.query(func.max(PolicyVersion.version)).filter(PolicyVersion.policy_id == policy_id).scalar()
    found = db.get(PolicyVersion, (policy_id, version)) if version else None
    if found is None:
        raise PolicyError(f"No policy {policy_id!r}" + (f" version {version}" if version else ""))

    def of(model):
        return (
            db.query(model)
            .filter(model.policy_id == policy_id, model.version == version)
            .order_by(*model.__table__.primary_key.columns)
            .all()
        )

    return Rules(policy_id, version, found.approved_by, of(PolicyAsset), of(PolicyBenchmark), of(PolicyLimit))


def _pct(value: Optional[Decimal]) -> str:
    return "" if value is None else f"{float(value):.0%}"


def describe(found: Rules) -> List[str]:
    """A version in plain lines, for the command line."""
    lines = [f"Policy {found.policy_id}, version {found.version}, approved by {found.approved_by}."]
    lines.append("May hold: " + ", ".join(f"{a.name} ({a.symbol})" for a in found.assets) + ".")
    lines.append("Benchmark: " + " and ".join(f"{_pct(b.weight)} {b.symbol}" for b in found.benchmark) + ".")
    for limit in found.limits:
        kind = "hard" if limit.hard else "soft"
        lines.append(f"  {kind:4}  {limit.code}: {limit.description}")
    return lines
