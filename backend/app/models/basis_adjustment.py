"""Changes to a holding's cost the custodian reports only on its 1099"""
import uuid

from sqlalchemy import Column, Date, DateTime, ForeignKey, Index, Numeric, String, func

from app.models.base import Base

# The kinds of adjustment, and where one came from.
RETURN_OF_CAPITAL = "return_of_capital"
BASIS_KINDS = (RETURN_OF_CAPITAL,)
FROM_1099 = "1099 supplement"
FROM_CUSTODIAN_FILE = "custodian file"
BASIS_SOURCES = (FROM_1099, FROM_CUSTODIAN_FILE)


class BasisAdjustment(Base):
    """An amount per share off the cost of the shares an account held on a day.

    A return of capital gives back part of what shares cost; the custodian
    lowers their cost by it but reports it only on the 1099 (its supplement,
    or a file), never in the activity a feed sends. ``amount_per_share`` is in
    the shares of ``effective_date``: a later split is applied on reading.

    Read by ``services/tax_lots`` in the brokerage's reading of cost and gain
    only. It changes no cash, no ``realized_gain`` and nothing in ``perf``.
    """

    __tablename__ = "basis_adjustments"
    __table_args__ = (
        Index("ix_basis_adjustments_account_symbol", "account_id", "symbol"),
    )

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    account_id = Column(
        String(36), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    symbol = Column(String(64), nullable=False)
    effective_date = Column(Date, nullable=False)
    kind = Column(String(32), nullable=False, default=RETURN_OF_CAPITAL)
    amount_per_share = Column(Numeric(18, 8), nullable=False)
    source = Column(String(32), nullable=False)
    entered_by_user_id = Column(
        String(36), ForeignKey("users.id", ondelete="SET NULL"), nullable=True
    )
    entered_at = Column(DateTime(timezone=True), nullable=False, default=func.now())
