"""The Tax page's filing question: who files together for a year, and the loss
carried into it. First names only; never an account's name or number."""
from datetime import datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

class TaxSpouse(BaseModel):
    """The one person the viewer may file with: their spouse, as both record it."""

    id: str
    first_name: str
    has_login: bool  # without a sign-in they cannot confirm, so cannot be on a joint return


class TaxReturnMemberView(BaseModel):
    client_id: str
    first_name: str
    confirmed: bool
    is_you: bool


class TaxJointReturn(BaseModel):
    """A joint return proposed for the year and not withdrawn."""

    id: str
    in_force: bool  # every member has confirmed it
    proposed_by_you: bool
    members: List[TaxReturnMemberView]


class TaxReturnAccounts(BaseModel):
    """The taxable accounts on the viewer's return: those they can see, and a
    count of those they cannot (never their names or figures)."""

    account_ids: List[str]
    visible: int
    hidden: int


class TaxCarryoverView(BaseModel):
    """The capital loss carried into the year, as entered from the prior return.
    Losses are zero or less."""

    short_term: float
    long_term: float
    note: Optional[str] = None
    entered_at: Optional[datetime] = None
    entered_by: Optional[str] = None  # a first name


class TaxYearResponse(BaseModel):
    tax_year: int
    # False in a staff preview: consent is the person's own, so nothing here can be done for them.
    can_act: bool
    spouse: Optional[TaxSpouse] = None
    joint: Optional[TaxJointReturn] = None
    # "joint" only once a joint return is in force; otherwise the viewer files alone.
    filing: Literal["joint", "own"]
    waiting_for_you: bool  # the spouse proposed one return and the viewer has not confirmed
    can_propose: bool
    cannot_propose: Optional[str] = None  # why not, in plain words, where there is a spouse to ask
    can_confirm: bool
    can_withdraw: bool
    accounts: TaxReturnAccounts
    carryover: Optional[TaxCarryoverView] = None  # None: not entered


class TaxReturnPropose(BaseModel):
    tax_year: int = Field(ge=2000, le=2100)
    partner_id: str


class TaxCarryoverSet(BaseModel):
    tax_year: int = Field(ge=2000, le=2100)
    short_term: float = Field(le=0)
    long_term: float = Field(le=0)
    note: Optional[str] = Field(None, max_length=255)
