"""Sweeps stored as money in or out before the bank reader set them aside.

A cash management account (Plaid's subtype "cash management") sends each
movement twice: the money itself and its sweep to or from the partner bank
behind the account (``plaid_reader.is_bank_sweep``).
Rows read before that rule counted both, so each movement cancelled itself and
the account's cash looked as if a transaction were missing. ``repair`` reads the
stored rows again by the same rule: shows them, and with ``apply`` sets them
aside (no cash), removes the cash rows made from them and any pending one, and
rebuilds the accounts touched. Safe to repeat.
"""
from __future__ import annotations

from decimal import Decimal
from typing import Dict, List

from sqlalchemy.orm import Session

from app.connectors import plaid_reader
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity, PendingActivity
from app.models.cash_activity import CashActivity
from app.models.sleeve import Sleeve


def repair(db: Session, apply: bool = False) -> Dict:
    """Each cash management account's stored sweeps: how many and what they add
    to. Other accounts are not looked at. Changes nothing unless ``apply``."""
    from app.services.performance_build_service import rebuild_for_sleeves

    shown: List[Dict] = []
    touched: Dict[str, List[str]] = {}
    links = [
        link
        for link in db.query(BrokerageAccount).filter(BrokerageAccount.account_id.isnot(None))
        if plaid_reader.is_cash_management(link.plaid_subtype)
    ]
    for link in links:
        rows = [
            row
            for row in db.query(BrokerageActivity).filter(
                BrokerageActivity.brokerage_account_id == link.id,
                BrokerageActivity.outcome == "cash",
            )
            if plaid_reader.is_bank_sweep(row.payload or {})
        ]
        pending = [
            row
            for row in db.query(PendingActivity).filter(PendingActivity.brokerage_account_id == link.id)
            if plaid_reader.is_bank_sweep({"name": row.description})
        ]
        if not rows and not pending:
            continue
        account = db.get(Account, link.account_id)
        shown.append(
            {
                "account": f"{account.name} ..{account.last_four or link.number_last4 or ''}".strip(),
                "rows": len(rows),
                "net": sum((Decimal(str(r.cash_amount or 0)) for r in rows), Decimal(0)),
                "pending": len(pending),
            }
        )
        if not apply:
            continue
        sleeve_ids = [s[0] for s in db.query(Sleeve.id).filter(Sleeve.account_id == link.account_id)]
        ids = [r.source_activity_id for r in rows]
        for row in rows:
            row.outcome = plaid_reader.SWEEP
            row.cash_amount = Decimal(0)
            row.is_external_flow = False
        if ids and sleeve_ids:
            db.query(CashActivity).filter(
                CashActivity.sleeve_id.in_(sleeve_ids), CashActivity.external_id.in_(ids)
            ).delete(synchronize_session=False)
        for row in pending:
            db.delete(row)
        touched[link.account_id] = sleeve_ids
    if apply and touched:
        db.commit()
        for sleeve_ids in touched.values():
            if sleeve_ids:
                rebuild_for_sleeves(db, sleeve_ids)
    return {"accounts": shown, "rebuilt": len(touched) if apply else 0}
