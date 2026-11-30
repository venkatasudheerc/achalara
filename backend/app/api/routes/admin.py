"""Admin endpoints: system status, market data status, ticker changes and the rebuild"""
from fastapi import APIRouter, Depends, HTTPException, Query


from datetime import date, datetime
from typing import Any, Dict, List, Optional

from pydantic import BaseModel
from sqlalchemy.orm import Session
import logging

from app.api.deps import require_admin
from app.api.schemas.market_data import MarketDataStatusResponse
from app.api.schemas.status import AlertTestResponse, SystemStatusResponse
from app.db.database import get_db
from app.md import read as md_read
from app.services import alerts, plaid_inspector
from app.services.status_service import StatusService
from app.services.performance_build_service import PerformanceBuildService

router = APIRouter()


@router.get("/status", response_model=SystemStatusResponse)
def system_status(db: Session = Depends(get_db)):
    """Whether everything is running as it should: the daily jobs, brokerage
    accounts, data freshness, the last backup and recent warnings."""
    return StatusService(db).status()


@router.get("/market-data/status", response_model=MarketDataStatusResponse)
def market_data_status(db: Session = Depends(get_db)):
    """The state of the security master: its jobs, indices, coverage and tables,
    and what is not built yet."""
    return md_read.market_data_status(db)


class TickerChangeProposal(BaseModel):
    old: str
    new: str
    on: date
    company: str
    accounts: int


class TickerChangeIn(BaseModel):
    old: str
    new: str
    on: date


class TickerChangeRecorded(BaseModel):
    old: str
    new: str
    on: date
    accounts_rebuilt: int


class RebuildResult(BaseModel):
    status: str
    accounts_rebuilt: int
    rows_written: int


@router.get("/ticker-changes", response_model=List[TickerChangeProposal])
def ticker_change_proposals(db: Session = Depends(get_db)):
    """Likely ticker changes seen in the accounts' own records, waiting for a person."""
    from app.services.ticker_changes import proposals

    return proposals(db)


@router.post("/ticker-changes", response_model=TickerChangeRecorded)
def confirm_ticker_change(body: TickerChangeIn, db: Session = Depends(get_db)):
    """Record a ticker change (read old trades under the new ticker) and rebuild
    the accounts that traded or held either."""
    from app.services.ticker_changes import record

    try:
        rebuilt = record(db, body.old, body.new, body.on, "confirmed")
    except ValueError as error:
        raise HTTPException(status_code=422, detail=str(error))
    return {"old": body.old.upper(), "new": body.new.upper(), "on": body.on, "accounts_rebuilt": rebuilt}


@router.post("/status/test-alert", response_model=AlertTestResponse)
def send_test_alert():
    """Send a test message through the configured alert channel."""
    if not alerts.configured():
        raise HTTPException(
            status_code=503, detail="No alert channel is configured on the server."
        )
    return {"sent": alerts.send("Achalara: this is a test alert. Alerts are working.")}


logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Weekly snapshot rebuild
# ---------------------------------------------------------------------------


@router.post("/rebuild-performance", response_model=RebuildResult)
def rebuild_performance(
    account_id: str = Query(None, description="Rebuild one account; omit for all"),
    db: Session = Depends(get_db),
):
    """Rebuild the daily valuation rows (``perf.daily_valuation``).

    Replaces every reconstructed row from the trades and price history on
    file. Days captured from the brokerage are kept as captured; only their
    flows and returns are refreshed. Idempotent — safe to run after correcting
    historical trades or loading more price history.
    """
    service = PerformanceBuildService(db)
    try:
        if account_id:
            written = {account_id: service.rebuild_account(account_id)}
        else:
            written = service.rebuild_all()
        return {
            "status": "success",
            "accounts_rebuilt": len(written),
            "rows_written": sum(written.values()),
        }
    except Exception as e:
        logger.error(f"Performance rebuild failed: {e}")
        raise HTTPException(status_code=500, detail=f"Rebuild failed: {str(e)}")


# ---------------------------------------------------------------------------
# Plaid's own answers, for an admin reading a login (never an advisor or client)
# ---------------------------------------------------------------------------


class PlaidLoginRow(BaseModel):
    id: str
    institution: Optional[str] = None
    client_id: Optional[str] = None
    client_name: Optional[str] = None
    status: Optional[str] = None
    status_checked_at: Optional[datetime] = None


class PlaidRawResponse(BaseModel):
    connection_id: str
    institution: Optional[str] = None
    product: str
    account_id: Optional[str] = None
    fetched_at: datetime
    trimmed: Dict[str, int]
    response: Dict[str, Any]


@router.get(
    "/plaid/logins",
    response_model=List[PlaidLoginRow],
    dependencies=[Depends(require_admin)],
)
def plaid_logins(db: Session = Depends(get_db)):
    """Every Plaid login on file (never its access key), so one can be named."""
    return plaid_inspector.logins(db)


@router.get(
    "/plaid/logins/{connection_id}/raw",
    response_model=PlaidRawResponse,
    dependencies=[Depends(require_admin)],
)
def plaid_raw(
    connection_id: str,
    product: str = Query(..., description="accounts, holdings, investment_transactions, transactions or liabilities"),
    days: int = Query(plaid_inspector.DEFAULT_DAYS, description="Window for investment_transactions"),
    rows: int = Query(plaid_inspector.DEFAULT_ROWS, description="Newest rows kept of a long list"),
    account_id: Optional[str] = Query(None, description="Plaid's id for one account, to see only that account"),
    db: Session = Depends(get_db),
):
    """Plaid's own answer for one login, read now: nothing is stored or changed, the
    access key is never returned, and full account and routing numbers are removed."""
    try:
        connection = plaid_inspector.find_login(db, connection_id)
        return plaid_inspector.inspect(
            db, connection, product, days=days, rows=rows, account_id=account_id
        )
    except plaid_inspector.InspectError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)
