"""Vanguard's activity report: history from the custodian's own file.

A feed reaches back only so far, and an account's earlier history comes from
the owner's files. Vanguard's own
"custom activity report" (Excel) lists every trade and cash movement with its
trade date. This reads that file, finds the rows we do not already hold, and
adds only those, through the same routing and ingestion as a sync.

What counts as already held is decided on the economics, not on ids, since the
two sources share none: same side, same quantity, same price (to the cent per
share), on the same day and symbol; failing that, within two weekdays and under
any symbol, because the feed dates an option's expiry or assignment, and the
shares it delivered, on the next trading day (two weekdays on when a market
holiday falls between), and spells some symbols differently (a delisted stock by
its name, a renamed one by its new ticker). Cash rows match on amount within
three days.

Each added row is also kept in ``brokerage_activities`` with the cash it moved,
so the cash ledger's past balances include it. Those rows are marked
``vanguard:`` and are never handed to the feed's parser on a re-derive.
"""
from __future__ import annotations

import hashlib
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from sqlalchemy import func
from sqlalchemy.orm import Session

from app.connectors.models import (
    REPORT_ID_PREFIX,
    ActivityBatch,
    NormalizedCashActivity,
    NormalizedTrade,
    RawActivity,
    TradeAction,
    is_option_symbol,
)
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity

from app.models.cash_activity import MARGIN_INTEREST, CashActivity
from app.models.sleeve import Sleeve
from app.models.trade import Trade
from app.models.perf import CorporateAction
from app.connectors.plaid_reader import ID_PREFIX as PLAID_PREFIX, is_plan
from app.services.corporate_actions import ASSIGNMENT_NOTE, EXPIRY_NOTE, MERGER_NOTE, renames, split_on_file
from app.services.twin_match import read_as, sum_to
from app.services.opening_position import NOT_OPENING
from app.utils.symbols import app_symbol

SOURCE = "vanguard"
ID_PREFIX = REPORT_ID_PREFIX
_OPTION_MULTIPLIER = Decimal(100)
# A price on file and in the report are the same trade within a cent a share,
# or 0.05% of the price for the odd fraction (dividend reinvestments).
_CENT = Decimal("0.011")
_PRICE_SHARE = Decimal("0.0005")
_QUANTITY = Decimal("0.0001")
_CASH_DAYS = 3
# The next trading day, counting a market holiday between as a weekday.
_LOOSE_WEEKDAYS = 2

TRADE_KINDS = {
    "Buy": TradeAction.BUY,
    "Sell": TradeAction.SELL,
    "Buy to cover": TradeAction.BUY,
    "Sell short": TradeAction.SELL,
    "Buy to open": TradeAction.BUY,
    "Sell to open": TradeAction.SELL,
    "Buy to close": TradeAction.BUY,
    "Sell to close": TradeAction.SELL,
}
OPTION_EVENTS = {"Assignment": ASSIGNMENT_NOTE, "Expired": EXPIRY_NOTE}
# Cash rows: our type, and whether the money came from outside the account. A
# fund's capital-gain distribution is paid as a dividend is and counts as one in
# returns; its ``tax_kind`` (``tax_kind_of``) keeps it apart for tax.
CASH_KINDS = {
    "Dividend": ("DIVIDEND", False),
    "Capital gain (LT)": ("DIVIDEND", False),
    "Capital gain (ST)": ("DIVIDEND", False),
    "Return of capital": ("DIVIDEND", False),
    "Withholding": ("WITHHOLDING", False),
    "Fee": ("FEE", False),
    "Interest charge": (MARGIN_INTEREST, False),
    "Income": ("INTEREST", False),
    "Interest": ("INTEREST", False),
    "Corp Action (Cash in Lieu)": ("OTHER", False),
    "Funds Received": ("CONTRIBUTION", True),
    "Withdrawal": ("WITHDRAWAL", True),
    "Transfer (incoming)": ("TRANSFER", True),
    "Transfer (Outgoing)": ("TRANSFER", True),
}
# A split: the shares it added (``corporate_actions.record_splits`` works out the
# ratio from what was held just before). A merger: shares taken for cash, or
# exchanged for other shares, read as trades as the brokerage feed's were.
SPLIT = "Stock split"
MERGER = "Corp Action (Merger)"
REINVESTMENT = "Reinvestment"
# Cash moving between the account and its settlement fund: cash either way.
SWEEPS = {"Sweep in", "Sweep out"}
_TRANSFERS = {"Transfer (incoming)", "Transfer (Outgoing)"}
# A row this cannot read is kept as it came, with the cash it moved, counted as
# money in or out (never a gain, a loss or a trade), and listed for a person.
NEEDS_A_LOOK = "skipped:needs a look"
# The same, where a feed's row on file already moved its cash: kept with none.
NEEDS_A_LOOK_ON_FILE = "skipped:needs a look, on file"


def kind_key(text: str) -> str:
    """A row type as compared: Vanguard writes "Transfer (Outgoing)" and
    "Transfer (outgoing)" for the same thing, so case and spacing do not count."""
    return " ".join(str(text or "").split()).casefold()


_TRADE_KINDS = {kind_key(k): v for k, v in TRADE_KINDS.items()}
_OPTION_EVENTS = {kind_key(k): v for k, v in OPTION_EVENTS.items()}
_CASH_KINDS = {kind_key(k): v for k, v in CASH_KINDS.items()}
_SWEEPS = {kind_key(k) for k in SWEEPS}
_TRANSFER_KEYS = {kind_key(k) for k in _TRANSFERS}
_SPLIT, _MERGER, _REINVESTMENT = kind_key(SPLIT), kind_key(MERGER), kind_key(REINVESTMENT)

# What each cash row is for tax, as the file names it (``cash_activities.tax_kind``).
_TAX_KINDS = {
    "dividend": "dividend_unsplit",
    "capital gain (lt)": "cap_gain_lt",
    "capital gain (st)": "cap_gain_st",
    "return of capital": "return_of_capital",
    # Vanguard's "Income" is what its 1099-MISC reports as other income.
    "income": "other_income",
    "interest": "interest",
    "interest charge": "margin_interest",
    "withholding": "foreign_tax",
}


def cash_kind(kind: str) -> Optional[Tuple[str, bool]]:
    """Our cash type for a row type, and whether its money came from outside;
    None when it is not a cash row this reads. A dividend the file marks
    qualified or ordinary ("Dividend (qualified)"), or a payment in lieu of one,
    is a dividend."""
    key = kind_key(kind)
    if key in _CASH_KINDS:
        return _CASH_KINDS[key]
    if key.startswith("dividend (") or "in lieu of dividend" in key or key.startswith("payment in lieu"):
        return ("DIVIDEND", False)
    return None


def tax_kind_of(kind: str) -> Optional[str]:
    """What a cash row of this type is for tax, as the file says, or None."""
    key = kind_key(kind)
    if "in lieu of dividend" in key or key.startswith("payment in lieu"):
        return "in_lieu"
    if key.startswith("dividend ("):
        words = key[len("dividend ("):].rstrip(")")
        if "non" in words or "ordinary" in words:
            return "ordinary"
        if "qualified" in words:
            return "qualified"
        return "dividend_unsplit"
    return _TAX_KINDS.get(key)


class ReportError(ValueError):
    """The file is not a Vanguard activity report this can read."""


@dataclass
class ReportRow:
    """One line of the report, as Vanguard wrote it."""

    line: int
    traded: date
    settled: Optional[date]
    symbol: str
    name: str
    kind: str
    account_type: str
    quantity: Optional[Decimal]
    price: Optional[Decimal]
    fees: Decimal
    amount: Optional[Decimal]
    # Our id for the row (``read_rows`` sets it): its content and its place
    # among identical rows on the day.
    external_id: str = ""

    @property
    def key(self) -> str:
        """The row's type as compared (``kind_key``)."""
        return kind_key(self.kind)

    def as_dict(self) -> Dict:
        return {
            "line": self.line,
            "trade_date": self.traded.isoformat(),
            "settlement_date": self.settled.isoformat() if self.settled else None,
            "symbol": self.symbol,
            "name": self.name,
            "type": self.kind,
            "account_type": self.account_type,
            "quantity": str(self.quantity) if self.quantity is not None else None,
            "price": str(self.price) if self.price is not None else None,
            "fees": str(self.fees),
            "amount": str(self.amount) if self.amount is not None else None,
        }


@dataclass
class Plan:
    """What an import would do: rows to add, rows already held, rows set aside."""

    rows: int = 0
    first: Optional[date] = None
    last: Optional[date] = None
    trades: List[Tuple[ReportRow, NormalizedTrade]] = field(default_factory=list)
    cash: List[Tuple[ReportRow, NormalizedCashActivity]] = field(default_factory=list)
    held_trades: int = 0
    held_cash: int = 0
    # Matched only by side, quantity and price, a day or two apart or under
    # another symbol: listed so a person can see each one.
    loose_matches: List[Tuple[ReportRow, Dict]] = field(default_factory=list)
    skipped: Counter = field(default_factory=Counter)
    # Splits not on file yet: each kept as a SPLIT source row for record_splits.
    splits: List[ReportRow] = field(default_factory=list)
    held_splits: int = 0
    # The day the file says it is complete through, where it says (set by the importer).
    through: Optional[date] = None
    # Rows this cannot represent (kinds not seen before, a row missing a part).
    # Each is kept as it came, with its cash, and listed for a person.
    needs_a_look: List[ReportRow] = field(default_factory=list)
    # Of those, the ones whose cash a feed's row on file already moved (by line).
    looked_on_file: set = field(default_factory=set)
    # Of those, the ones an earlier upload of a file already kept (by line).
    looked_kept: set = field(default_factory=set)
    # Cash rows on file from this report whose tax reading is new: (id, tax_kind).
    retaxed: List[Tuple[str, Optional[str]]] = field(default_factory=list)
    # The feed's first day (``feed_from``): from it the feed is the record, and
    # the file adds only what the feed cannot say (``feed_cannot_say``). Rows
    # left out for it are listed here, never dropped silently.
    feed_from: Optional[date] = None
    left_to_feed: List[ReportRow] = field(default_factory=list)

    @property
    def new_days(self) -> Dict[date, int]:
        days: Counter = Counter()
        for row, _ in self.trades:
            days[row.traded] += 1
        for row, _ in self.cash:
            days[row.traded] += 1
        for row in self.splits:
            days[row.traded] += 1
        return dict(sorted(days.items()))


# ----------------------------------------------------------------------
# Reading the file
# ----------------------------------------------------------------------


def _text(value) -> str:
    return "" if value is None else str(value).strip()


def _number(value) -> Optional[Decimal]:
    """``$1,000.0000``, ``-$5.10``, ``2,358.0000``; ``Free``, ``—`` and blank are none."""
    text = re.sub(r"\s", "", _text(value)).replace("$", "").replace(",", "")
    if text in ("", "—", "-", "Free"):
        return None
    try:
        return Decimal(text)
    except InvalidOperation:
        raise ReportError(f"not a number: {value!r}") from None


def _day(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = _text(value)
    if not text:
        return None
    try:
        return datetime.strptime(text, "%m/%d/%Y").date()
    except ValueError:
        return None


def read_report(path: Path) -> List[ReportRow]:
    """The report's rows, from Vanguard's Excel download."""
    try:
        from openpyxl import load_workbook
    except ImportError as exc:  # pragma: no cover - listed in requirements
        raise ReportError("openpyxl is needed to read the report") from exc
    try:
        sheet = load_workbook(path, read_only=True, data_only=True).active
    except Exception as exc:  # noqa: BLE001
        raise ReportError(f"cannot open {path.name} as an Excel file") from exc
    return parse_rows(list(sheet.iter_rows(values_only=True)))


def parse_rows(cells: List[tuple]) -> List[ReportRow]:
    """Rows of the sheet below its header line; notes and blank lines are passed over."""
    header_at = next(
        (
            i
            for i, row in enumerate(cells)
            if row and "Trade date" in [_text(c) for c in row]
        ),
        None,
    )
    if header_at is None:
        raise ReportError("no 'Trade date' header: is this Vanguard's activity report?")
    names = [_text(c) for c in cells[header_at]]

    def column(*options: str) -> int:
        for option in options:
            for i, name in enumerate(names):
                if name.lower().startswith(option.lower()):
                    return i
        raise ReportError(f"the report has no '{options[0]}' column")

    at = {
        "settled": column("Settlement date"),
        "traded": column("Trade date"),
        "symbol": column("Symbol"),
        "name": column("Name"),
        "kind": column("Transaction type", "Type"),
        "account_type": column("Account type"),
        "quantity": column("Quantity"),
        "price": column("Price"),
        "fees": column("Commission"),
        "amount": column("Amount"),
    }
    rows = []
    for offset, cells_row in enumerate(cells[header_at + 1 :], start=header_at + 2):
        if not cells_row:
            continue
        cell = lambda key: cells_row[at[key]] if at[key] < len(cells_row) else None  # noqa: E731
        traded = _day(cell("traded"))
        if traded is None:
            continue  # notes at the foot of the sheet
        symbol = _text(cell("symbol"))
        rows.append(
            ReportRow(
                line=offset,
                traded=traded,
                settled=_day(cell("settled")),
                symbol="" if symbol in ("—", "-") else symbol,
                name=_text(cell("name")),
                kind=_text(cell("kind")),
                account_type=_text(cell("account_type")),
                quantity=_number(cell("quantity")),
                price=_number(cell("price")),
                fees=_number(cell("fees")) or Decimal(0),
                amount=_number(cell("amount")),
            )
        )
    return rows


# ----------------------------------------------------------------------
# Reading the rows
# ----------------------------------------------------------------------


def _security_type(row: ReportRow) -> str:
    if is_option_symbol(row.symbol):
        return "OPTION"
    name = row.name.upper()
    if "ETF" in name.split() or name.endswith("ETF"):
        return "ETF"
    if "ADR" in name.split():
        return "ADR"
    return "STOCK"


def _at(day: date) -> datetime:
    return datetime.combine(day, time(), tzinfo=timezone.utc)


def _internal_transfers(rows: List[ReportRow]) -> set:
    """Lines of transfer pairs within the account: the same amount moving between
    its cash and margin sides on one day. No money arrives or leaves."""
    paired = set()
    by_day: Dict[date, List[ReportRow]] = defaultdict(list)
    for row in rows:
        if row.key in _TRANSFER_KEYS and row.amount is not None:
            by_day[row.traded].append(row)
    for day_rows in by_day.values():
        for row in day_rows:
            if row.line in paired or row.amount <= 0:
                continue
            twin = next(
                (
                    other
                    for other in day_rows
                    if other.line not in paired
                    and other.amount == -row.amount
                    and other.account_type != row.account_type
                ),
                None,
            )
            if twin is not None:
                paired |= {row.line, twin.line}
    # Shares moved between the two sides carry a quantity and no amount: the
    # same symbol and number of shares out of one side and into the other.
    moved: Dict[Tuple[date, str], List[ReportRow]] = defaultdict(list)
    for row in rows:
        if row.key in _TRANSFER_KEYS and row.amount is None and row.quantity:
            moved[(row.traded, row.symbol)].append(row)
    for day_rows in moved.values():
        for row in day_rows:
            if row.line in paired or row.quantity <= 0:
                continue
            twin = next(
                (
                    other
                    for other in day_rows
                    if other.line not in paired
                    and other.quantity == -row.quantity
                    and other.account_type != row.account_type
                ),
                None,
            )
            if twin is not None:
                paired |= {row.line, twin.line}
    return paired


def _external_id(row: ReportRow, occurrence: int) -> str:
    """Stable across files that overlap: the row's content and its place among
    identical rows on the same day."""
    content = "|".join(
        str(part)
        for part in (
            row.traded,
            row.kind,
            row.account_type,
            row.symbol,
            row.quantity,
            row.price,
            row.amount,
            occurrence,
        )
    )
    return ID_PREFIX + hashlib.sha1(content.encode()).hexdigest()[:24]


def _symbol_by_name(name: str, rows: List[ReportRow]) -> str:
    """The symbol of the security a merger row names without one: another row of
    the report naming the same company (its first word) with a symbol."""
    words = [w for w in re.split(r"\W+", name.upper()) if len(w) >= 4]
    if not words:
        return ""
    for row in rows:
        if row.symbol and not is_option_symbol(row.symbol) and words[0] in row.name.upper().split():
            return row.symbol
    return ""


def _undoes_a_split(row: ReportRow, rows: List[ReportRow]) -> bool:
    """A negative split row that takes back the shares an earlier one added."""
    return any(
        other.key == _SPLIT
        and other.symbol == row.symbol
        and other.quantity == -row.quantity
        and timedelta(0) < row.traded - other.traded <= timedelta(days=7)
        for other in rows
    )


def read_rows(rows: List[ReportRow]) -> Tuple[list, list, List[ReportRow], Counter, List[ReportRow]]:
    """Trades, cash rows and splits as the app holds them, with what was set aside."""
    trades: List[Tuple[ReportRow, NormalizedTrade]] = []
    cash: List[Tuple[ReportRow, NormalizedCashActivity]] = []
    splits: List[ReportRow] = []
    skipped: Counter = Counter()
    needs_a_look: List[ReportRow] = []
    internal = _internal_transfers(rows)
    seen: Counter = Counter()

    for row in rows:
        signature = (row.traded, row.kind, row.account_type, row.symbol,
                     row.quantity, row.price, row.amount)
        seen[signature] += 1
        ext = _external_id(row, seen[signature])
        row.external_id = ext
        key = row.key

        if key in _SWEEPS:
            skipped["sweep"] += 1
        elif row.line in internal:
            skipped["internal transfer"] += 1
        elif key in _TRADE_KINDS or (key == _REINVESTMENT and row.quantity):
            if not row.symbol or not row.quantity or row.price is None:
                needs_a_look.append(row)
                continue
            option = is_option_symbol(row.symbol)
            action = _TRADE_KINDS.get(key, TradeAction.BUY)
            notes = row.name
            if key == _REINVESTMENT:
                notes = f"Dividend reinvestment: {row.name}"
            trades.append(
                (
                    row,
                    NormalizedTrade(
                        external_id=ext,
                        symbol=row.symbol,
                        action=action,
                        quantity=abs(row.quantity),
                        price=row.price * (_OPTION_MULTIPLIER if option else 1),
                        executed_at=_at(row.traded),
                        commission=row.fees,
                        source=SOURCE,
                        security_type=_security_type(row),
                        notes=notes,
                    ),
                )
            )
        elif key in _OPTION_EVENTS:
            if not row.symbol or not row.quantity:
                needs_a_look.append(row)
                continue
            # A written contract closes as a buy, a held one as a sale; the
            # shares that changed hands are rows of their own.
            trades.append(
                (
                    row,
                    NormalizedTrade(
                        external_id=ext,
                        symbol=row.symbol,
                        action=TradeAction.BUY if row.quantity > 0 else TradeAction.SELL,
                        quantity=abs(row.quantity),
                        price=Decimal(0),
                        executed_at=_at(row.traded),
                        source=SOURCE,
                        security_type="OPTION",
                        notes=f"{_OPTION_EVENTS[key]} {row.name}",
                    ),
                )
            )
        elif key == _SPLIT:
            if not row.symbol or not row.quantity:
                needs_a_look.append(row)
                continue
            # Vanguard enters a split and, when the position was sold before it
            # took effect, takes the shares back a day or so later. The taking
            # back is kept (it dates the split); one with nothing to undo is not
            # understood, so it is set aside.
            if row.quantity < 0 and not _undoes_a_split(row, rows):
                needs_a_look.append(row)
                continue
            splits.append(row)
        elif key == _MERGER:
            symbol = row.symbol or _symbol_by_name(row.name, rows)
            if not symbol or not row.quantity:
                needs_a_look.append(row)
                continue
            quantity = abs(row.quantity)
            # Shares taken for cash are a sale at the cash per share; a leg of
            # an exchange for other shares carries no price, and
            # carry_exchange_costs moves the cost across afterwards.
            if row.quantity < 0:
                action = TradeAction.SELL
                price = row.amount / quantity if row.amount and row.amount > 0 else Decimal(0)
            else:
                action, price = TradeAction.BUY, Decimal(0)
            trades.append(
                (
                    row,
                    NormalizedTrade(
                        external_id=ext,
                        symbol=symbol,
                        action=action,
                        quantity=quantity,
                        price=price,
                        executed_at=_at(row.traded),
                        source=SOURCE,
                        security_type=_security_type(row),
                        notes=f"{MERGER_NOTE}{' '.join(row.name.split())}",
                    ),
                )
            )
        elif key == _REINVESTMENT:
            skipped["sweep"] += 1  # the settlement fund's own dividend, kept as cash
        elif cash_kind(row.kind) is not None:
            if row.amount is None:
                needs_a_look.append(row)
                continue
            cash_type, _ = cash_kind(row.kind)
            cash.append(
                (
                    row,
                    NormalizedCashActivity(
                        external_id=ext,
                        type=cash_type,
                        amount=row.amount,
                        occurred_at=_at(row.traded),
                        symbol=row.symbol or None,
                        source=SOURCE,
                        notes=row.kind if not row.symbol else f"{row.kind}: {row.name}",
                        tax_kind=tax_kind_of(row.kind),
                    ),
                )
            )
        else:
            needs_a_look.append(row)
    # Every row this could not read is counted, as well as listed.
    if needs_a_look:
        skipped["needs a look"] += len(needs_a_look)
    return trades, cash, splits, skipped, needs_a_look


# ----------------------------------------------------------------------
# What is already on file
# ----------------------------------------------------------------------


def _business_days_apart(a: date, b: date) -> int:
    lo, hi = sorted((a, b))
    days, current = 0, lo
    while current < hi:
        current += timedelta(days=1)
        if current.weekday() < 5:
            days += 1
    return days


def _same_price(ours: Decimal, theirs: Decimal, multiplier: Decimal) -> bool:
    tolerance = _CENT * multiplier + _PRICE_SHARE * abs(theirs)
    return abs(Decimal(str(ours)) - theirs) <= tolerance


def feed_cannot_say(trade: NormalizedTrade) -> bool:
    """What a feed's record lacks, which a file adds after the feed's first day:
    option trades and their expiries and assignments (Plaid sends many with no
    contract named, and ``connection_service.pair_unnamed`` takes back the cash
    it kept for them) and mergers (Plaid's are not read yet). Splits are added
    by their own path."""
    return trade.security_type == "OPTION" or (trade.notes or "").startswith(MERGER_NOTE)


class VanguardReportImport:
    """Plans and applies one report against one brokerage account."""

    def __init__(self, db: Session, connection_service):
        self.db = db
        self.connections = connection_service

    def account_sleeves(self, ba: BrokerageAccount) -> List[str]:
        return [
            row[0]
            for row in self.db.query(Sleeve.id).filter(Sleeve.account_id == ba.account_id)
        ]

    def plan(
        self,
        ba: BrokerageAccount,
        rows: List[ReportRow],
        start: Optional[date] = None,
        end: Optional[date] = None,
    ) -> Plan:
        rows = [
            r
            for r in rows
            if (start is None or r.traded >= start) and (end is None or r.traded <= end)
        ]
        plan = Plan(rows=len(rows))
        if rows:
            plan.first = min(r.traded for r in rows)
            plan.last = max(r.traded for r in rows)
        trades, cash, splits, plan.skipped, plan.needs_a_look = read_rows(rows)
        # A split is a fact about the security: one already recorded is on file.
        known = {
            (a.symbol, a.effective_date)
            for a in self.db.query(CorporateAction).filter(CorporateAction.action_type == "SPLIT")
        }
        for row in splits:
            if split_on_file(known, row.symbol, row.traded):
                plan.held_splits += 1
            else:
                plan.splits.append(row)

        sleeve_ids = self.account_sleeves(ba)
        # An opening position is not a transaction: a row is never matched to one.
        on_file = (
            self.db.query(Trade).filter(Trade.sleeve_id.in_(sleeve_ids), NOT_OPENING).all()
            if sleeve_ids
            else []
        )
        used: set = set()

        def find(trade: NormalizedTrade, near: bool, any_symbol: bool) -> Optional[Trade]:
            multiplier = _OPTION_MULTIPLIER if trade.security_type == "OPTION" else 1
            day = trade.executed_at.date()
            for ours in on_file:
                if ours.id in used or ours.action != trade.action.value:
                    continue
                if abs(Decimal(str(ours.quantity)) - trade.quantity) > _QUANTITY:
                    continue
                # A merger's leg is priced on file once its cost is carried
                # across; it is the same leg whatever the price says now.
                merger = (trade.notes or "").startswith(MERGER_NOTE) and (
                    ours.notes or ""
                ).startswith(MERGER_NOTE)
                if not merger and not _same_price(ours.price, trade.price, Decimal(multiplier)):
                    continue
                if not any_symbol and app_symbol(ours.symbol) != app_symbol(trade.symbol):
                    continue
                if near:
                    if _business_days_apart(ours.trade_date, day) > _LOOSE_WEEKDAYS:
                        continue
                elif ours.trade_date != day:
                    continue
                return ours
            return None

        # Strictest first, so a looser pass never takes a row a stricter one
        # would have matched: the same day and symbol; the same symbol a day or
        # two apart; then another spelling of the symbol. An expiry or an
        # assignment carries no price, so it is matched on its own contract only.
        pending = list(trades)
        for near, any_symbol in ((False, False), (True, False), (True, True)):
            left = []
            for row, trade in pending:
                if any_symbol and trade.price == 0:
                    left.append((row, trade))
                    continue
                ours = find(trade, near, any_symbol)
                if ours is None:
                    left.append((row, trade))
                    continue
                used.add(ours.id)
                plan.held_trades += 1
                if near:
                    plan.loose_matches.append(
                        (row, {"date": ours.trade_date.isoformat(), "symbol": ours.symbol})
                    )
            pending = left
        pending = self._several_for_one_feed_row(pending, on_file, used, plan, renames(self.db))
        plan.trades.extend(pending)

        cash_on_file = (
            self.db.query(CashActivity).filter(CashActivity.sleeve_id.in_(sleeve_ids)).all()
            if sleeve_ids
            else []
        )
        used_cash: set = set()
        for row, activity in cash:
            match = next(
                (
                    ours
                    for ours in cash_on_file
                    if ours.id not in used_cash
                    and abs(Decimal(str(ours.amount)) - activity.amount) < Decimal("0.005")
                    and abs((ours.activity_date - row.traded).days) <= _CASH_DAYS
                ),
                None,
            )
            if match is None:
                plan.cash.append((row, activity))
            else:
                used_cash.add(match.id)
                plan.held_cash += 1
                # This report's own row on file, read before its tax kind was
                # kept: filled in now, and nothing else about it changes.
                if match.external_id == activity.external_id and match.tax_kind != activity.tax_kind:
                    plan.retaxed.append((match.id, activity.tax_kind))
        plan.feed_from = self.feed_from(ba)
        self._feed_is_the_record(plan)
        plan.looked_on_file = self._looked_on_file(ba, plan.needs_a_look)
        if plan.needs_a_look:
            kept = {
                source_id
                for (source_id,) in self.db.query(BrokerageActivity.source_activity_id).filter(
                    BrokerageActivity.brokerage_account_id == ba.id,
                    BrokerageActivity.source_activity_id.in_([r.external_id for r in plan.needs_a_look]),
                )
            }
            plan.looked_kept = {r.line for r in plan.needs_a_look if r.external_id in kept}
        return plan

    def feed_from(self, ba: BrokerageAccount) -> Optional[date]:
        """The first day of the feed's own rows for the account: from it the feed
        is the account's record. None where no feed sends its transactions, and
        for a workplace or college plan (``plaid_reader.is_plan``), whose feed
        sends contributions rounded to three places, one row for the file's
        several: there the file stays the record of what it holds."""
        if is_plan(ba.plaid_subtype):
            return None
        return (
            self.db.query(func.min(BrokerageActivity.activity_date))
            .filter(
                BrokerageActivity.brokerage_account_id == ba.id,
                BrokerageActivity.source_activity_id.startswith(PLAID_PREFIX),
            )
            .scalar()
        )

    @staticmethod
    def _feed_is_the_record(plan: "Plan") -> None:
        """From the feed's first day the feed is the record: of the file's rows
        dated then or after, only what the feed cannot say is added
        (``feed_cannot_say``). The rest are listed in ``plan.left_to_feed``.
        It runs after matching, so rows on file already still count as held. Before that day the file brings the history."""
        start = plan.feed_from
        if start is None:
            return
        kept_trades = []
        for row, trade in plan.trades:
            if row.traded < start or feed_cannot_say(trade):
                kept_trades.append((row, trade))
            else:
                plan.left_to_feed.append(row)
        kept_cash = []
        for row, activity in plan.cash:
            if row.traded < start:
                kept_cash.append((row, activity))
            else:
                plan.left_to_feed.append(row)
        # A row this cannot read moves cash the feed has moved already.
        looked = []
        for row in plan.needs_a_look:
            (looked if row.traded < start else plan.left_to_feed).append(row)
        plan.needs_a_look = looked
        plan.trades, plan.cash = kept_trades, kept_cash

    def _looked_on_file(self, ba: BrokerageAccount, rows: List[ReportRow]) -> set:
        """Lines of rows this cannot read whose cash a feed's row on file already
        moved (the same cash to the cent, within three days): kept with none, so
        the money is counted once."""
        if not any(r.amount for r in rows):
            return set()
        feed = [
            (activity.id, Decimal(str(activity.cash_amount)), activity.activity_date)
            for activity in self.db.query(BrokerageActivity).filter(
                BrokerageActivity.brokerage_account_id == ba.id,
                BrokerageActivity.activity_date.isnot(None),
                BrokerageActivity.cash_amount.isnot(None),
                BrokerageActivity.cash_amount != 0,
                ~BrokerageActivity.source_activity_id.startswith(ID_PREFIX),
            )
        ]
        used: set = set()
        lines = set()
        for row in rows:
            if not row.amount:
                continue
            match = next(
                (
                    row_id
                    for row_id, amount, day in feed
                    if row_id not in used
                    and abs(amount - row.amount) < Decimal("0.005")
                    and abs((day - row.traded).days) <= _CASH_DAYS
                ),
                None,
            )
            if match is not None:
                used.add(match)
                lines.add(row.line)
        return lines

    @staticmethod
    def _several_for_one_feed_row(pending, on_file, used: set, plan: "Plan", changes=None):
        """A feed's one row for a day's purchase of a fund is several of the
        report's rows (a plan's pre-tax and employer-match lines, one each).
        They are on file already when their quantities add up to the feed's row,
        at its price, on its day or within two weekdays. Returns what is left."""
        for ours in sorted(
            (t for t in on_file if (t.external_id or "").startswith(PLAID_PREFIX) and t.id not in used),
            key=lambda t: t.trade_date,
        ):
            candidates = [
                (index, trade.quantity, trade.price, trade.executed_at.date())
                for index, (_, trade) in enumerate(pending)
                if trade.action.value == ours.action
                and trade.security_type != "OPTION"
                and read_as(trade.symbol, trade.executed_at.date(), changes) == read_as(ours.symbol, ours.trade_date, changes)
            ]
            found = sum_to(Decimal(str(ours.quantity)), Decimal(str(ours.price)), ours.trade_date, candidates)
            if not found:
                continue
            used.add(ours.id)
            plan.held_trades += len(found)
            for index in found:
                row, trade = pending[index]
                if trade.executed_at.date() != ours.trade_date:
                    plan.loose_matches.append((row, {"date": ours.trade_date.isoformat(), "symbol": ours.symbol}))
            pending = [item for index, item in enumerate(pending) if index not in set(found)]
        return pending

    def apply(
        self, ba: BrokerageAccount, plan: Plan, holdings: Optional[list] = None
    ) -> Dict:
        """Add the plan's rows, keep them as source rows, and bring the account's
        positions, cash history and daily record up to date. ``holdings``, the
        custodian's last recorded holdings, refreshes the reconciliation."""
        raw = []
        for row, trade in plan.trades:
            raw.append(self._raw(row, trade.external_id, row.amount or Decimal(0), False))
        for row, activity in plan.cash:
            external = cash_kind(row.kind)[1]
            raw.append(self._raw(row, activity.external_id, activity.amount, external))
        # A row this cannot read keeps the cash it moved, as money in or out:
        # what it is is not known, so it is never read as a gain or a loss.
        for row in plan.needs_a_look:
            on_file = row.line in plan.looked_on_file
            kept = self._raw(row, row.external_id, Decimal(0) if on_file else row.amount or Decimal(0), not on_file)
            kept.outcome = NEEDS_A_LOOK_ON_FILE if on_file else NEEDS_A_LOOK
            raw.append(kept)
        for row_id, tax_kind in plan.retaxed:
            self.db.get(CashActivity, row_id).tax_kind = tax_kind
        # A split moves no cash; record_splits reads the shares it added.
        for row in plan.splits:
            split = self._raw(row, _external_id(row, 1), Decimal(0), False)
            split.type = "SPLIT"
            split.outcome = "split"
            split.payload = {**row.as_dict(), "units": str(row.quantity)}
            raw.append(split)
        batch = ActivityBatch(
            trades=[t for _, t in plan.trades],
            cash=[c for _, c in plan.cash],
            raw=raw,
            skipped={},
            security_type_sources={},
        )
        return self.connections.ingest_batch(ba, batch, holdings=holdings)

    @staticmethod
    def _raw(row: ReportRow, ext: str, cash_amount: Decimal, external: bool) -> RawActivity:
        return RawActivity(
            source_id=ext,
            type=f"VANGUARD REPORT {row.kind}".upper()[:50],
            occurred_on=row.traded,
            symbol=row.symbol or None,
            outcome="cash" if cash_kind(row.kind) is not None else "trade",
            cash_amount=cash_amount,
            is_external_flow=external,
            payload=row.as_dict(),
        )
