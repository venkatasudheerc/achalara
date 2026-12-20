"""Bank and card transactions not posted yet, kept beside the record.

The stored balance (Plaid's ``current``) and the transactions on file count
posted items only, so the record and its checks never see these. They are kept
as Plaid's ``/transactions/sync`` describes them: a pending row added or changed
is stored, and one removed (as it is when it posts, under a new id, or when the
institution drops it) is deleted. A posted row naming the pending one it
replaces (``pending_transaction_id``) removes that one too.
"""
from typing import Dict, Iterable, List

from sqlalchemy.orm import Session

from app.connectors import plaid_reader
from app.models.brokerage_connection import BrokerageAccount, PendingActivity


def apply(
    db: Session,
    link: BrokerageAccount,
    added: Iterable[Dict] = (),
    modified: Iterable[Dict] = (),
    removed: Iterable[Dict] = (),
) -> None:
    """Bring ``link``'s pending rows up to date with one sync's rows for it."""
    changed = list(added) + list(modified)
    gone = {str(r["transaction_id"]) for r in removed if r.get("transaction_id")}
    for row in changed:
        if not row.get("pending"):
            if row.get("transaction_id"):
                gone.add(str(row["transaction_id"]))
            if row.get("pending_transaction_id"):
                gone.add(str(row["pending_transaction_id"]))
    pending = {
        p.transaction_id: p
        for p in plaid_reader.read_pending(
            changed, cash_management=plaid_reader.is_cash_management(link.plaid_subtype)
        )
    }
    stored = {
        p.transaction_id: p
        for p in db.query(PendingActivity).filter(
            PendingActivity.brokerage_account_id == link.id
        )
    }
    for transaction_id, row in stored.items():
        if transaction_id in gone and transaction_id not in pending:
            db.delete(row)
    for transaction_id, new in pending.items():
        row = stored.get(transaction_id)
        if row is None:
            row = PendingActivity(brokerage_account_id=link.id, transaction_id=transaction_id)
            db.add(row)
        row.activity_date = new.day
        row.amount = new.amount
        row.description = new.description
    db.flush()


def for_accounts(db: Session, account_ids: List[str]) -> List[PendingActivity]:
    """The pending rows of the mapped links feeding these accounts, newest first,
    each with ``account_id`` set from its link."""
    if not account_ids:
        return []
    rows = (
        db.query(PendingActivity, BrokerageAccount.account_id)
        .join(BrokerageAccount, BrokerageAccount.id == PendingActivity.brokerage_account_id)
        .filter(
            BrokerageAccount.account_id.in_(account_ids),
            BrokerageAccount.status == "mapped",
        )
        .order_by(PendingActivity.activity_date.desc(), PendingActivity.id)
        .all()
    )
    out = []
    for row, account_id in rows:
        row.account_id = account_id
        out.append(row)
    return out


def totals(rows: Iterable[PendingActivity]) -> Dict[str, Dict[str, float]]:
    """Per account: what is pending in and out (out as a positive figure), and how many."""
    out: Dict[str, Dict[str, float]] = {}
    for row in rows:
        figures = out.setdefault(row.account_id, {"money_in": 0.0, "money_out": 0.0, "count": 0})
        amount = float(row.amount)
        figures["money_in" if amount > 0 else "money_out"] += abs(amount)
        figures["count"] += 1
    return out

