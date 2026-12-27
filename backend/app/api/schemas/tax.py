"""The Tax page's filing question: who files together for a year, and the loss
carried into it. First names only; never an account's name or number."""
from datetime import date, datetime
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


class TaxYearSales(BaseModel):
    """Sales closed in the year, as the custodian reports them on its 1099-B."""

    count: int
    short_term: float
    long_term: float
    disallowed_loss: float  # wash-sale losses moved into other shares' cost
    proceeds: float
    cost: float
    unmarked: int  # index options held over a year end with no year-end price on file


class TaxYearIncome(BaseModel):
    """Cash received or paid in the year, by what the source said each row is for tax."""

    qualified_dividends: float
    ordinary_dividends: float
    dividends_unsplit: float  # dividends the source has not split into qualified and ordinary
    capital_gain_distributions: float
    interest: float
    other_income: float
    return_of_capital: float  # not income: it lowers the shares' cost
    tax_withheld: float  # zero or less
    margin_interest: float  # paid: zero or less
    kind_not_recorded: int  # dividend rows stored before their kind was kept


class TaxYearAccount(BaseModel):
    account_id: str
    account_name: str  # never a full account number
    last_four: Optional[str] = None
    owner: Optional[str] = None  # a first name, for an account that is not the viewer's own
    state: Literal["complete", "provisional", "incomplete"]
    counted: bool  # an incomplete record is left out of the totals
    provisional: bool
    download_from: Optional[date] = None
    sales: TaxYearSales
    income: TaxYearIncome


class TaxYearSoFar(BaseModel):
    """What the accounts on the viewer's return have recorded for the year.
    Facts only: no tax is worked out, and nothing is netted or limited."""

    tax_year: int
    through: date
    year_over: bool
    sales: TaxYearSales
    income: TaxYearIncome
    accounts: List[TaxYearAccount]
    left_out: int  # accounts on the return not added in: their record is incomplete
    hidden: int  # accounts on the return the viewer cannot see: a count only


class TaxAccountRef(BaseModel):
    account_id: str
    account_name: str  # never a full account number
    last_four: Optional[str] = None
    owner: Optional[str] = None  # a first name, for an account that is not the viewer's own


class TaxRecentBuy(TaxAccountRef):
    symbol: str
    date: date
    quantity: float


class TaxBoughtRecently(TaxRecentBuy):
    until: date  # a sale at a loss up to this day is read against the purchase


class TaxLossHolding(TaxAccountRef):
    """A holding of shares or a fund at a loss today, as the custodian states its cost."""

    symbol: str
    quantity: float
    price: float
    price_source: Optional[str] = None  # live, or the custodian's last price
    cost: float
    value: float
    loss: float  # zero or less
    short_term_loss: float  # of lots held a year or less
    long_term_loss: float
    turns_long_term_on: Optional[date] = None  # the first short-term lot's day
    # The custodian's own cost, only where it differs from the lots' by more than a dollar.
    custodian_cost: Optional[float] = None
    bought_recently: Optional[TaxBoughtRecently] = None


class TaxTurning(TaxAccountRef):
    symbol: str
    date: date
    loss: float  # the holding's gain or loss today (positive is a gain)


class TaxLossSale(TaxAccountRef):
    """A sale at a loss in the last 30 days that the custodian still reports."""

    symbol: str
    date: date
    loss: float
    until: date  # a purchase up to this day is read against it
    bought_since: List[TaxRecentBuy]


class TaxLeftOut(TaxAccountRef):
    download_from: Optional[date] = None


class TaxLosses(BaseModel):
    """What the accounts on the viewer's return hold at a loss, the losses still
    carried in shares, and the wash-sale watch. Facts and dates only."""

    as_of: date
    short_term_loss: float
    long_term_loss: float
    carried: float  # wash-sale losses still in the cost of shares held
    holdings: List[TaxLossHolding]
    turning_long_term: List[TaxTurning]
    recent_loss_sales: List[TaxLossSale]
    options_not_priced: int
    left_out: List[TaxLeftOut]
    hidden: int
    spouse_retirement_not_read: bool
