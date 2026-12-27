"""Client portal schemas. Percentages are decimal fractions (0.05 = 5%)."""
from datetime import date, datetime
from typing import List, Literal, Optional

from pydantic import BaseModel, Field

from app.api.schemas.imports import ImportDifference


class PortalViewerResponse(BaseModel):
    client_id: str
    name: str
    preview: bool  # an admin or advisor looking at this client's portal
    # A minor sees only their own accounts and cannot add family members.
    is_minor: bool = False
    # An advisor's preview: accounts the client has not shared with the advisor.
    not_shared_with_you: int = 0


class PortalSleeve(BaseModel):
    sleeve_id: str
    strategy_id: str
    strategy_name: str


class AccountHealth(BaseModel):
    # complete | provisional (recent transactions still posting) | incomplete
    # (a transaction is missing: figures built on it are not to be trusted)
    state: str
    reasons: List[str] = []
    # Where a download from the institution should start to repair it.
    download_from: Optional[date] = None


class CashGap(BaseModel):
    """The last day the institution's cash and the history's disagreed."""

    last_differed: date
    custodian_cash: float
    our_cash: float
    # The institution's less ours: what a missing movement would have to add up to.
    difference: float


class RecordGaps(BaseModel):
    """What is behind an account's health, asked for from the screen on request."""

    account_id: str
    holdings_as_of: Optional[date] = None
    # Holdings that differ on the latest recorded day (shares the institution
    # holds against what the trades add up to).
    holdings: List[ImportDifference] = []
    first_differed: Optional[date] = None
    last_agreed: Optional[date] = None
    cash: Optional[CashGap] = None
    # What the start of the history could not be worked back from.
    opening: List[str] = []


class CardDetails(BaseModel):
    """A credit card's limits and what is due, as its institution last reported
    them through Plaid. Any figure may be missing: institutions send different
    things, and a card with nothing owed has no payment due."""

    credit_limit: Optional[float] = None
    available_credit: Optional[float] = None
    cash_advance_limit: Optional[float] = None
    minimum_payment: Optional[float] = None
    next_payment_due_date: Optional[date] = None
    last_payment_amount: Optional[float] = None
    last_payment_date: Optional[date] = None
    last_statement_balance: Optional[float] = None
    is_overdue: Optional[bool] = None
    as_of: datetime  # when the institution last reported them


class PendingTotals(BaseModel):
    """Bank or card transactions the institution has not posted yet: not in
    the balance, the activity's totals or the record until they post."""

    money_in: float
    money_out: float  # as a positive figure
    count: int


class PortalAccount(BaseModel):
    id: str
    client_id: str  # the owner; not the viewer when ``shared``
    owner_name: str
    name: str  # the custodian's name, without any full account number
    # The owner's own name for it, shown in place of ``name`` when set.
    display_name: Optional[str] = None
    number_last4: Optional[str] = None
    shared: bool
    # taxable | retirement | kids | cash | checking | savings | credit_card |
    # mortgage | car_loan | loan: chosen when added, else read from its name
    kind: str
    owed: bool = False  # a card or loan: its value is what is owed, negative
    # taxable | deferred | tax_free (account_tax.py); None for a card or loan
    tax_treatment: Optional[Literal["taxable", "deferred", "tax_free"]] = None
    institution: Optional[str] = None
    # Every owner (joint accounts have several), and the minor it is held for.
    owners: List["AccountPerson"] = []
    held_for: Optional[str] = None
    # Its Plaid login needs the owner to sign in again (repair it with
    # /portal/links/plaid/{login_id}/repair); login_id is set only for the owner.
    needs_sign_in: bool = False
    login_id: Optional[str] = None
    health: Optional[AccountHealth] = None
    # The account now: holdings at live prices, options and cash as the custodian
    # last reported them; what the Holdings view's account tile shows.
    value: Optional[float] = None
    priced_at: Optional[datetime] = None  # when the live prices were fetched
    # The custodian's last reported day: its total, of which cash.
    recorded_value: Optional[float] = None
    cash: Optional[float] = None
    as_of: Optional[date] = None
    # A plan whose balance Plaid sent newer than its holdings: the difference,
    # included in ``value``, not yet in the holdings of ``as_of``. None otherwise.
    not_in_holdings: Optional[float] = None
    # A bank, card or loan account: when the balance in ``value`` was read (the
    # latest refresh). Its recorded days (``as_of``) can be days behind. None otherwise.
    balance_at: Optional[datetime] = None
    source: Optional[str] = None  # the institution the figures come from
    synced_at: Optional[datetime] = None  # its last transactions sync
    card: Optional[CardDetails] = None  # a credit card's limits and what is due
    # A bank account's balance with what is pending (what can be spent now),
    # as the institution last reported it. Not in ``value`` or the record.
    available: Optional[float] = None
    pending: Optional[PendingTotals] = None  # set only when something is pending
    sleeves: List[PortalSleeve] = []


class PortalConnection(BaseModel):
    """One Plaid login feeding accounts in view. Never carries its access key."""

    id: str
    institution: Optional[str] = None
    # sharing | needs_sign_in | consent_ending (within 30 days) | stopped
    state: str
    # The viewer's own login, which only they can sign in to again; another's
    # (a spouse's, a shared account's owner's) is shown read-only.
    own: bool
    owner_name: Optional[str] = None
    consent_expires_at: Optional[datetime] = None
    disabled_at: Optional[datetime] = None  # since when it stopped sharing
    status_checked_at: Optional[datetime] = None  # its last morning check
    last_refreshed_at: Optional[datetime] = None  # its accounts' last sync
    accounts: List[PortalAccount] = []  # only the accounts in view it feeds
    # Accounts the login shares that the owner has not yet added or left out
    # (own logins only; 0 for another's).
    waiting_accounts: int = 0


class PortalConnectionsResponse(BaseModel):
    connections: List[PortalConnection]
    needs_sign_in: int  # the viewer's own logins waiting on them


class AccountPerson(BaseModel):
    id: str
    name: str


class PortalAccountUpdate(BaseModel):
    """What an account's owner may change: a name of their own. A field left
    out is left as it is; an empty name clears it. Sharing has its own routes."""

    display_name: Optional[str] = Field(None, max_length=200)


class PortalAccountSettings(BaseModel):
    display_name: Optional[str] = None


class PortalAccountsResponse(BaseModel):
    viewer: PortalViewerResponse
    accounts: List[PortalAccount]


class AccountGroupResponse(BaseModel):
    """One of the client's own named groups of accounts."""

    id: str
    name: str
    position: int
    account_ids: List[str]


class AccountGroupsResponse(BaseModel):
    groups: List[AccountGroupResponse]


class AccountGroupCreate(BaseModel):
    name: str = Field(min_length=1, max_length=80)
    account_ids: List[str] = []


class AccountGroupUpdate(BaseModel):
    name: Optional[str] = Field(None, min_length=1, max_length=80)
    position: Optional[int] = Field(None, ge=0)


class AccountGroupMembers(BaseModel):
    account_ids: List[str]


class RowPlace(BaseModel):
    """Where a row sits: its account, and the strategy it is held under."""

    account_id: str
    account_name: str
    shared: bool
    sleeve_id: str
    strategy_id: str
    strategy_name: str


class PortalPosition(RowPlace):
    symbol: str
    security_type: str  # stock | etf | option | other
    # What the security is called, from the app's copy of market data's names;
    # None for an option or while market data has no name for it.
    name: Optional[str] = None
    quantity: float
    avg_cost: Optional[float] = None  # per share; None when the cost is not known
    multiplier: int = 1  # shares per unit of quantity: 100 for an option contract
    price: Optional[float] = None  # None when there is no price (options)
    # live: the market's current price. custodian: its last reported price,
    # kept where there is no live quote. None with no price at all.
    price_source: Optional[str] = None
    # Since the previous close, when the price is live.
    day_change: Optional[float] = None
    day_change_pct: Optional[float] = None
    cost_basis: Optional[float] = None
    market_value: Optional[float] = None
    unrealized_gain: Optional[float] = None
    unrealized_gain_pct: Optional[float] = None
    is_short: bool
    # Where the holding sits in the 11 sectors, from the app's copy of market data's
    # classification. sector: a stock with a sector (``sector`` and ``sector_code``
    # name it); fund: an ETF or fund, which has none; unclassified: a stock market
    # data has no sector for. None for an option.
    sector_group: Optional[str] = None
    sector: Optional[str] = None
    sector_code: Optional[str] = None


class OptionsCombined(BaseModel):
    """The custodian's value for the options listed without a price, together."""

    count: int
    market_value: float
    cost_basis: float  # premiums; negative for options written
    unrealized_gain: float


class AccountBalance(BaseModel):
    """What an account holds beyond its priced holdings, as the custodian
    last reported it. Holdings plus these is the custodian's account total."""

    account_id: str
    as_of: date
    # The settlement fund and anything kept beside it (a margin account's credits
    # and debits); negative when money is borrowed.
    cash_value: Optional[float] = None
    # The custodian's value for options its record left unlisted, together;
    # None with none, or once its contracts are listed one by one.
    options_value: Optional[float] = None
    # A plan's balance Plaid sent newer than its holdings, less the day's total: a
    # contribution or price move not yet itemised. In the account's value; never recorded.
    not_in_holdings: Optional[float] = None
    # What those options cost (negative for premiums received), from the trade
    # history; value less this is their unrealised gain. None when not known.
    options_cost: Optional[float] = None


class PortalPositionsResponse(BaseModel):
    as_of: Optional[date] = None  # the custodian's holdings: quantity and cost
    # When the live prices shown were fetched; None when none are live.
    live_prices_at: Optional[datetime] = None
    count: int
    unpriced_count: int  # listed without a price of their own
    total_market_value: float
    total_cost_basis: float
    total_unrealized_gain: float
    total_unrealized_gain_pct: Optional[float] = None
    # Counted in the totals above when present.
    options: Optional[OptionsCombined] = None
    # Cash and options by account; not part of the totals above.
    account_balances: List[AccountBalance] = []
    positions: List[PortalPosition]


class PortalTrade(RowPlace):
    id: str
    trade_date: date
    symbol: str
    action: str  # BUY | SELL
    # assigned | expired when the row is an option ending that way, at no price
    event: Optional[str] = None
    security_type: str
    quantity: float
    price: float  # per share, also for an option
    multiplier: int = 1  # shares per unit of quantity: 100 for an option contract
    amount: float  # quantity x price x multiplier
    commission: float


class TradesAccount(BaseModel):
    """One account's share of the trades the filters match."""

    account_id: str
    account_name: str
    shared: bool
    total: int
    bought: float
    sold: float


class PortalTradesResponse(BaseModel):
    total: int
    skip: int
    limit: int
    bought: float
    sold: float
    net_invested: float
    # Each account with a matching trade, whatever page ``trades`` is on.
    accounts: List[TradesAccount] = []
    trades: List[PortalTrade]


class ActivityRow(RowPlace):
    """One thing that happened: a trade, or cash that moved."""

    id: str
    date: date
    # trade | deposit | withdrawal | transfer | dividend | interest |
    # margin_interest | fee | withholding | other
    kind: str
    label: str  # the row in a word or two: Bought, Deposit, Transfer in
    detail: Optional[str] = None  # the custodian's description, tidied
    symbol: Optional[str] = None
    # The rest describe a trade and are empty on a cash row.
    action: Optional[str] = None
    event: Optional[str] = None
    security_type: Optional[str] = None
    quantity: Optional[float] = None
    price: Optional[float] = None
    multiplier: Optional[int] = None
    # A trade's value, unsigned. A cash row's amount, signed: money arriving
    # in the account is positive.
    amount: float


class ActivityFigures(BaseModel):
    total: int  # rows matched
    trades: int
    bought: float
    sold: float
    money_in: float  # deposits and transfers in
    money_out: float  # withdrawals and transfers out, as a positive figure
    income: float  # dividends and interest
    charges: float  # margin interest, fees and tax withheld, positive


class ActivityAccount(ActivityFigures):
    account_id: str
    account_name: str
    shared: bool
    pending: int = 0  # transactions not posted yet; not in the figures


class PendingActivityRow(BaseModel):
    """A bank or card transaction not posted yet: shown, never counted."""

    id: str
    account_id: str
    account_name: str
    shared: bool
    date: date
    amount: float  # signed: money arriving is positive
    detail: Optional[str] = None  # the institution's description, tidied


class PortalActivityResponse(ActivityFigures):
    skip: int
    limit: int
    net_invested: float
    # Each account with a matching row, whatever page ``rows`` is on.
    accounts: List[ActivityAccount] = []
    rows: List[ActivityRow]
    # Not posted yet, newest first; not in any figure above. Only where money
    # rows are shown and nothing narrows to trades or a symbol.
    pending: List[PendingActivityRow] = []


class PortalClosedLot(RowPlace):
    symbol: str
    security_type: str
    # assigned | expired for an option that ended that way. An assigned option
    # shows no gain: its premium is carried by the shares that changed hands.
    # marked: an index option still open at a year end, valued on that day.
    event: Optional[str] = None
    opened_at: Optional[date] = None
    closed_at: date
    days_held: Optional[int] = None
    # short (a year or less) | long | mixed: an index option, whose gain is
    # 60% long-term and 40% short-term whatever the time held.
    term: str
    quantity: Optional[float] = None
    multiplier: int = 1  # shares per unit of quantity: 100 for an option contract
    entry_price: Optional[float] = None  # per share, net of commission
    exit_price: Optional[float] = None
    # As the brokerage reports the lot. ``cost`` includes any earlier loss a
    # wash sale carried into these shares; ``disallowed_loss`` is the part of
    # this lot's loss carried into the shares that replaced it.
    cost: float
    proceeds: float
    disallowed_loss: float = 0
    short_term_gain: float = 0
    long_term_gain: float = 0
    realized_gain: float  # proceeds less cost, plus the disallowed loss
    realized_gain_pct: Optional[float] = None
    # wash | mark | unmarked | index_option | written_option | return_of_capital
    adjustments: List[str] = []
    # Whose reading a wash sale on this lot is: "law", or "custodian" where
    # the custodian applies one the law is less settled on. None: no wash sale.
    wash_rule: Optional[str] = None
    # The sale that closed the lot, and the method it closed lots by (FIFO or
    # MIN_TAX), as the brokerage ran it. Set from the account's method when the
    # sale was stored, or by a person from the brokerage's lot details, who is
    # named (first name) with when; both None when it was not set by hand.
    sale_id: Optional[str] = None
    lot_method: Optional[Literal["FIFO", "MIN_TAX"]] = None
    lot_method_set_by: Optional[str] = None
    lot_method_set_at: Optional[datetime] = None


class SaleLotMethodChange(BaseModel):
    """Which lots a sale closed, as the brokerage's lot details say."""

    method: Literal["FIFO", "MIN_TAX"]


class SaleLotMethod(BaseModel):
    sale_id: str
    lot_method: Literal["FIFO", "MIN_TAX"]
    lot_method_set_by: Optional[str] = None
    lot_method_set_at: Optional[datetime] = None


class GainFigures(BaseModel):
    """Capital gains, and the income received, over one slice of the dates.
    ``realized`` is short-term plus long-term; income is never part of it."""

    count: int  # closed lots
    short_term: float
    long_term: float
    realized: float
    disallowed_loss: float
    dividends: float
    interest: float  # received
    margin_interest: float = 0  # paid on money borrowed; negative


class GainPeriod(GainFigures):
    period_start: date
    period_end: date


class GainSleeve(GainFigures):
    sleeve_id: str
    strategy_id: str
    strategy_name: str


class GainAccount(GainFigures):
    account_id: str
    account_name: str
    shared: bool
    sleeves: List[GainSleeve]


class PortalRealizedResponse(BaseModel):
    count: int
    net_realized: float
    short_term: float
    long_term: float
    gains: float
    losses: float
    cost: float = 0
    proceeds: float = 0
    disallowed_loss: float = 0
    # Received over the same dates; follows the dates, account and strategy
    # filters only. Not part of ``net_realized``.
    dividends: float = 0
    interest: float = 0
    margin_interest: float = 0  # paid on money borrowed; negative
    years: List[int]
    periods: List[GainPeriod] = []  # by month or quarter, newest first
    accounts: List[GainAccount] = []
    positions: List[PortalClosedLot]


class MonthFigure(BaseModel):
    year: int
    month: int
    twr_pct: Optional[float] = None


class PortalSummary(BaseModel):
    start: date
    end: date
    opening_value: float
    closing_value: float
    cash_value: Optional[float] = None
    net_flow: float
    flow_in: float = 0  # money added in the window
    flow_out: float = 0  # money taken out in the window
    # What accounts joining the record brought with them: inside net_flow, so
    # never a gain, but not a deposit. Shown as "Added to the record".
    brought: float = 0
    gain: float
    twr_pct: Optional[float] = None
    mwr_pct: Optional[float] = None  # None for a single strategy
    benchmark_return_pct: Optional[float] = None
    # Set when the benchmark's price history starts after the window does:
    # its return (and the excess) is then measured from this date.
    benchmark_from: Optional[date] = None
    excess_return_pct: Optional[float] = None
    is_provisional: bool
    best_month: Optional[MonthFigure] = None
    worst_month: Optional[MonthFigure] = None
    months_up: int = 0
    months_total: int = 0


class CumulativePoint(BaseModel):
    date: date
    twr: Optional[float] = None
    mwr: Optional[float] = None
    benchmark: Optional[float] = None
    value: Optional[float] = None  # what it was worth that day


class PortalMonth(MonthFigure):
    is_provisional: bool


class PortalYear(BaseModel):
    year: int
    twr_pct: Optional[float] = None
    is_provisional: bool


class PortalPeriod(BaseModel):
    period_start: date
    period_end: date
    opening_value: float
    closing_value: float
    net_flow: float
    flow_in: float = 0
    flow_out: float = 0
    brought: float = 0  # accounts joining the record; inside net_flow, not a deposit
    gain: float
    twr_pct: Optional[float] = None
    twr_ytd_pct: Optional[float] = None
    benchmark_return_pct: Optional[float] = None
    excess_return_pct: Optional[float] = None
    is_provisional: bool
    # Whether the period moved enough for its drivers to be said (period_drivers.worth_explaining).
    explain: bool = False


class PeriodDriver(BaseModel):
    """One part of a period's gain or loss."""

    kind: str  # holding | options | income | costs | untraced
    label: str
    amount: float
    why: str = ""  # what happened: "fell 13%; bought 1,700 at $5.00", "3 contracts expired"


class PeriodDrivers(BaseModel):
    """What drove a period's gain or loss: a lead of a few words, the parts worth
    naming (``lines``) and every part (``drivers``)."""

    period_start: date
    period_end: date
    gain: float
    explain: bool  # False: a flat period, not explained
    available: bool  # False: the holdings are not recorded for these dates (``reason``)
    reason: Optional[str] = None
    summary: Optional[str] = None  # the lead: "Mostly BULL."
    lines: List[PeriodDriver]  # what pushed the same way first, then what pulled the other way
    drivers: List[PeriodDriver]


class BenchmarkChoice(BaseModel):
    code: str
    name: str
    # A fund's closes include its dividends; an index level leaves them out.
    includes_dividends: bool


class PortalPerformanceResponse(BaseModel):
    first_date: Optional[date] = None
    as_of: Optional[date] = None
    includes_cash: bool
    # The benchmark compared with, and those that may be chosen.
    benchmark: str
    benchmarks: List[BenchmarkChoice] = []
    grain: str
    summary: Optional[PortalSummary] = None
    series: List[CumulativePoint]
    months: List[PortalMonth]
    years: List[PortalYear]
    periods: List[PortalPeriod]


class OverviewSleeve(PortalSleeve):
    value: Optional[float] = None
    twr_pct: Optional[float] = None
    gain: Optional[float] = None


class OverviewAccount(BaseModel):
    id: str
    client_id: str
    name: str
    number_last4: Optional[str] = None
    shared: bool
    value: Optional[float] = None
    cash: Optional[float] = None
    twr_pct: Optional[float] = None  # year to date
    gain: Optional[float] = None  # year to date
    sleeves: List[OverviewSleeve]


class ValuePoint(BaseModel):
    date: date
    value: float


class ActivityItem(BaseModel):
    date: date
    kind: str  # BUY | SELL | DIVIDEND | INTEREST | FEE | WITHHOLDING
    symbol: Optional[str] = None
    quantity: Optional[float] = None
    amount: float
    account_name: str


class HomeHolding(BaseModel):
    symbol: str
    value: float
    day_change: Optional[float] = None  # today's move in dollars
    day_change_pct: Optional[float] = None
    share: Optional[float] = None  # of the total value, cash included


class HomeAllocation(BaseModel):
    kind: str  # stock | etf | option | other | cash
    value: float
    share: Optional[float] = None


class ExpiringOption(BaseModel):
    symbol: str
    account_name: str
    underlying: str
    kind: str  # put | call
    strike: float
    expiry: date
    days: int
    contracts: float
    written: bool
    underlying_price: Optional[float] = None
    # Positive when the shares are above the strike; None with no live price.
    above_strike_pct: Optional[float] = None


class TurningLongTerm(BaseModel):
    symbol: str
    date: date  # when its oldest short-term shares pass one year held


class PortalHomeResponse(BaseModel):
    """The home page. Value and the day's change are at live prices; the
    year's figures run through ``record_through``, the custodian's last day."""

    as_of: Optional[date] = None  # the custodian's holdings
    live_prices_at: Optional[datetime] = None
    record_through: Optional[date] = None
    is_provisional: bool
    total_value: float
    day_change: Optional[float] = None
    day_change_pct: Optional[float] = None
    ytd_twr_pct: Optional[float] = None
    benchmark: str
    benchmark_ytd_pct: Optional[float] = None
    excess_ytd_pct: Optional[float] = None
    # Over the whole record, which starts on ``first_date``.
    first_date: Optional[date] = None
    since_start_twr_pct: Optional[float] = None
    max_drawdown_pct: Optional[float] = None  # largest fall from a high; negative
    allocation: List[HomeAllocation]
    cash_value: Optional[float] = None
    income_ytd: float  # dividends and interest
    realized_ytd: float
    realized_short_ytd: float
    realized_long_ytd: float
    added_ytd: Optional[float] = None  # deposits less withdrawals
    holdings_count: int
    top_holdings: List[HomeHolding]
    # The holdings that moved the total most today, in dollars; up to three each.
    movers_up: List[HomeHolding] = []
    movers_down: List[HomeHolding] = []
    expiring_options: List[ExpiringOption]
    carried_losses: float  # wash-sale losses in the cost of shares still held
    turning_long_term: List[TurningLongTerm]
    concentrated: List[HomeHolding]


class PortalOverviewResponse(BaseModel):
    as_of: Optional[date] = None
    includes_cash: bool
    total_value: Optional[float] = None
    cash_value: Optional[float] = None
    ytd_twr_pct: Optional[float] = None
    ytd_gain: Optional[float] = None
    ytd_realized: float
    is_provisional: bool
    accounts: List[OverviewAccount]
    timeseries: List[ValuePoint]
    recent: List[ActivityItem]


class SharingPerson(BaseModel):
    kind: str  # person | advisor
    id: str
    name: str
    level: str = "view"


class AccountOwnerOut(BaseModel):
    id: str
    name: str
    has_login: bool


class AccountSharing(BaseModel):
    account_id: str
    name: str
    can_manage: bool
    owners: List[AccountOwnerOut]
    held_for: Optional[AccountPerson] = None
    shared_with: List[SharingPerson]
    advisor: Optional[AccountPerson] = None


class ShareRequest(BaseModel):
    person_id: Optional[str] = None
    advisor: bool = False


class OwnersRequest(BaseModel):
    owner_ids: List[str]
    keep_view: bool = True


class HoldForRequest(BaseModel):
    minor_id: Optional[str] = None


class HandOverRequest(BaseModel):
    keep_view: bool = True


class PersonRow(BaseModel):
    id: str
    name: str
    relation: str
    group: str  # family | others
    has_login: bool
    is_minor: bool
    you_share: int
    shares_with_you: int
    own_together: int
    you_hold_for: int


class AdvisorRow(BaseModel):
    id: str
    name: str
    you_share: int
    not_shared: int


class OwnAccountRow(BaseModel):
    id: str
    name: str
    owners: List[str]
    owner_ids: List[str] = []
    seen_by: List[str]
    seen_by_ids: List[str] = []
    advisor_sees: bool = False


class SharedWithYouRow(BaseModel):
    id: str
    name: str
    owner: str
    level: str


class PeopleResponse(BaseModel):
    people: List[PersonRow]
    advisor: Optional[AdvisorRow] = None
    notice: bool
    your_accounts: List[OwnAccountRow]
    shared_with_you: List[SharedWithYouRow]
