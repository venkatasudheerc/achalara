"""Plaid's replies, read as the app's own rows.

Pure functions: no database, no network. What was learned comparing Plaid with
Vanguard (November 2026) is built in:

- Plaid dates a buy or sale by its settlement: it is moved back one weekday to
  the trade day. Reinvestments, assignments and expiries keep Plaid's date.
- Holdings come priced at the previous close although dated today; each one is
  valued at its security's own ``close_price`` instead, and the account's total
  moves by the same amount.
- The same amount moving in and out on one day between an account's cash and
  margin sides is a move within the account, not money in or out.
- Cash held in a settlement fund (a security of type ``cash``, or Vanguard's
  settlement fund by name: ``is_cash_holding``) is cash: buying or selling it is
  a sweep, not a trade. A money-market fund held as an investment is a holding,
  whatever Plaid's ``is_cash_equivalent`` says, and is traded like one. A margin account keeps more cash beside
  the fund (its credits and debits), so an account's cash is its total less
  every holding.
- Option contracts are holdings at the institution's own price; their trades
  often come with no security named.
- A cash management account (Plaid's depository, subtype "cash management", such
  as a brokerage's cash account) sends each movement twice: the money itself
  ("Funds Received", "Withdrawal") and its sweep to or from the partner bank
  holding it ("Sweep", "Sweep in", "Sweep out"), with interest followed by its
  "Reinvestment". The sweep and the reinvestment move money within the account,
  so they are set aside there (``is_bank_sweep``). Checking, savings and cards
  have never been seen to send such rows and are read as before.

Every row Plaid sent is also returned as a ``RawActivity`` with what was done
with it, so a rule can be changed and the rows read again without asking Plaid.
"""
from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Dict, List, Optional

from app.connectors.models import (
    ActivityBatch,
    NormalizedCashActivity,
    NormalizedPosition,
    NormalizedTrade,
    RawActivity,
    TradeAction,
    is_option_symbol,
)
from app.models.cash_activity import MARGIN_INTEREST
from app.utils.symbols import named_symbol
from app.services.corporate_actions import ASSIGNMENT_NOTE, EXPIRY_NOTE

SOURCE = "plaid"
ID_PREFIX = "plaid:"
SWEEP = "skipped:sweep"
_MULTIPLIER = Decimal(100)
SECURITY_TYPES = {
    "equity": "STOCK",
    "etf": "ETF",
    "mutual fund": "MUTUAL_FUND",
    "derivative": "OPTION",
    "fixed income": "OTHER",
}

# Plaid's investment transaction subtypes that are cash rows, and our type for
# each, with whether the money came from outside the account.
_CASH_SUBTYPES = {
    **{s: ("DIVIDEND", False) for s in (
        "dividend", "qualified dividend", "non-qualified dividend", "long-term capital gain",
        "short-term capital gain", "unqualified gain", "return of principal",
    )},
    **{s: ("INTEREST", False) for s in ("interest", "interest receivable")},
    **{s: ("FEE", False) for s in (
        "account fee", "fund fee", "legal fee", "management fee", "miscellaneous fee",
        "transfer fee", "trust fee",
    )},
    **{s: ("WITHHOLDING", False) for s in ("tax", "tax withheld", "non-resident tax")},
    "margin expense": (MARGIN_INTEREST, False),
    "deposit": ("CONTRIBUTION", True),
    "contribution": ("CONTRIBUTION", True),
    "withdrawal": ("WITHDRAWAL", True),
    "loan payment": ("WITHDRAWAL", True),
    "transfer": ("TRANSFER", True),
    "send": ("TRANSFER", True),
    "request": ("TRANSFER", True),
}
# Vanguard files some rows under a subtype that is not what they are (margin
# interest and tax withheld arrive as "miscellaneous fee", a fee credit as
# "interest"); its own name for the row, the one its activity report uses
# (``vanguard_report.CASH_KINDS``), says what it is.
_CASH_NAMES = {
    "Interest charge": MARGIN_INTEREST,
    "Withholding": "WITHHOLDING",
    "Fee": "FEE",
}
# What each cash subtype is for tax (``cash_activity.TAX_KINDS``), as Plaid
# says it. A subtype not listed keeps none, unless the row's type says it (below).
_TAX_SUBTYPES = {
    "dividend": "dividend_unsplit",
    "qualified dividend": "qualified",
    "non-qualified dividend": "ordinary",
    # Plaid does not say which; left for the custodian's 1099 to settle.
    "unqualified gain": "dividend_unsplit",
    "long-term capital gain": "cap_gain_lt",
    "short-term capital gain": "cap_gain_st",
    "return of principal": "return_of_capital",
    "interest": "interest",
    "interest receivable": "interest",
    "tax": "foreign_tax",
    "tax withheld": "foreign_tax",
    "non-resident tax": "foreign_tax",
    "margin expense": "margin_interest",
}


def tax_kind_of(subtype: str, cash_type: str) -> Optional[str]:
    """What a cash row is for tax, from Plaid's subtype and the type we read it
    as. The type wins where the row's own name corrected it (Vanguard sends
    margin interest and tax withheld as "miscellaneous fee")."""
    if cash_type == MARGIN_INTEREST:
        return "margin_interest"
    if cash_type == "WITHHOLDING":
        return "foreign_tax"
    if cash_type == "FEE":
        return None
    found = _TAX_SUBTYPES.get(subtype)
    if found is None and cash_type == "DIVIDEND":
        return "dividend_unsplit"
    if found is None and cash_type == "INTEREST":
        return "interest"
    return found


_REINVEST = ("reinvestment",)  # "dividend reinvestment", "interest reinvestment", …
_EVENTS = {"assignment": ASSIGNMENT_NOTE, "expire": EXPIRY_NOTE}


def previous_weekday(day: date) -> date:
    day -= timedelta(days=1)
    while day.weekday() >= 5:
        day -= timedelta(days=1)
    return day


def _at(day: date) -> datetime:
    return datetime(day.year, day.month, day.day, tzinfo=timezone.utc)


def _day(value) -> date:
    return date.fromisoformat(str(value)[:10])


def _money(value) -> Decimal:
    return Decimal(str(value or 0))


def is_cash_holding(security: Dict) -> bool:
    """Whether a held security is the account's cash: Plaid types most settlement
    funds ``cash``, but Vanguard's "CASH DEPOSIT (Settlement Fund)" arrives as a
    mutual fund with no ticker. Only that name is read as cash here, never a
    money-market fund an account holds as an investment."""
    if security.get("type") == "cash":
        return True
    return not security.get("ticker_symbol") and "settlement fund" in (security.get("name") or "").lower()


def security_type_of(security: Dict) -> str:
    """Our type for a security. One with no ticker that is held by name (a plan's
    target-date trust, a 529's portfolio) is a fund, whatever Plaid types it
    (it types such a trust ``equity``): a company's shares always have a ticker."""
    if (
        not security.get("ticker_symbol")
        and security.get("type") != "derivative"
        and security_symbol(security)
    ):
        return "MUTUAL_FUND"
    return SECURITY_TYPES.get(security.get("type") or "", "OTHER")


def security_symbol(security: Dict) -> Optional[str]:
    """What the app calls a security: its ticker, else (for a holding Plaid names
    but gives no ticker, such as a target-date trust) its name, marked as one
    (``utils.symbols.named_symbol``). Not for an option (``option_symbol``), cash,
    or a settlement fund, which is the account's cash and has no ticker."""
    ticker = security.get("ticker_symbol")
    if ticker:
        return ticker
    name = security.get("name") or ""
    if (
        not name
        or security.get("type") in ("derivative", "cash")
        or security.get("is_cash_equivalent")
        or "settlement fund" in name.lower()
    ):
        return None
    return named_symbol(name)


def option_symbol(security: Dict) -> Optional[str]:
    """An option's contract symbol (``ABC270115P00020000``), from Plaid's ticker
    where it is one already, else from its contract fields."""
    ticker = security.get("ticker_symbol") or ""
    if is_option_symbol(ticker):
        return ticker
    contract = security.get("option_contract") or {}
    if contract.get("underlying_security_ticker") and contract.get("expiration_date"):
        y, m, d = str(contract["expiration_date"])[:10].split("-")
        kind = str(contract.get("contract_type", "")).upper()[:1]
        strike = int(Decimal(str(contract.get("strike_price"))) * 1000)
        return f"{contract['underlying_security_ticker']}{y[2:]}{m}{d}{kind}{strike:08d}"
    return None


# ----------------------------------------------------------------------
# Investment transactions
# ----------------------------------------------------------------------


# A plan's purchase that brings its own money: a contribution, or a dividend paid
# and reinvested. Plaid sends it as one purchase row; it is stored as that row and
# a companion row for the money, under the purchase's id and one of these endings.
MONEY_IN = ":in"
INCOME = ":income"


def companions(source_id: str) -> List[str]:
    """The ids a purchase's companion money row can have."""
    return [source_id + MONEY_IN, source_id + INCOME]


def purchase_of(source_id: str) -> str:
    """The purchase a companion money row belongs to (itself for any other row)."""
    for ending in (MONEY_IN, INCOME):
        if source_id.endswith(ending):
            return source_id[: -len(ending)]
    return source_id


def read_investment_transactions(
    rows: List[Dict], securities: Dict[str, Dict], after: Optional[date] = None,
    plan: bool = False,
) -> ActivityBatch:
    """One account's investment transactions as trades and cash rows. Rows dated
    on or before ``after`` are left out (already on file from another source).

    In a plan (``plan``: a 401(k) or 529, which holds no cash), Plaid sends a
    contribution and a reinvested dividend as one purchase each. Each is read as
    the purchase and a companion money row (``MONEY_IN``: a contribution, money
    from outside; ``INCOME``: a dividend or interest), so its cash nets to nothing
    and the money is counted for what it is, as the custodian's own file does."""
    trades: List[NormalizedTrade] = []
    cash: List[NormalizedCashActivity] = []
    raw: List[RawActivity] = []
    skipped: Counter = Counter()

    for t in sorted(rows, key=lambda r: str(r.get("date"))):
        security = securities.get(t.get("security_id") or "", {})
        kind = (t.get("type") or "").lower()
        subtype = (t.get("subtype") or "").lower()
        name = t.get("name") or ""
        ticker = security_symbol(security)
        # The same test the holdings reader makes: a money-market fund held as an
        # investment (a 401(k)'s, typed a mutual fund) is a holding, so its buys and
        # sales are trades; only the account's own cash fund moves as a sweep.
        is_cash_security = is_cash_holding(security)
        holder = -_money(t.get("amount"))  # Plaid: positive is money out
        reinvest = any(word in subtype for word in _REINVEST) or name.startswith("Reinvestment")
        posted = _day(t.get("date"))
        day = previous_weekday(posted) if kind in ("buy", "sell") and not reinvest else posted
        if after is not None and day <= after:
            continue
        ext = ID_PREFIX + str(t["investment_transaction_id"])
        outcome, external, cash_amount = "skipped:unrecognized", False, Decimal(0)
        companion: Optional[RawActivity] = None

        if name.startswith(("Sweep in", "Sweep out")) or (
            kind in ("buy", "sell") and is_cash_security
        ):
            outcome = SWEEP
        elif kind in ("buy", "sell") or (kind == "transfer" and subtype in _EVENTS):
            option = security.get("type") == "derivative"
            symbol = option_symbol(security) if option else ticker
            quantity = abs(_money(t.get("quantity")))
            if not symbol or quantity == 0:
                # A trade we cannot name (Vanguard sends many options with no
                # symbol): set aside, but its cash moved, so the ledger keeps it.
                # A custodian's file that names it takes this back, whichever
                # arrives first (``connection_service.pair_unnamed``).
                outcome, cash_amount = "skipped:unreadable", holder
            else:
                if subtype in _EVENTS:
                    action = TradeAction.BUY if _money(t.get("quantity")) > 0 else TradeAction.SELL
                    price, fees = Decimal(0), Decimal(0)
                    notes = f"{_EVENTS[subtype]} {security.get('name', '')}".strip()
                else:
                    action = TradeAction.BUY if kind == "buy" else TradeAction.SELL
                    price = _money(t.get("price")) * (_MULTIPLIER if option else 1)
                    fees = _money(t.get("fees"))
                    notes = (
                        f"Dividend reinvestment: {security.get('name', '')}"
                        if reinvest
                        else security.get("name", "")
                    )
                trades.append(
                    NormalizedTrade(
                        external_id=ext, symbol=symbol, action=action, quantity=quantity,
                        price=price, executed_at=_at(day), commission=fees, source=SOURCE,
                        security_type=security_type_of(security),
                        notes=notes,
                    )
                )
                outcome, cash_amount = "trade", holder
                if plan and kind == "buy" and not option and (subtype == "contribution" or reinvest):
                    paid = -holder  # what came in and bought the shares
                    if subtype == "contribution":
                        ending, money_type, from_outside, money_symbol = MONEY_IN, "CONTRIBUTION", True, None
                    else:
                        ending = INCOME
                        money_type = "INTEREST" if "interest" in subtype else "DIVIDEND"
                        from_outside, money_symbol = False, symbol
                    cash.append(
                        NormalizedCashActivity(
                            external_id=ext + ending, type=money_type, amount=paid,
                            occurred_at=_at(day), symbol=money_symbol,
                            security_type=(
                                security_type_of(security)
                                if money_symbol else None
                            ),
                            source=SOURCE, notes=name,
                            tax_kind=None if from_outside else tax_kind_of(subtype, money_type),
                        )
                    )
                    companion = RawActivity(
                        source_id=ext + ending, type=f"PLAID {subtype} money".upper()[:50],
                        occurred_on=day, symbol=ticker, outcome="cash", cash_amount=paid,
                        is_external_flow=from_outside, payload=t,
                    )
        elif kind in ("cash", "fee", "transfer") and subtype in _CASH_SUBTYPES:
            cash_type, external = _CASH_SUBTYPES[subtype]
            if not external:
                cash_type = _CASH_NAMES.get(name.strip(), cash_type)
            if is_cash_security and cash_type in ("DIVIDEND", "INTEREST") and reinvest:
                outcome = SWEEP
            else:
                cash.append(
                    NormalizedCashActivity(
                        external_id=ext, type=cash_type, amount=holder, occurred_at=_at(day),
                        symbol=None if not ticker or ticker.startswith("CUR:") else ticker,
                        # So a dividend on shares not traded in the rows read
                        # still goes where those shares belong.
                        security_type=(
                            security_type_of(security)
                            if ticker and not ticker.startswith("CUR:")
                            else None
                        ),
                        source=SOURCE, notes=name,
                        tax_kind=None if external else tax_kind_of(subtype, cash_type),
                    )
                )
                outcome, cash_amount = "cash", holder

        if outcome.startswith("skipped"):
            skipped[outcome.split(":", 1)[1]] += 1
        raw.append(
            RawActivity(
                source_id=ext, type=f"PLAID {kind}/{subtype}".upper()[:50], occurred_on=day,
                symbol=ticker, outcome=outcome, cash_amount=cash_amount,
                is_external_flow=external, payload=t,
            )
        )
        if companion is not None:
            raw.append(companion)

    return _drop_internal_transfers(
        ActivityBatch(trades=trades, cash=cash, raw=raw, skipped=dict(skipped),
                      security_type_sources={})
    )


def _drop_internal_transfers(batch: ActivityBatch) -> ActivityBatch:
    """Same-day transfers of the same amount in and out are a move within the
    account: neither activity nor money in or out."""
    internal = set()
    transfers = [c for c in batch.cash if c.type == "TRANSFER"]
    for c in transfers:
        if c.external_id in internal or c.amount <= 0:
            continue
        twin = next(
            (o for o in transfers if o.external_id not in internal and o.external_id != c.external_id
             and o.occurred_at == c.occurred_at and o.amount == -c.amount),
            None,
        )
        if twin is not None:
            internal |= {c.external_id, twin.external_id}
    if not internal:
        return batch
    skipped = Counter(batch.skipped)
    skipped["internal transfer"] += len(internal)
    for r in batch.raw:
        if r.source_id in internal:
            r.outcome, r.cash_amount, r.is_external_flow = "skipped:internal transfer", Decimal(0), False
    return ActivityBatch(
        trades=batch.trades,
        cash=[c for c in batch.cash if c.external_id not in internal],
        raw=batch.raw,
        skipped=dict(skipped),
        security_type_sources={},
    )


# ----------------------------------------------------------------------
# Bank and card transactions
# ----------------------------------------------------------------------

# Plaid's subtype for an account whose rows include its sweeps.
CASH_MANAGEMENT = "cash management"
# A cash management account's row that moves money within the account: to or
# from the partner bank behind it, or interest put back there. Whole words only,
# so a merchant whose name starts with "Sweepstakes" is still a payment.
_BANK_SWEEP = re.compile(r"^(sweep( in| out)?|reinvestment)\b", re.IGNORECASE)


# Workplace and college plans as Plaid names them: their holdings are priced a
# day behind and can come with a balance a day ahead. Only the kinds seen so far.
PLAN_SUBTYPES = ("401k", "529")


def is_plan(subtype: Optional[str]) -> bool:
    """Whether Plaid's subtype is a plan read as one day's holdings (``read_holdings``)."""
    return (subtype or "").strip().lower() in PLAN_SUBTYPES


def is_cash_management(subtype: Optional[str]) -> bool:
    """Whether Plaid's subtype is one whose rows carry its sweeps."""
    return (subtype or "").strip().lower() == CASH_MANAGEMENT


def is_bank_sweep(row: Dict) -> bool:
    """Whether a cash management account's row is a move within the account,
    not money in or out. Asked only of such an account."""
    return bool(_BANK_SWEEP.match(str(row.get("name") or "").strip()))


def read_bank_transactions(
    rows: List[Dict], after: Optional[date] = None, cash_management: bool = False
) -> ActivityBatch:
    """A bank or card account's transactions as money movements. Pending ones
    are left for when they post. Interest and bank fees are their own types. In a
    cash management account (``cash_management``), its sweeps are set aside."""
    cash: List[NormalizedCashActivity] = []
    raw: List[RawActivity] = []
    skipped: Counter = Counter()
    for t in sorted(rows, key=lambda r: str(r.get("date"))):
        if t.get("pending"):
            skipped["pending"] += 1
            continue
        day = _day(t.get("date"))
        if after is not None and day <= after:
            continue
        holder = -_money(t.get("amount"))
        category = t.get("personal_finance_category") or {}
        detailed = str(category.get("detailed") or "").upper()
        primary = str(category.get("primary") or "").upper()
        ext = ID_PREFIX + str(t["transaction_id"])
        if cash_management and is_bank_sweep(t):
            # Kept as it came, with no cash: the money it moved stayed in the account.
            skipped["sweep"] += 1
            raw.append(
                RawActivity(
                    source_id=ext, type=f"PLAID BANK {primary or 'OTHER'}"[:50], occurred_on=day,
                    outcome=SWEEP, cash_amount=Decimal(0), is_external_flow=False, payload=t,
                )
            )
            continue
        if detailed.startswith("INCOME_INTEREST"):
            kind, external = "INTEREST", False
        elif primary == "BANK_FEES":
            kind, external = "FEE", False
        else:
            kind, external = ("CONTRIBUTION" if holder > 0 else "WITHDRAWAL"), True
        description = t.get("merchant_name") or t.get("name") or ""
        cash.append(
            NormalizedCashActivity(
                external_id=ext, type=kind, amount=holder, occurred_at=_at(day),
                source=SOURCE, notes=description,
                tax_kind="interest" if kind == "INTEREST" else None,
            )
        )
        raw.append(
            RawActivity(
                source_id=ext, type=f"PLAID BANK {primary or 'OTHER'}"[:50], occurred_on=day,
                outcome="cash", cash_amount=holder, is_external_flow=external, payload=t,
            )
        )
    return ActivityBatch(trades=[], cash=cash, raw=raw, skipped=dict(skipped),
                         security_type_sources={})


@dataclass
class PendingRow:
    """A bank or card transaction not posted yet, as the holder sees it."""

    transaction_id: str
    day: date
    amount: Decimal  # money arriving is positive
    description: str


def read_pending(rows: List[Dict], cash_management: bool = False) -> List[PendingRow]:
    """The pending rows among ``rows``: shown beside the record, never part of it.
    A cash management account's sweep is not money in or out, pending or not."""
    return [
        PendingRow(
            transaction_id=str(t["transaction_id"]),
            day=_day(t.get("date")),
            amount=-_money(t.get("amount")),
            description=str(t.get("merchant_name") or t.get("name") or "")[:255],
        )
        for t in rows
        if t.get("pending") and t.get("transaction_id")
        and not (cash_management and is_bank_sweep(t))
    ]


def read_available(account: Dict) -> Optional[Decimal]:
    """What can be spent now (posted balance with what is pending), when sent."""
    available = (account.get("balances") or {}).get("available")
    return None if available is None else _money(available)


# ----------------------------------------------------------------------
# Holdings and balances
# ----------------------------------------------------------------------


@dataclass
class DayFigures:
    """One account's day as the institution reports it, ready to record."""

    day: Optional[date]
    positions: List[NormalizedPosition] = field(default_factory=list)
    cash: Decimal = Decimal(0)
    total: Decimal = Decimal(0)
    # A plan's balance where it differs from its holdings (Plaid sent it newer):
    # kept beside the day, never part of it. None for any other account.
    latest: Optional[Decimal] = None


def read_holdings(account: Dict, holdings: List[Dict], securities: Dict[str, Dict]) -> DayFigures:
    """An investment account's holdings, cash and total.

    Shares and funds are valued at their security's own close, and the total moves
    by the same amount. An option contract is listed at the institution's own price
    and value, the figures its statement shows (Plaid's ``close_price`` for a
    contract can be days old or missing): quantity in contracts, negative when
    written, price per contract. Its cost is the premium, paid or received.

    Cash is the total less every holding listed: the settlement fund and whatever
    the institution keeps beside it. A margin account keeps its credits and
    debits there (premiums from written options, say; negative when borrowed),
    and the transactions move that cash too.

    A workplace or college plan (``is_plan``) is read as a picture of one day:
    each holding at the institution's own price, the day those prices are dated,
    and a total of the holdings and any cash holding. Its balance is not used:
    Plaid can send a plan's balance a day newer than its holdings, and the
    difference, read as cash, was a contribution and a day's price move that
    no plan holds as cash.
    """
    held = [h for h in holdings if h.get("account_id") == account["account_id"]]
    if is_plan(account.get("subtype")):
        figures = _plan_day(held, securities)
        current = (account.get("balances") or {}).get("current")
        if current is not None and abs(_money(current) - figures.total) >= Decimal("0.01"):
            figures.latest = _money(current)
        return figures
    positions: List[NormalizedPosition] = []
    days: List[date] = []
    moved = Decimal(0)
    listed = Decimal(0)
    for h in held:
        security = securities.get(h["security_id"], {})
        if is_cash_holding(security):
            continue
        quantity = _money(h.get("quantity"))
        price = _money(h.get("institution_price"))
        value = _money(h.get("institution_value"))
        option = security.get("type") == "derivative"
        listed += value
        close = security.get("close_price")
        if not option and close is not None and security.get("close_price_as_of"):
            per_unit = value / (quantity * price) if quantity and price else Decimal(1)
            moved += (quantity * _money(close) * per_unit).quantize(Decimal("0.01")) - value
            price = _money(close)
            days.append(_day(security["close_price_as_of"]))
        symbol = option_symbol(security) if option else security_symbol(security)
        if not symbol or not quantity:
            continue  # not listed, but its value is a security's, never cash
        # The cost per unit held; a written contract's is the premium received.
        cost = _money(h.get("cost_basis")) / abs(quantity) if h.get("cost_basis") is not None else Decimal(0)
        positions.append(
            NormalizedPosition(
                symbol=symbol, quantity=quantity, avg_cost=cost,
                market_price=price * _MULTIPLIER if option else price,
                security_type=security_type_of(security),
            )
        )
    total = _money((account.get("balances") or {}).get("current")) + moved
    cash = total - listed - moved
    return DayFigures(day=max(days) if days else None, positions=positions, cash=cash, total=total)


def _plan_day(held: List[Dict], securities: Dict[str, Dict]) -> DayFigures:
    """A plan's holdings as the institution priced them, on the day it priced them."""
    positions: List[NormalizedPosition] = []
    days: List[date] = []
    cash = Decimal(0)
    listed = Decimal(0)
    for h in held:
        security = securities.get(h["security_id"], {})
        value = _money(h.get("institution_value"))
        if h.get("institution_price_as_of"):
            days.append(_day(h["institution_price_as_of"]))
        if is_cash_holding(security):
            cash += value
            continue
        listed += value
        quantity = _money(h.get("quantity"))
        option = security.get("type") == "derivative"
        symbol = option_symbol(security) if option else security_symbol(security)
        if not symbol or not quantity:
            continue  # not listed, but its value is a security's, never cash
        cost = _money(h.get("cost_basis")) / abs(quantity) if h.get("cost_basis") is not None else Decimal(0)
        price = _money(h.get("institution_price"))
        positions.append(
            NormalizedPosition(
                symbol=symbol, quantity=quantity, avg_cost=cost,
                market_price=price * _MULTIPLIER if option else price,
                security_type=security_type_of(security),
            )
        )
    return DayFigures(day=max(days) if days else None, positions=positions, cash=cash, total=listed + cash)


def read_balance(account: Dict, owed: bool) -> DayFigures:
    """A bank, card or loan account's balance as its day's figures. What is owed
    (a card's or loan's balance) is stored as a negative value."""
    current = _money((account.get("balances") or {}).get("current"))
    value = -current if owed else current
    return DayFigures(day=None, positions=[], cash=value, total=value)
