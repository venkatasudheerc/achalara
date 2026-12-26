"""Trade model"""
from sqlalchemy import (
    Column,
    String,
    Text,
    Numeric,
    Date,
    DateTime,
    Integer,
    ForeignKey,
    CheckConstraint,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship
import uuid
from app.models.base import BaseModel


class Trade(BaseModel):
    """Individual trade transaction"""

    __tablename__ = "trades"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    sleeve_id = Column(
        String(36), ForeignKey("sleeves.id", ondelete="CASCADE"), nullable=False
    )
    trade_date = Column(Date, nullable=False)
    # Wide enough for exchange-prefixed tickers ("NYSEARCA:VOO") and the
    # longer identifiers aggregators can return.
    symbol = Column(String(50), nullable=False)
    action = Column(String(10), nullable=False)  # BUY or SELL
    # 8 decimal places: brokerages report fractional shares from dividend
    # reinvestment well below the 6 places this previously allowed, and
    # silently truncating them corrupts cost basis.
    quantity = Column(Numeric(18, 8), nullable=False)
    price = Column(Numeric(15, 6), nullable=False)
    commission = Column(Numeric(15, 6), default=0)
    # Text, not String(500): broker-supplied descriptions are unbounded.
    notes = Column(Text)
    google_sheet_row_id = Column(String(255), unique=True)
    # Source-derived idempotency key (see connectors/models.NormalizedTrade).
    # Nullable because trades predating it — and any created directly via the
    # API rather than ingestion — have none. Uniqueness is scoped per sleeve so
    # the same trade legitimately appearing in two sleeves is not blocked.
    external_id = Column(String(255), nullable=True, index=True)
    # What kind of security this is (ETF, STOCK, ADR, ...), as the source
    # reported it. NULL for sources that do not say (CSV, Sheets, manual).
    security_type = Column(String(20), nullable=True)
    # For a sale: which lots the brokerage closed, FIFO or MIN_TAX, as it was set
    # when the sale was made. A brokerage fixes this at settlement and never
    # changes it, so a sale keeps its own: it is set from the account's method
    # when the sale is stored (``stamp_lot_methods``) and changing the account's
    # method later moves only sales made after. None (a purchase, or a sale
    # stored before this was kept) reads as the account's method.
    lot_method = Column(String(10), nullable=True)
    # Who set ``lot_method`` by hand, and when (from the brokerage's lot details,
    # which no feed sends). Both empty: it is the account's method as it was when
    # the sale was stored. A by-hand change from the command line has a time and
    # no login.
    lot_method_set_by_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    lot_method_set_at = Column(DateTime(timezone=True))
    # Where this trade came in its day, among the same symbol's trades of the
    # same side, as the brokerage's lot details show it (1 first). No source
    # gives a time of day, so trades of one day are otherwise read in the order
    # they were stored; the order decides which of two same-day purchases a
    # sale closes and which one a wash sale's loss goes into. Set by hand only
    # (``set-day-order``), with when; None is the order stored.
    day_position = Column(Integer, nullable=True)
    day_position_set_at = Column(DateTime(timezone=True))

    __table_args__ = (
        CheckConstraint("action IN ('BUY', 'SELL')", name="valid_action"),
        CheckConstraint("quantity > 0", name="positive_quantity"),
        # Zero is a real price: an option that expires or is assigned leaves
        # the account for nothing.
        CheckConstraint("price >= 0", name="non_negative_price"),
        CheckConstraint(
            "lot_method IS NULL OR lot_method IN ('FIFO', 'MIN_TAX')", name="valid_lot_method"
        ),
        CheckConstraint("day_position IS NULL OR day_position > 0", name="positive_day_position"),
        UniqueConstraint("sleeve_id", "external_id", name="uq_trade_sleeve_external"),
    )

    sleeve = relationship("Sleeve", back_populates="trades")

    def __repr__(self):
        return f"<Trade(id={self.id}, symbol={self.symbol}, action={self.action}, qty={self.quantity})>"



from sqlalchemy import event, select  # noqa: E402
from sqlalchemy.orm import Session  # noqa: E402


@event.listens_for(Session, "before_flush")
def stamp_lot_methods(session, flush_context, instances):
    """A sale stored without a method takes its account's, as the account is set
    now: a brokerage fixes the method of each sale when it is made, so a later
    change of the account's method must never reach it."""
    sales = [
        t for t in session.new
        if isinstance(t, Trade) and t.action == "SELL" and t.lot_method is None and t.sleeve_id
    ]
    if not sales:
        return
    from app.models.account import Account
    from app.models.sleeve import Sleeve

    with session.no_autoflush:
        methods = dict(
            session.execute(
                select(Sleeve.id, Account.cost_basis_method)
                .join(Account, Account.id == Sleeve.account_id)
                .where(Sleeve.id.in_({t.sleeve_id for t in sales}))
            ).all()
        )
    for sale in sales:
        sale.lot_method = methods.get(sale.sleeve_id)
