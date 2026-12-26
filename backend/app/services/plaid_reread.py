"""An investment account's Plaid history read again by today's reader.

The daily refresh reads only the last ``REFRESH_DAYS`` again, so a row stored
before a reader was corrected keeps its old reading. ``reread`` asks Plaid for
the account's whole investment history (``HISTORY_DAYS``, what a link asks
for), reads it as a refresh would, and shows each stored row that would read
differently and each row not on file. A cash row on file
whose tax kind is new (one stored before ``cash_activities.tax_kind`` was kept)
counts as reading differently, so ``apply`` fills it. With ``apply`` it hands the rows
already on file to ``ConnectionService.ingest_batch``, the path every refresh
takes: source rows are replaced by their new reading, trades and cash already
on file are skipped by their ids, and the account is rebuilt. Safe to repeat.

A row not on file is listed and left alone unless ``add_new``: Plaid can send
rows for weeks a custodian's file already holds, in another shape (a plan's
contribution as one row per fund at an amount a few cents from the file's two),
and matching would not recognise them, so they would be counted twice.

It asks Plaid one read question per login and changes nothing at Plaid.
"""
from __future__ import annotations

from collections import Counter
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional

from sqlalchemy.orm import Session

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity, BrokerageConnection
from app.models.cash_activity import CashActivity
from app.models.sleeve import Sleeve
from app.services.plaid_link_service import HISTORY_DAYS, PlaidLinkService


def reread(
    db: Session,
    links: PlaidLinkService,
    last_four: Optional[str] = None,
    apply: bool = False,
    today: Optional[date] = None,
    add_new: bool = False,
) -> Dict:
    """Each mapped Plaid investment account (or the one ending ``last_four``):
    which stored rows read differently now, and how many are new. Changes
    nothing unless ``apply``."""
    today = today or date.today()
    accounts = [
        link
        for link in db.query(BrokerageAccount)
        .join(BrokerageConnection, BrokerageConnection.id == BrokerageAccount.connection_id)
        .filter(
            BrokerageConnection.source == plaid_reader.SOURCE,
            BrokerageConnection.status == "active",
            BrokerageAccount.status == "mapped",
            BrokerageAccount.account_id.isnot(None),
            BrokerageAccount.plaid_type == "investment",
        )
        if not last_four or last_four in (link.mask, link.number_last4)
    ]
    shown: List[Dict] = []
    histories: Dict[str, Dict] = {}
    for link in accounts:
        login = link.connection
        if login.id not in histories:
            histories[login.id] = links.client.investment_transactions(
                links._access_token(login), today - timedelta(days=HISTORY_DAYS), today
            )
        history = histories[login.id]
        securities = {s["security_id"]: s for s in history.get("securities", [])}
        rows = [
            r for r in history.get("investment_transactions", [])
            if r.get("account_id") == link.external_account_ref
        ]
        batch = plaid_reader.read_investment_transactions(
            rows, securities, plan=plaid_reader.is_plan(link.plaid_subtype)
        )
        stored = {
            row.source_activity_id: row
            for row in db.query(BrokerageActivity).filter(BrokerageActivity.brokerage_account_id == link.id)
        }
        changed: Counter = Counter()
        new_rows: List[Dict] = []
        for raw in batch.raw:
            before = stored.get(raw.source_id)
            purchase = stored.get(plaid_reader.purchase_of(raw.source_id))
            if before is None and purchase is not None:
                # The money row a purchase on file now comes with (a plan's contribution
                # or reinvested dividend): a new reading of a row on file, not a new row.
                # A purchase the custodian's file holds keeps none, so it is no change.
                if not _kept(purchase.outcome, "trade"):
                    changed[("none", f"{raw.outcome} (its money)", raw.symbol or "")] += 1
            elif before is None:
                new_rows.append(
                    {"date": raw.occurred_on, "type": raw.type, "symbol": raw.symbol or "",
                     "outcome": raw.outcome, "cash": raw.cash_amount}
                )
            elif _kept(before.outcome, raw.outcome):
                continue
            elif before.outcome != raw.outcome:
                changed[(before.outcome, raw.outcome, raw.symbol or "")] += 1
            elif Decimal(str(before.cash_amount or 0)) != Decimal(str(raw.cash_amount or 0)):
                changed[(f"{before.outcome}, cash {before.cash_amount}", f"cash {raw.cash_amount}",
                         raw.symbol or "")] += 1
        # A cash row on file whose type reads differently now (a fee that is
        # margin interest), or whose tax kind does (one read before it was kept):
        # same outcome and cash, so only its type and tax kind tell.
        types = {
            external_id: (kind, tax_kind)
            for external_id, kind, tax_kind in db.query(
                CashActivity.external_id, CashActivity.type, CashActivity.tax_kind
            )
            .join(Sleeve, Sleeve.id == CashActivity.sleeve_id)
            .filter(
                Sleeve.account_id == link.account_id,
                CashActivity.external_id.in_([c.external_id for c in batch.cash]),
            )
        } if batch.cash else {}
        for row in batch.cash:
            was = types.get(row.external_id)
            if was is None:
                continue
            if was[0] != row.type:
                changed[(f"cash as {was[0]}", f"cash as {row.type}", row.symbol or "")] += 1
            elif was[1] != row.tax_kind:
                changed[(f"tax kind {was[1] or 'none'}", f"tax kind {row.tax_kind or 'none'}",
                         row.symbol or "")] += 1
        account = db.get(Account, link.account_id)
        shown.append(
            {
                "account": f"{account.name} ..{account.last_four or link.mask or ''}".strip(),
                "rows": len(batch.raw),
                "changed": [
                    {"from": a, "to": b, "symbol": sym, "rows": n}
                    for (a, b, sym), n in sorted(changed.items())
                ],
                "new": len(new_rows),
                "new_rows": new_rows,
            }
        )
        if not add_new:
            batch = _on_file(batch, set(stored))
        if apply and (changed or (add_new and new_rows)):
            links.connections.ingest_batch(link, batch)
    return {"accounts": shown, "applied": apply, "added_new": add_new}


def _on_file(batch, stored_ids: set):
    """The batch cut to rows already on file: their trades, cash and source rows."""
    def on_file(source_id: str) -> bool:
        # A purchase's money row is on file when its purchase is.
        return source_id in stored_ids or plaid_reader.purchase_of(source_id) in stored_ids

    return batch.model_copy(
        update={
            "trades": [t for t in batch.trades if on_file(t.external_id)],
            "cash": [c for c in batch.cash if on_file(c.external_id)],
            "raw": [r for r in batch.raw if on_file(r.source_id)],
        }
    )


def _kept(stored: str, fresh: str) -> bool:
    """A row the account's own records have since marked (a custodian's file
    names it) keeps that mark through a refresh; it is not a change."""
    from app.services.connection_service import ON_FILE, REPORT_TWIN

    return stored in (ON_FILE, REPORT_TWIN) and fresh in ("trade", "cash", "skipped:unreadable")
