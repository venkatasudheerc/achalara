"""Holdings with no ticker moved into the account's Mutual funds strategy.

A holding Plaid names but gives no ticker (a plan's target-date trust, a 529's
portfolio) is a fund (``plaid_reader.security_type_of``). Before that rule, one
Plaid typed ``equity`` was routed to Stocks, and so were its earlier rows from a
custodian's file under the name the file gives it (read as the holding through a
ticker change), and a symbol stays in the sleeve that first held it. ``repair``
shows each such holding and, with ``apply``, moves its trades, cash and recorded
holdings to the sleeve routed for funds (``trade_reassignment.reassign_symbols``),
which rebuilds. The account's total does not change. Safe to repeat.
"""
from __future__ import annotations

from collections import defaultdict
from typing import Dict, List

from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.models.perf import CorporateAction
from app.models.sleeve import Sleeve
from app.models.trade import Trade
from app.services.sleeve_routing import sleeve_for_type
from app.utils.symbols import is_named_symbol

FUND = "MUTUAL_FUND"


def repair(db: Session, apply: bool = False) -> Dict:
    """Each account's ticker-less holdings outside its Mutual funds sleeve, with
    the earlier names they were traded under. Changes nothing unless ``apply``."""
    from app.services.trade_reassignment import reassign_symbols

    shown: List[Dict] = []
    moved = 0
    links = (
        db.query(BrokerageAccount)
        .filter(BrokerageAccount.status == "mapped", BrokerageAccount.account_id.isnot(None))
        .all()
    )
    for link in links:
        if FUND not in (link.sleeve_routes or {}):
            continue  # an account set up by hand keeps everything in one sleeve
        funds = sleeve_for_type(link, FUND)
        sleeves = {s.id: s for s in db.query(Sleeve).filter(Sleeve.account_id == link.account_id)}
        held = (
            db.query(Trade.sleeve_id, Trade.symbol)
            .filter(Trade.sleeve_id.in_(list(sleeves)), Trade.sleeve_id != funds)
            .distinct()
            .all()
        )
        names = {symbol for _, symbol in held if is_named_symbol(symbol)}
        if not names:
            continue
        # The names a file gave the same holdings, read as them through a ticker change.
        earlier = {
            ca.symbol
            for ca in db.query(CorporateAction).filter(
                CorporateAction.action_type == "RENAME", CorporateAction.new_symbol.in_(names)
            )
        }
        by_sleeve: Dict[str, List[str]] = defaultdict(list)
        for sleeve_id, symbol in held:
            if symbol in names or symbol in earlier:
                by_sleeve[sleeve_id].append(symbol)
        account = db.get(Account, link.account_id)
        for sleeve_id, symbols in by_sleeve.items():
            shown.append(
                {
                    "account": f"{account.name} ..{account.last_four or link.mask or ''}".strip(),
                    "from": sleeves[sleeve_id].strategy.name,
                    "to": sleeves[funds].strategy.name if funds in sleeves else funds,
                    "symbols": sorted(symbols),
                }
            )
            if apply:
                reassign_symbols(db, sleeve_id, funds, symbols)
                moved += 1
    return {"moves": shown, "applied": moved}
