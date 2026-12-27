"""The Tax page's filing question, under ``/api/v1/portal/tax``.

Guarded by ``portal_viewer`` like the rest of the portal. Reading is the same
for a staff preview as for the client; every write needs the client's own
sign-in (``TaxReturnService._own_sign_in``), so a preview is refused with 403.
"""
from contextlib import contextmanager
from decimal import Decimal

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy.orm import Session

from app.api.deps import PortalViewer, get_current_user, portal_viewer
from app.api.schemas.tax import TaxCarryoverSet, TaxReturnPropose, TaxLosses, TaxYearResponse, TaxYearSoFar
from app.db.database import get_db
from app.models.user import User
from app.services.tax_return_service import TaxReturnError, TaxReturnService
from app.services.tax_losses_service import TaxLossesService
from app.services.tax_year_service import TaxYearService

router = APIRouter()

_YEAR = Query(..., ge=2000, le=2100, description="The tax year")


@contextmanager
def _errors():
    try:
        yield
    except TaxReturnError as error:
        raise HTTPException(status_code=error.status_code, detail=error.detail)


def _service(viewer: PortalViewer, db: Session) -> TaxReturnService:
    return TaxReturnService(db, viewer.client_id, viewer.advisor_user_id)


def _view(viewer: PortalViewer, db: Session, year: int) -> dict:
    return _service(viewer, db).view(year, can_act=not viewer.preview)


@router.get("/returns", response_model=TaxYearResponse)
def tax_return(
    year: int = _YEAR,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """Who the viewer files with for the year, the accounts on it and the carried loss."""
    return _view(viewer, db, year)


@router.get("/so-far", response_model=TaxYearSoFar)
def tax_year_so_far(
    year: int = _YEAR,
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """What the accounts on the viewer's return have recorded for the year, as the custodians report it."""
    return TaxYearService(db, viewer.client_id, viewer.advisor_user_id).so_far(year)


@router.get("/losses", response_model=TaxLosses)
def tax_losses(
    viewer: PortalViewer = Depends(portal_viewer),
    db: Session = Depends(get_db),
):
    """What the accounts on this year's return hold at a loss today, and the wash-sale watch."""
    return TaxLossesService(db, viewer.client_id, viewer.advisor_user_id).losses()


@router.post("/returns", response_model=TaxYearResponse, status_code=201)
def propose_tax_return(
    body: TaxReturnPropose,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Propose one return for the year with the viewer's spouse."""
    with _errors():
        _service(viewer, db).propose(user, body.tax_year, body.partner_id)
    return _view(viewer, db, body.tax_year)


@router.post("/returns/{return_id}/confirm", response_model=TaxYearResponse)
def confirm_tax_return(
    return_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The viewer's own confirmation of a joint return."""
    with _errors():
        joint = _service(viewer, db).confirm(user, return_id)
    return _view(viewer, db, joint.tax_year)


@router.post("/returns/{return_id}/withdraw", response_model=TaxYearResponse)
def withdraw_tax_return(
    return_id: str,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """End a joint return, proposed or in force: each is then on their own."""
    with _errors():
        joint = _service(viewer, db).withdraw(user, return_id)
    return _view(viewer, db, joint.tax_year)


@router.put("/carryover", response_model=TaxYearResponse)
def set_tax_carryover(
    body: TaxCarryoverSet,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """The capital loss carried into the year, as the prior return states it."""
    with _errors():
        _service(viewer, db).set_carryover(
            user, body.tax_year, Decimal(str(body.short_term)), Decimal(str(body.long_term)),
            body.note,
        )
    return _view(viewer, db, body.tax_year)


@router.delete("/carryover", response_model=TaxYearResponse)
def clear_tax_carryover(
    year: int = _YEAR,
    viewer: PortalViewer = Depends(portal_viewer),
    user: User = Depends(get_current_user),
    db: Session = Depends(get_db),
):
    """Back to "not entered"."""
    with _errors():
        _service(viewer, db).clear_carryover(user, year)
    return _view(viewer, db, year)
