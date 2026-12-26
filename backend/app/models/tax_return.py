"""Tax returns: who files together for a year, and the loss carried into it.

Nothing is combined for tax by itself. Sharing an account, being someone's
spouse or owning an account jointly never puts two people on one return: a
joint return exists for a year only once each person on it has confirmed it
with their own sign-in (``TaxReturnService``). With none in force, each person
is on a return of their own, which needs no row.
"""
import uuid

from sqlalchemy import (
    CheckConstraint,
    Column,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import relationship

from app.models.base import BaseModel


def _uuid() -> str:
    return str(uuid.uuid4())


class TaxReturn(BaseModel):
    """A joint return proposed for one tax year. In force once every member has
    confirmed it and nobody has withdrawn it; a withdrawn return is kept."""

    __tablename__ = "tax_returns"

    id = Column(String(36), primary_key=True, default=_uuid)
    tax_year = Column(Integer, nullable=False, index=True)
    proposed_by_user_id = Column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )
    # Set when any member withdraws it; it is then no one's return.
    withdrawn_at = Column(DateTime(timezone=True))

    members = relationship(
        "TaxReturnMember", cascade="all, delete-orphan", back_populates="tax_return"
    )

    @property
    def in_force(self) -> bool:
        return self.withdrawn_at is None and all(
            m.confirmed_at is not None for m in self.members
        )


class TaxReturnMember(BaseModel):
    """One person on a joint return, and whether they have confirmed it."""

    __tablename__ = "tax_return_members"

    return_id = Column(
        String(36),
        ForeignKey("tax_returns.id", ondelete="CASCADE"),
        primary_key=True,
    )
    client_id = Column(
        String(36),
        ForeignKey("clients.id", ondelete="CASCADE"),
        primary_key=True,
        index=True,
    )
    confirmed_at = Column(DateTime(timezone=True))
    # The person's own login: nobody confirms on another's behalf.
    confirmed_by_user_id = Column(
        String(36), ForeignKey("users.id", ondelete="SET NULL")
    )

    tax_return = relationship("TaxReturn", back_populates="members")


class TaxCarryover(BaseModel):
    """The capital loss carried into ``tax_year`` from the return before, as the
    person entered it from that return. Never worked out from earlier years.

    It belongs to a joint return (``return_id``) or to one person filing alone
    (``client_id``), never both. Both amounts are losses: zero or less.
    """

    __tablename__ = "tax_carryovers"
    __table_args__ = (
        CheckConstraint(
            "(return_id IS NULL) != (client_id IS NULL)", name="tax_carryover_one_owner"
        ),
        CheckConstraint(
            "short_term <= 0 AND long_term <= 0", name="tax_carryover_is_a_loss"
        ),
        UniqueConstraint("tax_year", "return_id", name="uq_tax_carryover_return"),
        UniqueConstraint("tax_year", "client_id", name="uq_tax_carryover_client"),
    )

    id = Column(String(36), primary_key=True, default=_uuid)
    tax_year = Column(Integer, nullable=False)  # the year carried into
    return_id = Column(
        String(36), ForeignKey("tax_returns.id", ondelete="CASCADE"), index=True
    )
    client_id = Column(
        String(36), ForeignKey("clients.id", ondelete="CASCADE"), index=True
    )
    short_term = Column(Numeric(18, 2), nullable=False, default=0)
    long_term = Column(Numeric(18, 2), nullable=False, default=0)
    entered_by_user_id = Column(String(36), ForeignKey("users.id", ondelete="SET NULL"))
    entered_at = Column(DateTime(timezone=True))
    note = Column(String(255))
