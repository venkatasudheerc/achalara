"""What Plaid itself answers for a login, for an admin to read when a figure looks wrong.

Read only. The server holds each login's access key (encrypted) and asks Plaid
the one question chosen; the answer comes back as Plaid sent it, with anything
that identifies an account to a third party (full account and routing numbers)
removed. The key is never part of the answer and the answer is never stored or
logged: only which login and which question are noted.

Only questions that read are offered, and ``transactions`` is read from an empty
cursor without saving it, so asking never changes what the app has stored.
"""
from __future__ import annotations

import logging
from datetime import date, datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from sqlalchemy.orm import Session

from app.connectors.plaid_connector import PlaidClient, PlaidError, configured
from app.models.brokerage_connection import BrokerageConnection
from app.models.client import Client
from app.utils.secret_box import open_sealed

logger = logging.getLogger(__name__)

SOURCE = "plaid"
PRODUCTS = ("accounts", "holdings", "investment_transactions", "transactions", "liabilities")
DEFAULT_DAYS = 30
MAX_DAYS = 730
DEFAULT_ROWS = 100
MAX_ROWS = 1000

# Keys whose values identify an account outside Plaid, wherever they appear.
SECRET_KEYS = frozenset(
    {"access_token", "account", "account_number", "routing", "wire_routing", "iban", "bic"}
)
# Lists of dated rows that can be long: only the newest are returned.
ROW_LISTS = ("investment_transactions", "added", "modified", "removed")


class InspectError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def redact(value: Any) -> Any:
    """The answer with every ``SECRET_KEYS`` entry removed, however deep."""
    if isinstance(value, dict):
        return {k: redact(v) for k, v in value.items() if k not in SECRET_KEYS}
    if isinstance(value, list):
        return [redact(v) for v in value]
    return value


def _newest(rows: List[Dict], limit: int) -> List[Dict]:
    return sorted(rows, key=lambda r: str(r.get("date") or r.get("authorized_date") or ""), reverse=True)[:limit]


def logins(db: Session) -> List[Dict]:
    """Every Plaid login on file, so one can be named: id, institution, whose, state."""
    rows = (
        db.query(BrokerageConnection, Client)
        .outerjoin(Client, Client.id == BrokerageConnection.client_id)
        .filter(BrokerageConnection.source == SOURCE)
        .order_by(Client.name, BrokerageConnection.institution)
        .all()
    )
    return [
        {
            "id": connection.id,
            "institution": connection.institution,
            "client_id": connection.client_id,
            "client_name": owner.name if owner else None,
            "status": connection.status,
            "status_checked_at": connection.status_checked_at,
        }
        for connection, owner in rows
    ]


def find_login(db: Session, ref: str, client: Optional[str] = None) -> BrokerageConnection:
    """One login by its id, or by a piece of its institution's name (with the client's
    id or name, when two clients have one there). Never guesses between several."""
    query = db.query(BrokerageConnection).filter(BrokerageConnection.source == SOURCE)
    found = query.filter(BrokerageConnection.id == ref).first()
    if found is not None:
        return found
    query = query.filter(BrokerageConnection.institution.ilike(f"%{ref}%"))
    if client:
        owners = db.query(Client).filter((Client.id == client) | (Client.name.ilike(client))).all()
        query = query.filter(BrokerageConnection.client_id.in_([o.id for o in owners]))
    matches = query.all()
    if len(matches) == 1:
        return matches[0]
    if not matches:
        raise InspectError(404, "No Plaid login matches that.")
    raise InspectError(409, f"{len(matches)} logins match that; name one by its id.")


def inspect(
    db: Session,
    connection: BrokerageConnection,
    product: str,
    days: int = DEFAULT_DAYS,
    rows: int = DEFAULT_ROWS,
    client: Optional[PlaidClient] = None,
) -> Dict:
    """Plaid's answer to ``product`` for the login, redacted and trimmed."""
    if product not in PRODUCTS:
        raise InspectError(422, f"product must be one of: {', '.join(PRODUCTS)}.")
    if not 1 <= days <= MAX_DAYS:
        raise InspectError(422, f"days must be from 1 to {MAX_DAYS}.")
    if not 1 <= rows <= MAX_ROWS:
        raise InspectError(422, f"rows must be from 1 to {MAX_ROWS}.")
    if client is None:
        if not configured():
            raise InspectError(503, "Plaid is not set up on this server.")
        client = PlaidClient()
    try:
        token = open_sealed(connection.access_token_enc or "")
    except Exception:  # a key that does not open: say so without saying why
        raise InspectError(503, "The stored access key does not open with this server's key.")

    today = date.today()
    ask: Dict[str, Callable[[], Dict]] = {
        "accounts": lambda: client.accounts(token),
        "holdings": lambda: client.holdings(token),
        "investment_transactions": lambda: client.investment_transactions(
            token, today - timedelta(days=days), today
        ),
        "transactions": lambda: client.transactions_sync(token, ""),
        "liabilities": lambda: client.liabilities(token),
    }
    try:
        answer = ask[product]()
    except PlaidError as error:
        raise InspectError(502, f"Plaid answered {error}")
    except Exception as error:
        raise InspectError(502, f"Plaid could not be reached ({type(error).__name__}).")

    totals: Dict[str, int] = {}
    for name in ROW_LISTS:
        if isinstance(answer.get(name), list) and len(answer[name]) > rows:
            totals[name] = len(answer[name])
            answer = {**answer, name: _newest(answer[name], rows)}
    logger.info("Plaid raw read: product=%s login=%s", product, connection.id)
    return {
        "connection_id": connection.id,
        "institution": connection.institution,
        "product": product,
        "fetched_at": datetime.now(timezone.utc),
        "trimmed": totals,
        "response": redact(answer),
    }
