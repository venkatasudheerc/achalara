"""The client portal: one client's accounts, read together.

Every route answers for the signed-in client (or, for an advisor, the client
named in ``as_client``). Nothing here takes a client id in its path, so the
viewer cannot ask for anyone else's data.
"""
import csv
import io
from contextlib import contextmanager
from datetime import date
from typing import Dict, List, Optional, Sequence, Tuple

from fastapi import APIRouter, Depends, File, HTTPException, Query, Response, UploadFile
from sqlalchemy.orm import Session

from app.api.deps import PortalViewer, get_current_user, portal_viewer
from app.api.schemas.auth import LinkResponse
from app.api.schemas.client import Relative, RelativeCreate, RelativeInvite
from app.models.client import Client
from app.services.auth_service import AuthError, AuthService
from app.api.schemas.insights import InsightsResponse
from app.api.schemas.portal import (
    AccountSharing,
    HandOverRequest,
    HoldForRequest,
    OwnersRequest,
    PeopleResponse,
    ShareRequest,
    PortalAccountSettings,
    PortalAccountUpdate,
    AccountGroupCreate,
    AccountGroupMembers,
    AccountGroupResponse,
    AccountGroupsResponse,
    AccountGroupUpdate,
    PortalAccountsResponse,
    PortalActivityResponse,
    PortalConnectionsResponse,
    PortalHomeResponse,
    PortalOverviewResponse,
    PeriodDrivers,
    PortalPerformanceResponse,
    PortalPositionsResponse,
    PortalRealizedResponse,
    PortalTradesResponse,
    RecordGaps,
    SaleLotMethod,
    SaleLotMethodChange,
)
from app.api.schemas.plaid import (
    PlaidDiscovered,
    PlaidRefreshed,
    PlaidRepaired,
    PlaidConfirm,
    PlaidConfirmed,
    PlaidFound,
    PlaidLinkAvailability,
    PlaidLinkFinish,
    PlaidLinkStart,
)
from app.connectors.plaid_connector import configured as plaid_configured
from app.services.plaid_link_service import PlaidLinkError, PlaidLinkService
from app.api.schemas.imports import ImportCheck, ImportPreview, ImportResult
from app.db.database import get_db
from app.models.account import Account
from app.models.user import User
from app.services.account_import_service import (
    MAX_FILE_BYTES,
    AccountImportError,
    AccountImportService,
)
from app.services.account_health import gap_details
from app.services.account_group_service import AccountGroupService
from app.services.insights.service import InsightService
from app.services.sharing_service import SharingService
from app.services.performance_stats_service import GRAINS
from app.services.period_drivers import PeriodDriversService
from app.services.portal_service import (
    PortalError,
    PortalService,
    update_own_account_settings,
)

router = APIRouter()

_ACCOUNT = Query(None, description="Limit to one account in view")
_ACCOUNTS = Query(
    None, description="Limit to these accounts in view (repeat the parameter for each)"
)
_STRATEGY = Query(None, description="Limit to one strategy")
_TYPE = Query(None, pattern="^(stock|etf|option|fund|other)$", alias="type")
_SYMBOL = Query(None, alias="q", max_length=50, description="Symbol contains")
_FORMAT = Query("json", pattern="^(json|csv)$", alias="format")
_CSV_ROW_LIMIT = 10000


@contextmanager
def _http_errors():
    try:
        yield
    except PortalError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


def _service(
    viewer: PortalViewer, db: Session, account_ids: Optional[List[str]] = None
) -> PortalService:
    """The viewer's portal, narrowed to ``account_ids`` when some are named."""
    return PortalService(db, viewer.client_id, viewer.advisor_user_id).narrow(account_ids)


def _csv(
    filename: str, columns: Sequence[Tuple[str, str]], rows: List[Dict]
) -> Response:
    """``rows`` as a CSV download with ``columns`` given as (header, key)."""
    buffer = io.StringIO()
    writer = csv.writer(buffer)
    writer.writerow([header for header, _ in columns])
    for row in rows:
        writer.writerow(
            ["" if row.get(key) is None else row[key] for _, key in columns]
        )
    return Response(
        content=buffer.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


_PLACE = (("Account", "account_name"), ("Strategy", "strategy_name"))


@router.get("/accounts", response_model=PortalAccountsResponse)
def portal_accounts(
    viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """Whose portal this is, the accounts in view, and each one's strategies."""
    service = _service(viewer, db)
    return {
        "viewer": {
            "client_id": viewer.client_id,
            "name": viewer.name,
            "preview": viewer.preview,
            "is_minor": bool(getattr(db.get(Client, viewer.client_id), "guardian_id", None)),
            "not_shared_with_you": service.not_shared_with_advisor,
        },
        "accounts": service.accounts(),
    }


@router.get("/accounts/{account_id}/record-gaps", response_model=RecordGaps)
def portal_record_gaps(
    account_id: str, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """What is behind an account's health (holdings and cash that differ from the
    institution's record), for any account in view. Asked for only when the
    viewer opens the details."""
    with _http_errors():
        service = _service(viewer, db, [account_id])
    return gap_details(db, service.visible[0][0])


@router.get("/connections", response_model=PortalConnectionsResponse)
def portal_connections(
    viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """Where the viewer's figures come from: their own Plaid logins, and,
    read-only, the logins of others that feed an account in view; each with
    its state, its last refresh and the accounts it feeds with their health."""
    return _service(viewer, db).connections()


@router.get("/insights", response_model=InsightsResponse)
def portal_insights(
    account_ids: Optional[List[str]] = _ACCOUNTS,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """The Dashboard's "Next best action" (things to do, most pressing first;
    a must-do stays in place) and "Insights" (facts about what is held), for the
    accounts in view. Worked out on each read from what the viewer may see:
    nothing is stored, and nothing is built on an account whose record is
    incomplete."""
    with _http_errors():
        service = InsightService(
            _service(viewer, db, account_ids),
            lambda ids: _service(viewer, db, list(ids)),
        )
        return service.respond()


@router.patch("/accounts/{account_id}", response_model=PortalAccountSettings)
def update_own_account(
    account_id: str,
    body: PortalAccountUpdate,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Give an account a name of the viewer's own. Only an owner (or whoever
    linked it, until an owner signs in) may."""
    with _http_errors():
        account = update_own_account_settings(
            db,
            viewer.client_id,
            account_id,
            display_name=body.display_name,
            rename="display_name" in body.model_fields_set,
        )
    return PortalAccountSettings(display_name=account.display_name)


@contextmanager
def _share_errors():
    try:
        yield
    except AuthError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


def _sharing(viewer: PortalViewer, db: Session) -> SharingService:
    return SharingService(db, viewer.client_id)


@router.get("/people", response_model=PeopleResponse)
def portal_people(viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Everyone connected to the viewer, and who sees what."""
    with _share_errors():
        return _sharing(viewer, db).people()


@router.post("/people/notice/dismiss", status_code=204)
def portal_dismiss_notice(viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """The one-time note that earlier visibility became explicit shares."""
    _sharing(viewer, db).dismiss_notice()


@router.post("/people/make-private", status_code=204)
def portal_make_private(viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Remove every share on the accounts the viewer controls: all of them private again."""
    with _share_errors():
        _sharing(viewer, db).unshare_all()


@router.get("/accounts/{account_id}/sharing", response_model=AccountSharing)
def portal_account_sharing(account_id: str, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    with _share_errors():
        return _sharing(viewer, db).sharing(account_id)


@router.post("/accounts/{account_id}/shares", response_model=AccountSharing)
def portal_share_account(account_id: str, body: ShareRequest, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Let a person (or the viewer's advisor) view the account, read-only."""
    with _share_errors():
        return _sharing(viewer, db).share(account_id, body.person_id, body.advisor)


@router.delete("/accounts/{account_id}/shares", response_model=AccountSharing)
def portal_unshare_account(
    account_id: str,
    person_id: Optional[str] = None,
    advisor: bool = False,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    with _share_errors():
        return _sharing(viewer, db).unshare(account_id, person_id, advisor)


@router.put("/accounts/{account_id}/owners", response_model=AccountSharing)
def portal_set_owners(account_id: str, body: OwnersRequest, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Change who owns the account. The new owner needs no acceptance."""
    with _share_errors():
        return _sharing(viewer, db).set_owners(account_id, body.owner_ids, body.keep_view)


@router.put("/accounts/{account_id}/held-for", response_model=AccountSharing)
def portal_hold_for(account_id: str, body: HoldForRequest, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Hold the account for a minor (custodial), or stop."""
    with _share_errors():
        return _sharing(viewer, db).hold_for(account_id, body.minor_id)


@router.post("/accounts/{account_id}/hand-over", response_model=AccountSharing)
def portal_hand_over(account_id: str, body: HandOverRequest, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Give a custodial account to the minor it is held for; they need a sign-in."""
    with _share_errors():
        return _sharing(viewer, db).hand_over(account_id, body.keep_view)


@router.delete("/accounts/{account_id}/shared-with-me", status_code=204)
def portal_stop_seeing(account_id: str, viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """Hide an account shared with the viewer, without telling its owner."""
    with _share_errors():
        _sharing(viewer, db).stop_seeing(account_id)


@router.get("/relatives", response_model=List[Relative])
def portal_relatives(viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)):
    """The viewer's spouse and minors."""
    from app.api.routes.clients import _relatives

    return _relatives(db, viewer.client_id)


@router.post("/relatives/{relative_id}/invite", response_model=LinkResponse, status_code=201)
def portal_invite_relative(
    relative_id: str,
    body: RelativeInvite,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """A sign-in link for one's own spouse or minor, to pass on or email."""
    service = AuthService(db)
    if relative_id not in {c.id for c, _ in service.relatives(viewer.client_id)}:
        raise HTTPException(status_code=404, detail="Not your spouse or minor")
    try:
        token, record = service.invite_client(relative_id, body.email)
    except AuthError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)
    from app.api.routes.auth import _link

    return _link(token, record)


@router.post("/relatives", response_model=Relative, status_code=201)
def portal_add_relative(
    body: RelativeCreate,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Add one's own spouse or a minor as a new client (with one's advisor).
    Their login comes from an invite, as any client's does."""
    try:
        relative = AuthService(db).add_relative(viewer.client_id, body.name, body.relation, body.email)
    except AuthError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)
    return Relative(id=relative.id, name=relative.name, email=relative.email,
                    relation=body.relation, has_login=False)


def _groups(viewer: PortalViewer, db: Session) -> AccountGroupService:
    """The viewer's groups. An advisor previewing a client sees and may change
    them exactly as the client can."""
    return AccountGroupService(db, viewer.client_id)


@router.get("/groups", response_model=AccountGroupsResponse)
def portal_groups(
    viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """The client's own named groups of accounts, in their chosen order."""
    return {"groups": _groups(viewer, db).list()}


@router.post("/groups", response_model=AccountGroupResponse, status_code=201)
def portal_create_group(
    body: AccountGroupCreate,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """A new group, optionally with its accounts. Names are unique per client."""
    with _http_errors():
        return _groups(viewer, db).create(body.name, body.account_ids)


@router.patch("/groups/{group_id}", response_model=AccountGroupResponse)
def portal_update_group(
    group_id: str,
    body: AccountGroupUpdate,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Rename a group or move it in the list."""
    with _http_errors():
        return _groups(viewer, db).update(
            group_id, body.name, body.position
        )


@router.put("/groups/{group_id}/accounts", response_model=AccountGroupResponse)
def portal_set_group_accounts(
    group_id: str,
    body: AccountGroupMembers,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Replace the group's accounts. Each must be an account the client can see."""
    with _http_errors():
        return _groups(viewer, db).set_accounts(group_id, body.account_ids)


@router.delete("/groups/{group_id}", status_code=204)
def portal_delete_group(
    group_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Remove a group. Its accounts are not touched."""
    with _http_errors():
        _groups(viewer, db).delete(group_id)
    return Response(status_code=204)


@router.get("/home", response_model=PortalHomeResponse)
def portal_home(
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """The home page: value and the day's change at live prices, this year's
    return against the benchmark, where the money is, the largest holdings,
    and what is worth knowing (options about to expire, losses still carried,
    holdings about to become long-term, a holding that dominates)."""
    with _http_errors():
        return _service(viewer, db, account_ids).home(account_id)


@router.get("/overview", response_model=PortalOverviewResponse)
def portal_overview(
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Home: value, this year's return and gain, each account by strategy,
    the value over time, and recent activity."""
    with _http_errors():
        return _service(viewer, db, account_ids).overview(account_id)


@router.get("/positions", response_model=PortalPositionsResponse)
def portal_positions(
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    security_type: Optional[str] = _TYPE,
    query: Optional[str] = _SYMBOL,
    live: bool = Query(
        True,
        description="Show holdings at the market's current price where one can "
        "be had. False shows the custodian's last reported prices.",
    ),
    output: str = _FORMAT,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Open positions, one row per holding per strategy.

    What is held and what it cost are the custodian's. Prices are the market's
    current ones unless ``live`` is false; a holding with no live quote keeps
    the custodian's price.
    """
    with _http_errors():
        result = _service(viewer, db, account_ids).positions(
            account_id, strategy_id, security_type, query, live
        )
    if output == "csv":
        return _csv(
            "positions.csv",
            (
                ("Symbol", "symbol"),
                *_PLACE,
                ("Type", "security_type"),
                ("Quantity", "quantity"),
                ("Average cost per share", "avg_cost"),
                ("Shares per unit", "multiplier"),
                ("Price", "price"),
                ("Price from", "price_source"),
                ("Cost", "cost_basis"),
                ("Market value", "market_value"),
                ("Unrealised gain", "unrealized_gain"),
            ),
            result["positions"],
        )
    return result


@router.get("/trades", response_model=PortalTradesResponse)
def portal_trades(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    action: Optional[str] = Query(None, pattern="^(?i:buy|sell)$"),
    security_type: Optional[str] = _TYPE,
    query: Optional[str] = _SYMBOL,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    output: str = _FORMAT,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Trades, newest first, with totals for everything the filters match."""
    as_csv = output == "csv"
    with _http_errors():
        result = _service(viewer, db, account_ids).trades(
            start_date,
            end_date,
            account_id,
            strategy_id,
            action,
            security_type,
            query,
            0 if as_csv else skip,
            _CSV_ROW_LIMIT if as_csv else limit,
        )
    if as_csv:
        return _csv(
            "trades.csv",
            (
                ("Date", "trade_date"),
                ("Symbol", "symbol"),
                ("Action", "action"),
                ("Option ended", "event"),
                ("Type", "security_type"),
                ("Quantity", "quantity"),
                ("Shares per unit", "multiplier"),
                ("Price per share", "price"),
                ("Amount", "amount"),
                ("Commission", "commission"),
                *_PLACE,
            ),
            result["trades"],
        )
    return result


@router.get("/activity", response_model=PortalActivityResponse)
def portal_activity(
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    show: str = Query("all", pattern="^(all|trades|money|income|charges)$"),
    action: Optional[str] = Query(None, pattern="^(?i:buy|sell)$"),
    security_type: Optional[str] = _TYPE,
    query: Optional[str] = _SYMBOL,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=500),
    output: str = _FORMAT,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Trades and the cash that moved (deposits, withdrawals, transfers,
    dividends, interest, charges), newest first, with totals for everything
    the filters match."""
    as_csv = output == "csv"
    with _http_errors():
        result = _service(viewer, db, account_ids).activity(
            start_date,
            end_date,
            account_id,
            strategy_id,
            show,
            action,
            security_type,
            query,
            0 if as_csv else skip,
            _CSV_ROW_LIMIT if as_csv else limit,
        )
    if as_csv:
        return _csv(
            "activity.csv",
            (
                ("Date", "date"),
                ("Activity", "label"),
                ("Symbol", "symbol"),
                ("Detail", "detail"),
                ("Quantity", "quantity"),
                ("Shares per unit", "multiplier"),
                ("Price per share", "price"),
                ("Amount", "amount"),
                *_PLACE,
            ),
            result["rows"],
        )
    return result


@router.get("/realized", response_model=PortalRealizedResponse)
def portal_realized(
    start_date: Optional[date] = Query(None, description="Closed on or after"),
    end_date: Optional[date] = Query(None, description="Closed on or before"),
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    term: Optional[str] = Query(None, pattern="^(short|long)$"),
    security_type: Optional[str] = _TYPE,
    result: Optional[str] = Query(None, pattern="^(gain|loss)$"),
    query: Optional[str] = _SYMBOL,
    grain: str = Query(
        "month", pattern="^(month|quarter)$", description="How `periods` is cut"
    ),
    output: str = _FORMAT,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Closed positions and their realised gains, newest first."""
    with _http_errors():
        payload = _service(viewer, db, account_ids).realized(
            start_date,
            end_date,
            account_id,
            strategy_id,
            term,
            security_type,
            result,
            query,
            grain,
        )
    if output == "csv":
        return _csv(
            "realised-gains.csv",
            (
                ("Symbol", "symbol"),
                ("Type", "security_type"),
                ("Option ended", "event"),
                ("Opened", "opened_at"),
                ("Closed", "closed_at"),
                ("Days held", "days_held"),
                ("Quantity", "quantity"),
                ("Shares per unit", "multiplier"),
                ("Entry price per share", "entry_price"),
                ("Exit price per share", "exit_price"),
                ("Cost", "cost"),
                ("Proceeds", "proceeds"),
                ("Short-term gain / loss", "short_term_gain"),
                ("Long-term gain / loss", "long_term_gain"),
                ("Wash sale loss disallowed", "disallowed_loss"),
                ("Gain / loss", "realized_gain"),
                *_PLACE,
            ),
            payload["positions"],
        )
    return payload


@router.get("/performance/drivers", response_model=PeriodDrivers)
def portal_period_drivers(
    start_date: date = Query(...),
    end_date: date = Query(...),
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """What drove one period's gain or loss, as the Performance tab's row shows it."""
    with _http_errors():
        return PeriodDriversService(_service(viewer, db, account_ids)).drivers(
            start_date, end_date, account_id, strategy_id
        )


@router.get("/performance", response_model=PortalPerformanceResponse)
def portal_performance(
    account_id: Optional[str] = _ACCOUNT,
    account_ids: Optional[List[str]] = _ACCOUNTS,
    strategy_id: Optional[str] = _STRATEGY,
    start_date: Optional[date] = Query(None),
    end_date: Optional[date] = Query(None),
    grain: str = Query("month", description="day | week | month | quarter | year"),
    benchmark: Optional[str] = Query(
        None, description="A code from the response's `benchmarks`; SPX when left out"
    ),
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Returns for a window: a summary, the cumulative lines against the
    chosen benchmark, every month of the record, and rows by period."""
    if grain not in GRAINS:
        raise HTTPException(
            status_code=422, detail=f"grain must be one of {', '.join(GRAINS)}"
        )
    with _http_errors():
        payload = _service(viewer, db, account_ids).performance(
            account_id, strategy_id, start_date, end_date, grain, benchmark
        )
    return {**payload, "grain": grain}


# ----------------------------------------------------------------------
# Upload and import: a client adds a custodian's file to an account they own
# ----------------------------------------------------------------------


def _own_account(viewer: PortalViewer, db: Session, account_id: str) -> Account:
    """An account the viewer owns; shared accounts are read-only. An advisor
    previewing a client sees and may use exactly what the client does: the
    advisor may import into any client's account in any case."""
    account = (
        db.query(Account)
        .filter(Account.id == account_id, Account.client_id == viewer.client_id)
        .first()
    )
    if account is None:
        raise HTTPException(status_code=404, detail="Account not found")
    return account


def _import(viewer, db, account_id: str, file: UploadFile, write: bool):
    account = _own_account(viewer, db, account_id)
    content = file.file.read(MAX_FILE_BYTES + 1)
    service = AccountImportService(db)
    try:
        if write:
            return service.apply(account, file.filename or "", content)
        return service.preview(account, file.filename or "", content)
    except AccountImportError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


@router.get("/accounts/{account_id}/imports/check", response_model=Optional[ImportCheck])
def portal_holdings_check(
    account_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Whether one of the client's own accounts agrees with the custodian's
    record, and if not, from which date a report should be downloaded."""
    return AccountImportService(db).holdings_check(_own_account(viewer, db, account_id))


@router.post("/accounts/{account_id}/imports/preview", response_model=ImportPreview)
def portal_import_preview(
    account_id: str,
    file: UploadFile = File(..., description="The custodian's activity report or Achalara's template"),
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """What the file would add to one of the client's own accounts. Nothing is written."""
    return _import(viewer, db, account_id, file, write=False)


@router.post("/accounts/{account_id}/imports", response_model=ImportResult)
def portal_import(
    account_id: str,
    file: UploadFile = File(..., description="The same file as the preview"),
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Add what the file holds that is not on file to one of the client's own
    accounts, rebuild its history and check its holdings."""
    return _import(viewer, db, account_id, file, write=True)


@router.put(
    "/accounts/{account_id}/sales/{sale_id}/lot-method", response_model=SaleLotMethod
)
def portal_set_sale_lot_method(
    account_id: str,
    sale_id: str,
    body: SaleLotMethodChange,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Which lots one sale of the viewer's own account closed (FIFO or MinTax), as
    the brokerage's lot details say: no feed sends it. Only the brokerage's reading
    of the lots changes (realised gains as reported, wash sales); cash and returns
    do not. An admin or advisor previewing may do what the client can."""
    from app.services import lot_methods

    account = _own_account(viewer, db, account_id)
    try:
        sale = lot_methods.set_for_sale(db, account, sale_id, body.method, user.id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Sale not found")
    setter = db.get(User, sale.lot_method_set_by_id) if sale.lot_method_set_by_id else None
    return SaleLotMethod(
        sale_id=sale.id,
        lot_method=sale.lot_method or account.cost_basis_method,
        lot_method_set_by=setter.name.split(" ")[0] if setter else None,
        lot_method_set_at=sale.lot_method_set_at,
    )


# ----------------------------------------------------------------------
# Linking with Plaid: the client links their own institution logins (an
# advisor previewing does exactly what the client can)
# ----------------------------------------------------------------------


@contextmanager
def _plaid_errors():
    try:
        yield
    except PlaidLinkError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


@router.get("/links/plaid", response_model=PlaidLinkAvailability)
def portal_plaid_availability(
    viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """Whether linking with Plaid is offered, and how many logins the plan has left."""
    service = PlaidLinkService(db)
    return {"available": plaid_configured(), "logins_left": service.logins_left()}


@router.post("/links/plaid/start", response_model=PlaidLinkStart)
def portal_plaid_start(
    viewer: PortalViewer = Depends(portal_viewer), db: Session = Depends(get_db)
):
    """A token that opens Plaid Link for this client."""
    with _plaid_errors():
        return PlaidLinkService(db).start(viewer.client_id)


@router.post("/links/plaid/finish", response_model=PlaidFound)
def portal_plaid_finish(
    body: PlaidLinkFinish,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Keep the login Plaid Link made, and say what each of its accounts may be."""
    with _plaid_errors():
        return PlaidLinkService(db).finish(viewer.client_id, body.public_token)


@router.post("/links/plaid/refresh", response_model=PlaidRefreshed)
def portal_plaid_refresh(
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Bring the viewer's own linked accounts up to date now, as the morning
    refresh would. A login refreshed in the last few minutes is left alone."""
    with _plaid_errors():
        return PlaidLinkService(db).refresh_mine(viewer.client_id)


@router.post("/links/plaid/discover", response_model=PlaidDiscovered)
def portal_plaid_discover_all(
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Check each of the viewer's own logins for accounts not seen before. Known
    accounts are never touched; new ones wait to be chosen."""
    with _plaid_errors():
        return PlaidLinkService(db).discover_mine(viewer.client_id)


@router.post("/links/plaid/{connection_id}/discover", response_model=PlaidFound)
def portal_plaid_discover(
    connection_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """One login checked for accounts not seen before, with what is proposed for each."""
    with _plaid_errors():
        return PlaidLinkService(db).discover(viewer.client_id, connection_id)


@router.post("/links/plaid/{connection_id}/repair", response_model=PlaidLinkStart)
def portal_plaid_repair(
    connection_id: str,
    select_accounts: bool = False,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """A token that opens Plaid Link to sign in again to one of the viewer's
    logins; with ``select_accounts``, also to share accounts it does not share yet."""
    with _plaid_errors():
        return PlaidLinkService(db).repair_start(viewer.client_id, connection_id, select_accounts)


@router.post("/links/plaid/{connection_id}/repaired", response_model=PlaidRepaired)
def portal_plaid_repaired(
    connection_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """After signing in again: the login's state, and its accounts brought up to date."""
    with _plaid_errors():
        return PlaidLinkService(db).repaired(viewer.client_id, connection_id)


@router.get("/links/plaid/{connection_id}", response_model=PlaidFound)
def portal_plaid_found(
    connection_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """A linked login's accounts, each with what is proposed for it."""
    with _plaid_errors():
        return PlaidLinkService(db).found(viewer.client_id, connection_id)


@router.post("/links/plaid/{connection_id}/confirm", response_model=PlaidConfirmed)
def portal_plaid_confirm(
    connection_id: str,
    body: PlaidConfirm,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Link, add or skip each account as chosen; new and linked ones get their first pull."""
    with _plaid_errors():
        return PlaidLinkService(db).confirm(
            viewer.client_id, connection_id, [c.model_dump() for c in body.choices]
        )
