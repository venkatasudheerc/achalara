"""Cash activity model"""
from sqlalchemy import Column, Date, ForeignKey, Numeric, String, Text, UniqueConstraint
from sqlalchemy.orm import relationship
import uuid
from app.models.base import BaseModel

# Types that are investment income or cost and therefore part of returns.
# Everything else (contributions, withdrawals, transfers) moves cash in or out
# of the account without being a return, and is kept for audit only.
# Margin interest is a cost of the account, like a fee, kept under its own
# name so it can be shown for what it is.
MARGIN_INTEREST = "MARGIN_INTEREST"
INCOME_TYPES = ("DIVIDEND", "INTEREST", "FEE", MARGIN_INTEREST, "WITHHOLDING")

# What a cash row is for tax, as the source said when it was read
# (``cash_activities.tax_kind``). Set by the readers from the row as received,
# so it can be read again from ``brokerage_activities``; NULL for a row read
# before it was kept, or one that is not income (a deposit, a fee). Nothing in
# returns reads it: a capital-gain distribution is a DIVIDEND there.
TAX_KINDS = (
    "qualified",  # a qualified dividend
    "ordinary",  # a dividend the source says is not qualified
    "dividend_unsplit",  # a dividend the source has not split into the two yet
    "cap_gain_lt",  # a fund's long-term capital-gain distribution
    "cap_gain_st",  # a fund's short-term capital-gain distribution
    "return_of_capital",
    "in_lieu",  # a payment in lieu of a dividend (shares lent out)
    "other_income",  # 1099-MISC other income
    "foreign_tax",  # tax withheld
    "interest",
    "margin_interest",
)


class CashActivity(BaseModel):
    """A non-trade money movement in a sleeve: dividends, fees, transfers.

    ``amount`` is signed from the holder's side: positive is cash received
    (dividend, interest), negative is cash paid (fee, tax withheld).
    """

    __tablename__ = "cash_activities"

    id = Column(String(36), primary_key=True, default=lambda: str(uuid.uuid4()))
    sleeve_id = Column(
        String(36), ForeignKey("sleeves.id", ondelete="CASCADE"), nullable=False
    )
    activity_date = Column(Date, nullable=False)
    type = Column(String(20), nullable=False)
    symbol = Column(String(50))
    amount = Column(Numeric(18, 2), nullable=False)
    notes = Column(Text)
    tax_kind = Column(String(20))
    external_id = Column(String(255), nullable=False, index=True)

    __table_args__ = (
        UniqueConstraint(
            "sleeve_id", "external_id", name="uq_cash_activity_sleeve_external"
        ),
    )

    sleeve = relationship("Sleeve", back_populates="cash_activities")

    def __repr__(self):
        return (
            f"<CashActivity(id={self.id}, type={self.type}, "
            f"symbol={self.symbol}, amount={self.amount})>"
        )
