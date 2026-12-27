"""Feed trades stored with their cash although a custodian's file names them.

A feed sends some trades with no symbol (Plaid, for many of Vanguard's options):
set aside, they keep the cash they moved. When the custodian's file names the
same trade, the file's row counts that cash and the feed's row keeps none
(``connection_service.pair_unnamed``, whichever arrives first). Before that held
in both orders, and before an upload stopped looking at the first of its trades
with no amount (an assignment, an expiry), some feed rows kept their cash beside
the file's row, so the trade's cash counted twice. This finds and repairs them.
"""
from __future__ import annotations

from typing import Dict, List

from sqlalchemy.orm import Session

from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount
from app.models.sleeve import Sleeve
from app.services.connection_service import pair_unnamed


def repair(db: Session, apply: bool) -> Dict:
    """Each feed row the file names that still counts its cash, by account; with
    ``apply`` they keep no cash and their accounts are rebuilt."""
    found: List[Dict] = []
    touched = set()
    for ba in db.query(BrokerageAccount).filter(BrokerageAccount.account_id.isnot(None)).all():
        taken = pair_unnamed(db, ba, mark=apply)
        if not taken:
            continue
        account = db.get(Account, ba.account_id)
        touched.add(ba.account_id)
        for row in taken:
            found.append({
                "account": f"..{account.last_four}" if account and account.last_four else ba.account_id,
                "date": row.activity_date,
                "type": row.type,
            })
    rebuilt = 0
    if apply and touched:
        db.commit()
        from app.services.performance_build_service import rebuild_for_sleeves

        sleeve_ids = [s for (s,) in db.query(Sleeve.id).filter(Sleeve.account_id.in_(touched))]
        rebuild_for_sleeves(db, sleeve_ids)
        rebuilt = len(touched)
    return {"rows": found, "rebuilt": rebuilt}
