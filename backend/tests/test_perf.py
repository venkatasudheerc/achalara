"""The perf schema: daily valuation, recording a day, statistics and the report.

Offline. Statistics are checked against hand-worked figures on daily rows
written directly; the build and a recorded day are checked end to end on an
account fed through the Plaid reader (``_fed_account``).
"""
from datetime import date, timedelta
from decimal import Decimal

import pytest

from app.models.account import Account
from app.models.client import Client
from app.models.perf import CorporateAction, DailyHolding, DailyPrice, DailyValuation
from app.models.sleeve import Sleeve
from app.models.strategy import Strategy
from app.models.trade import Trade
from app.connectors import plaid_reader
from app.connectors.models import NormalizedPosition
from app.services.connection_service import ConnectionService
from app.models.brokerage_connection import (
    BrokerageAccount,
    BrokerageActivity,
    BrokerageConnection,
)
from app.services.corporate_actions import (
    adjusted_trades,
    carry_exchange_costs,
    record_splits,
)
from app.services.daily_capture_service import DailyCaptureService
from app.services.performance_build_service import (
    PerformanceBuildService,
    dietz_factor,
    last_market_day,
)
from app.services.performance_stats_service import PerformanceStatsService
from app.services.portfolio_calculation import PortfolioCalculationService

D = Decimal


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


def _weekdays(start: date, count: int):
    days, cursor = [], start
    while len(days) < count:
        if cursor.weekday() < 5:
            days.append(cursor)
        cursor += timedelta(days=1)
    return days


def _account(db, name="Acct", email=None) -> Account:
    owner = Client(name=name, email=email or f"{name.lower()}@example.com")
    db.add(owner)
    db.flush()
    account = Account(client_id=owner.id, name=name)
    db.add(account)
    db.commit()
    return account


def _rows(db, account, values, flows=None, start=date(2025, 1, 6)):
    """Daily account rows with these closing values and net deposits."""
    flows = flows or {}
    previous = D(0)
    for index, day in enumerate(_weekdays(start, len(values))):
        total = D(str(values[index]))
        net = D(str(flows.get(index, 0)))
        flow_in, flow_out = max(net, D(0)), max(-net, D(0))
        db.add(
            DailyValuation(
                account_id=account.id,
                as_of_date=day,
                securities_value=total,
                cash_value=D(0),
                total_value=total,
                flow_in=flow_in,
                flow_out=flow_out,
                return_factor=dietz_factor(previous, total, flow_in, flow_out),
                basis="reconstructed",
            )
        )
        previous = total
    db.commit()


def _sleeve(db, account, strategy_name="S", method="FIFO") -> Sleeve:
    strategy = Strategy(name=strategy_name)
    db.add(strategy)
    db.flush()
    sleeve = Sleeve(
        account_id=account.id, strategy_id=strategy.id, accounting_method=method
    )
    db.add(sleeve)
    db.commit()
    return sleeve


def _trade(db, sleeve, day, action, qty, price, symbol="ABC"):
    db.add(
        Trade(
            sleeve_id=sleeve.id,
            trade_date=day,
            symbol=symbol,
            action=action,
            quantity=D(str(qty)),
            price=D(str(price)),
            commission=D(0),
        )
    )
    db.commit()


def _closes(db, symbol, start, closes):
    for day, close in zip(_weekdays(start, len(closes)), closes):
        db.add(
            DailyPrice(
                symbol=symbol, price_date=day, close=D(str(close)), source="webull"
            )
        )
    db.commit()


# ---------------------------------------------------------------------------
# The day's return
# ---------------------------------------------------------------------------


def test_dietz_counts_a_deposit_at_mid_day():
    # 1,000 grows to 1,650 on a day 500 is added: 150 gained on 1,250 at work.
    assert dietz_factor(D(1000), D(1650), D(500), D(0)) == D("1.12")


def test_dietz_has_no_return_without_capital():
    assert dietz_factor(D(0), D(0), D(0), D(0)) is None


def test_dietz_survives_a_day_of_heavy_turnover():
    # Mid-day weighting leaves no base here; the day is still measurable.
    factor = dietz_factor(D(100), D(0), D(0), D(210))
    assert factor == D("2.1")


# ---------------------------------------------------------------------------
# Statistics, on hand-worked daily rows
# ---------------------------------------------------------------------------


def test_period_returns_chain_their_days(db):
    account = _account(db)
    # +10%, flat, -5%, then +2% with no flows.
    _rows(db, account, [1000, 1100, 1100, 1045, 1065.9], flows={0: 1000})
    stats = PerformanceStatsService(db)
    series = stats.daily(account_ids=[account.id])

    days = stats.periods(series, "day")
    weeks = stats.periods(series, "week")

    assert [round(d["twr_pct"], 6) for d in days[1:]] == [0.1, 0.0, -0.05, 0.02]
    # One calendar week: its return is its days chained.
    assert len(weeks) == 1
    assert weeks[0]["twr_pct"] == pytest.approx(1.1 * 0.95 * 1.02 - 1)
    assert weeks[0]["opening_value"] == 0.0
    assert weeks[0]["closing_value"] == 1065.9
    assert weeks[0]["net_flow"] == 1000.0
    assert weeks[0]["gain"] == pytest.approx(65.9)
    assert days[-1]["twr_cumulative_pct"] == pytest.approx(weeks[0]["twr_pct"])


def test_months_and_quarters_agree_with_the_days(db):
    account = _account(db)
    values = [10000 * (1.001**n) for n in range(130)]  # about six months
    _rows(db, account, values, flows={0: 10000}, start=date(2025, 1, 2))
    stats = PerformanceStatsService(db)
    series = stats.daily(account_ids=[account.id])

    def chained(grain):
        growth = 1.0
        for period in stats.periods(series, grain):
            growth *= 1 + period["twr_pct"]
        return growth - 1

    total = values[-1] / values[0] - 1
    for grain in ("day", "week", "month", "quarter", "year"):
        assert chained(grain) == pytest.approx(total, abs=1e-6)


def test_a_deposit_is_not_a_gain(db):
    account = _account(db)
    _rows(db, account, [1000, 1000, 6000, 6000], flows={0: 1000, 2: 5000})
    stats = PerformanceStatsService(db)

    (week,) = stats.periods(stats.daily(account_ids=[account.id]), "week")

    assert week["twr_pct"] == pytest.approx(0.0)
    assert week["net_flow"] == 6000.0
    assert week["gain"] == pytest.approx(0.0)
    assert week["mwr_pct"] == pytest.approx(0.0, abs=1e-6)


def test_drawdown_and_risk_statistics(db):
    account = _account(db)
    # Up to a peak of 1,200, down to 900 (-25%), back to 1,260.
    _rows(db, account, [1000, 1200, 1080, 900, 1260], flows={0: 1000})
    stats = PerformanceStatsService(db)

    figures = stats.statistics(stats.daily(account_ids=[account.id]))
    risk = figures["risk"]

    assert risk["max_drawdown"] == pytest.approx(-0.25)
    assert risk["max_drawdown_date"] == date(2025, 1, 9)
    assert risk["max_drawdown_start"] == date(2025, 1, 7)
    assert risk["max_drawdown_recovered"] == date(2025, 1, 10)
    assert figures["returns"]["inception"] == pytest.approx(0.26)
    # Daily returns 20%, -10%, -16.67%, 40% (the funding day returns nothing).
    returns = [0.0, 0.2, -0.1, 900 / 1080 - 1, 0.4]
    mean = sum(returns) / 5
    expected = (sum((r - mean) ** 2 for r in returns) / 4) ** 0.5 * 252**0.5
    assert risk["volatility"] == pytest.approx(expected)
    assert figures["ending_value"] == 1260.0
    assert figures["activity"]["inception"]["gain"] == pytest.approx(260.0)


def test_returns_over_a_year_are_annualised(db):
    account = _account(db)
    days = 2 * 261  # two years of weekdays
    values = [1000 * (1.21 ** (n / (days - 1))) for n in range(days)]
    _rows(db, account, values, flows={0: 1000}, start=date(2023, 1, 2))
    stats = PerformanceStatsService(db)

    figures = stats.statistics(stats.daily(account_ids=[account.id]))

    # 21% over two years is 10% a year.
    assert figures["returns"]["inception"] == pytest.approx(0.10, abs=0.002)
    assert figures["activity"]["inception"]["ending_value"] == pytest.approx(1210.0)


def test_a_client_is_its_accounts_added_together_not_averaged(db):
    first = _account(db, "First")
    second = _account(db, "Second")
    # 1,000 doubles; 9,000 stands still. Together: 10,000 -> 11,000.
    _rows(db, first, [1000, 2000], flows={0: 1000})
    _rows(db, second, [9000, 9000], flows={0: 9000})
    stats = PerformanceStatsService(db)

    series = stats.daily(account_ids=[first.id, second.id])
    (week,) = stats.periods(series, "week")

    assert week["twr_pct"] == pytest.approx(0.10)
    assert week["closing_value"] == 11000.0


# ---------------------------------------------------------------------------
# Reconstruction from trades and prices
# ---------------------------------------------------------------------------


def test_a_holding_is_valued_each_day_from_its_price_history(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1, 1, 1])  # the market calendar
    _closes(db, "ABC", start, [100, 110, 99, 121])
    _trade(db, sleeve, start, "BUY", 10, 100)

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))

    rows = (
        db.query(DailyValuation)
        .filter(DailyValuation.sleeve_id == sleeve.id)
        .order_by(DailyValuation.as_of_date)
        .all()
    )
    assert [float(r.securities_value) for r in rows] == [1000.0, 1100.0, 990.0, 1210.0]
    assert float(rows[0].flow_in) == 1000.0
    assert [round(float(r.return_factor), 4) for r in rows[1:]] == [1.1, 0.9, 1.2222]
    assert {r.basis for r in rows} == {"reconstructed"}
    assert all(r.unpriced_value == 0 for r in rows)


def test_adjusted_prices_are_tied_to_what_was_actually_paid(db):
    # The history is on a later split-and-dividend basis: closes near 25 for a
    # share that traded at 100. Only its movement is used.
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1])
    _closes(db, "ABC", start, [25, 27.5])
    _trade(db, sleeve, start, "BUY", 10, 100)

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 7))

    values = [
        float(r.securities_value)
        for r in db.query(DailyValuation)
        .filter(DailyValuation.sleeve_id == sleeve.id)
        .order_by(DailyValuation.as_of_date)
    ]
    assert values == [1000.0, 1100.0]


def test_an_assignment_at_the_strike_does_not_set_the_price(db):
    # Puts assigned: 1,000 shares delivered at 109 on a day they closed at 66.
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 10, 27)
    _closes(db, "SPY", start, [1, 1, 1, 1, 1, 1])
    _closes(db, "XYZ", start, [120, 120, 70, 68, 66, 67])
    put = "XYZ251031P00109000"
    _trade(db, sleeve, date(2025, 10, 28), "SELL", 10, 55, symbol=put)
    _trade(db, sleeve, date(2025, 10, 31), "BUY", 10, 0, symbol=put)
    _trade(db, sleeve, date(2025, 10, 31), "BUY", 1000, 109, symbol="XYZ")

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 11, 3))

    rows = {
        r.as_of_date: r
        for r in db.query(DailyValuation).filter(DailyValuation.sleeve_id == sleeve.id)
    }
    # Worth what the market says on the day and after, not what was paid.
    assert float(rows[date(2025, 10, 31)].securities_value) == 66000.0
    assert float(rows[date(2025, 11, 3)].securities_value) == 67000.0


def test_a_security_with_no_history_is_carried_at_its_last_trade(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1, 1])
    _trade(db, sleeve, start, "BUY", 5, 40, symbol="~DELISTED CORP")

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 8))

    rows = db.query(DailyValuation).filter(DailyValuation.sleeve_id == sleeve.id).all()
    assert {float(r.securities_value) for r in rows} == {200.0}
    assert {float(r.unpriced_value) for r in rows} == {200.0}


# ---------------------------------------------------------------------------
# Splits
# ---------------------------------------------------------------------------


def test_trades_before_a_split_are_read_in_todays_shares(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    _trade(db, sleeve, date(2024, 5, 31), "BUY", 4, 1000)
    _trade(db, sleeve, date(2024, 6, 21), "SELL", 40, 120)
    db.add(
        CorporateAction(
            symbol="ABC",
            effective_date=date(2024, 6, 10),
            action_type="SPLIT",
            ratio=D(10),
            source="brokerage",
        )
    )
    db.commit()

    views = adjusted_trades(db, db.query(Trade).order_by(Trade.trade_date).all())
    positions = PortfolioCalculationService(db).calculate_positions(sleeve.id)

    assert (views[0].quantity, views[0].price) == (D(40), D(100))
    # The cash the trade moved is unchanged.
    assert views[0].quantity * views[0].price == D(4000)
    # Sold in full: no phantom short, and the gain is 40 x (120 - 100).
    assert positions["open"] == []
    assert positions["unmatched_sells"] == 0
    assert positions["closed"][0]["realized_gain"] == D(800)
    # The stored trade is untouched.
    assert db.query(Trade).filter(Trade.action == "BUY").one().quantity == D(4)


def _rename(db, old, new, day):
    db.add(CorporateAction(symbol=old, new_symbol=new, effective_date=day, action_type="RENAME",
                           ratio=D(1), source="manual"))
    db.commit()


def test_trades_before_a_ticker_change_are_read_under_the_new_symbol(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    _trade(db, sleeve, date(2025, 3, 3), "BUY", 10, 50, symbol="OLD")
    _trade(db, sleeve, date(2025, 7, 1), "SELL", 10, 60, symbol="NEW")
    _trade(db, sleeve, date(2025, 3, 3), "BUY", 5, 20, symbol="XYZ")
    _rename(db, "OLD", "NEW", date(2025, 6, 2))

    views = adjusted_trades(db, db.query(Trade).order_by(Trade.trade_date, Trade.symbol).all())
    positions = PortfolioCalculationService(db).calculate_positions(sleeve.id)

    assert [v.symbol for v in views] == ["NEW", "XYZ", "NEW"]
    # Bought as one ticker, sold as the other: one holding, closed, no short.
    assert positions["unmatched_sells"] == 0
    assert [p["symbol"] for p in positions["open"]] == ["XYZ"]
    assert positions["closed"][0]["realized_gain"] == D(100)
    assert db.query(Trade).filter(Trade.action == "BUY", Trade.symbol == "OLD").count() == 1


def test_a_ticker_that_changes_back_is_followed_in_order():
    from app.services.corporate_actions import current_symbol

    changes = {"NEW": [(date(2023, 6, 1), "OLD")], "OLD": [(date(2025, 6, 2), "NEW")]}
    assert current_symbol("NEW", date(2023, 1, 5), changes)[0] == "NEW"  # OLD, then NEW again
    assert current_symbol("OLD", date(2024, 1, 5), changes)[0] == "NEW"
    assert current_symbol("NEW", date(2025, 9, 1), changes)[0] == "NEW"
    assert current_symbol("XYZ", date(2025, 9, 1), changes) == ("XYZ", date(2025, 9, 1))


def test_an_opening_is_worked_back_across_a_ticker_change(db):
    """Held as NEW today, bought as OLD in the history: the shares held before
    the history are the difference, not a short of OLD."""
    from app.services.opening_position import OpeningPositionService

    ba = _fed_account(
        db, [_deposit("d1", 10000, "2026-01-05"), _buy("b1", "s-abc", 40, 100, "2026-01-06")],
        6000.0, through=date(2026, 1, 8),
    )
    db.add(DailyHolding(account_id=ba.account_id, as_of_date=date(2026, 1, 8), symbol="ABD",
                        quantity=D(100), price=D(100), market_value=D(10000),
                        sleeve_id=ba.default_sleeve_id))
    db.commit()

    before = OpeningPositionService(db).refresh(ba.account_id)
    assert "ABC works back to -40 shares" in before.problems

    _rename(db, "ABC", "ABD", date(2026, 1, 7))
    after = OpeningPositionService(db).refresh(ba.account_id)
    assert after.problems == []
    assert after.shares["ABD"].quantity == D(60)


def test_a_day_recorded_with_no_holdings_listed_anchors_the_opening(db):
    """An account of options and cash lists no holdings; its recorded day still
    says no shares are held, so shares sold in the history were held before it."""
    from app.services.opening_position import OpeningPositionService

    sale = {"investment_transaction_id": "s1", "account_id": "a", "type": "sell", "subtype": "sell",
            "date": "2026-01-07", "security_id": "s-abc", "quantity": -10, "price": 100,
            "amount": -1000, "fees": 0, "name": "Sell"}
    ba = _fed_account(db, [sale], 1500.0, through=date(2026, 1, 8))
    db.query(DailyValuation).filter(DailyValuation.account_id == ba.account_id,
                                    DailyValuation.as_of_date == date(2026, 1, 8)).delete()
    db.add(DailyValuation(account_id=ba.account_id, as_of_date=date(2026, 1, 8), securities_value=D(0),
                          cash_value=D(1500), total_value=D(1500), basis="observed"))
    db.commit()

    opening = OpeningPositionService(db).refresh(ba.account_id)
    assert opening.problems == []
    assert opening.shares["ABC"].quantity == D(10)


def test_value_is_continuous_across_a_split(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2024, 6, 6)
    _closes(db, "SPY", start, [1, 1, 1, 1])
    # Split-adjusted, as the source delivers: no jump on the split day.
    _closes(db, "ABC", start, [100, 101, 102, 103])
    _trade(db, sleeve, start, "BUY", 4, 1000)
    db.add(
        CorporateAction(
            symbol="ABC",
            effective_date=date(2024, 6, 10),
            action_type="SPLIT",
            ratio=D(10),
            source="brokerage",
        )
    )
    db.commit()

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2024, 6, 11))

    values = [
        float(r.securities_value)
        for r in db.query(DailyValuation)
        .filter(DailyValuation.sleeve_id == sleeve.id)
        .order_by(DailyValuation.as_of_date)
    ]
    assert values == [4000.0, 4040.0, 4080.0, 4120.0]


# ---------------------------------------------------------------------------
# A recorded day
# ---------------------------------------------------------------------------


@pytest.fixture
def no_live_prices(monkeypatch):
    """Performance never asks the market-data source for a current price."""
    from app.services import performance_service

    monkeypatch.setattr(performance_service.WebullConnector, "is_configured", lambda self: False)

SECURITIES = {
    "s-abc": {"security_id": "s-abc", "ticker_symbol": "ABC", "type": "equity"},
    "s-xyz": {"security_id": "s-xyz", "ticker_symbol": "XYZ", "type": "etf"},
}


def _deposit(row_id, amount, settled):
    return {"investment_transaction_id": row_id, "account_id": "a", "type": "cash",
            "subtype": "deposit", "date": settled, "amount": -amount, "quantity": 0,
            "price": 0, "fees": 0, "name": "Deposit"}


def _buy(row_id, symbol_id, quantity, price, settled):
    return {"investment_transaction_id": row_id, "account_id": "a", "type": "buy",
            "subtype": "buy", "date": settled, "security_id": symbol_id, "quantity": quantity,
            "price": price, "amount": quantity * price, "fees": 0, "name": "Buy"}


def _fed_account(db, rows, cash_now, routes=None, through=date(2026, 1, 5)):
    """An account fed by Plaid: its rows read and ingested as a refresh does,
    with the institution's cash now."""
    owner = Client(name="Fed", email="fed@example.com")
    strategy = Strategy(name="Fed strategy")
    db.add_all([owner, strategy])
    db.flush()
    account = Account(client_id=owner.id, name="Fed — Brokerage Account")
    db.add(account)
    db.flush()
    sleeve = Sleeve(account_id=account.id, strategy_id=strategy.id)
    db.add(sleeve)
    login = BrokerageConnection(client_id=owner.id, source="plaid", external_user_id=owner.id,
                                external_connection_id=f"item-{account.id}", institution="Example")
    db.add(login)
    db.flush()
    ba = BrokerageAccount(connection_id=login.id, external_account_ref="a", name=account.name,
                          account_id=account.id, default_sleeve_id=sleeve.id, status="mapped",
                          sleeve_routes=routes, cash_balance=Decimal(str(cash_now)),
                          transactions_synced_through=through)
    db.add(ba)
    db.commit()
    batch = plaid_reader.read_investment_transactions(rows, SECURITIES)
    ConnectionService(db).ingest_batch(ba, batch)
    return ba


def _abc_account(db, cash=6000.0):
    """10,000 paid in and 40 ABC bought at 100 on Monday 5 January 2026."""
    return _fed_account(
        db,
        [_deposit("d1", 10000, "2026-01-05"), _buy("b1", "s-abc", 40, 100, "2026-01-06")],
        cash,
    )


def _position(symbol, quantity, price, cost=None, kind="STOCK"):
    return NormalizedPosition(symbol=symbol, quantity=D(quantity), market_price=D(price),
                              avg_cost=D(cost) if cost else D(0), security_type=kind)


def test_a_recorded_day_keeps_the_institutions_holdings_and_totals_as_observed(db):
    ba = _abc_account(db)
    day = last_market_day()

    DailyCaptureService(db).record(ba, day, [_position("ABC", 40, 110, 100)], D(6000), D(10400))

    (holding,) = db.query(DailyHolding).all()
    assert (holding.symbol, holding.quantity, holding.price, holding.market_value) == (
        "ABC", D(40), D(110), D(4400),
    )
    assert holding.avg_cost == D(100)  # the institution's own cost is kept
    assert holding.sleeve_id == ba.default_sleeve_id
    row = (
        db.query(DailyValuation)
        .filter(DailyValuation.account_id == ba.account_id, DailyValuation.as_of_date == day)
        .one()
    )
    assert row.basis == "observed"
    assert (row.total_value, row.cash_value, row.securities_value) == (
        D("10400.00"), D("6000.00"), D("4400.00"),
    )
    # The institution's price for the day joins the price history.
    assert db.query(DailyPrice).filter(DailyPrice.source == "brokerage").one().close == D(110)


def test_a_recorded_day_survives_a_rebuild_unchanged(db):
    ba = _abc_account(db)
    day = last_market_day()
    DailyCaptureService(db).record(ba, day, [_position("ABC", 40, 110)], D(6000), D(10400))

    def observed():
        return (
            db.query(DailyValuation)
            .filter(DailyValuation.account_id == ba.account_id, DailyValuation.as_of_date == day)
            .one()
        )

    before = observed().total_value
    PerformanceBuildService(db).rebuild_account(ba.account_id)
    PerformanceBuildService(db).rebuild_account(ba.account_id)

    assert observed().basis == "observed"
    assert observed().total_value == before == D("10400.00")
    rows = db.query(DailyValuation).filter(DailyValuation.account_id == ba.account_id).all()
    assert sum(1 for r in rows if r.basis == "observed") == 1
    assert len({r.as_of_date for r in rows}) == len(rows)


def test_a_late_transaction_refines_the_flow_but_not_the_recorded_value(db):
    ba = _abc_account(db, cash=6000.0)
    day = last_market_day()
    DailyCaptureService(db).record(ba, day, [_position("ABC", 40, 100)], D(6000), D(10000))

    # A deposit of 2,500 made that day reaches the feed only afterwards.
    late = plaid_reader.read_investment_transactions(
        [_deposit("d2", 2500, day.isoformat())], SECURITIES
    )
    ConnectionService(db).ingest_batch(ba, late)

    row = (
        db.query(DailyValuation)
        .filter(DailyValuation.account_id == ba.account_id, DailyValuation.as_of_date == day)
        .one()
    )
    assert row.basis == "observed"
    assert row.total_value == D("10000.00")
    assert row.flow_in == D("2500.00")


def test_a_holding_our_trades_have_not_seen_is_placed_by_its_type(db):
    ba = _abc_account(db, cash=3000.0)
    strategy = Strategy(name="ETFs")
    db.add(strategy)
    db.flush()
    etfs = Sleeve(account_id=ba.account_id, strategy_id=strategy.id)
    db.add(etfs)
    db.flush()
    ba.sleeve_routes = {"ETF": etfs.id}
    db.commit()

    # XYZ bought since, and not yet in the transaction feed.
    DailyCaptureService(db).record(
        ba, last_market_day(),
        [_position("ABC", 40, 100), _position("XYZ", 30, 100, kind="ETF")],
        D(3000), D(10000),
    )

    placed = {h.symbol: h.sleeve_id for h in db.query(DailyHolding)}
    assert placed["ABC"] == ba.default_sleeve_id
    assert placed["XYZ"] == etfs.id
    # The ETF sleeve's value appeared because money went into it, not as a gain.
    row = (
        db.query(DailyValuation)
        .filter(DailyValuation.sleeve_id == etfs.id, DailyValuation.basis == "observed")
        .one()
    )
    assert row.total_value == D("3000.00")
    assert row.flow_in == D("3000.00")
    assert row.is_provisional is True


# ---------------------------------------------------------------------------
# API and report
# ---------------------------------------------------------------------------


def test_period_and_statistics_endpoints(db, client):
    account = _account(db, "Api")
    _rows(db, account, [1000, 1100, 1100, 1045, 1065.9], flows={0: 1000})
    base = f"/api/v1/clients/{account.client_id}/accounts/{account.id}/performance"

    periods = client.get(f"{base}/periods?grain=day").json()
    statistics = client.get(f"{base}/statistics").json()
    client_view = client.get(
        f"/api/v1/clients/{account.client_id}/performance/periods?grain=week"
    ).json()

    assert periods["grain"] == "day" and len(periods["periods"]) == 5
    assert periods["periods"][1]["twr_pct"] == pytest.approx(0.10)
    assert periods["periods"][1]["basis"] == "reconstructed"
    assert statistics["ending_value"] == 1065.9
    assert statistics["returns"]["inception"] == pytest.approx(0.0659)
    assert statistics["risk"]["max_drawdown"] == pytest.approx(-0.05)
    assert client_view["periods"][0]["closing_value"] == 1065.9
    assert client.get(f"{base}/periods?grain=fortnight").status_code == 422
    assert client.get("/api/v1/clients/nope/performance/periods").status_code == 404


def test_report_renders_with_the_accounts_figures(db, client):
    account = _account(db, "Reported")
    account.name = "Brokerage Account — 12345678"
    db.commit()
    _rows(db, account, [10000, 10500, 10200, 11000], flows={0: 10000})
    base = f"/api/v1/clients/{account.client_id}/accounts/{account.id}/report"

    html = client.get(f"{base}?format=html")
    pdf = client.get(base)

    assert html.status_code == 200
    assert "Investment Performance Report" in html.text
    assert "$11,000" in html.text
    assert "10.00%" in html.text  # since inception
    # The full account number in the custodian's name is not printed.
    assert "12345678" not in html.text
    assert pdf.status_code == 200
    assert pdf.headers["content-type"] == "application/pdf"
    assert pdf.content[:4] == b"%PDF"


def test_report_says_so_when_there_is_no_record(db, client):
    account = _account(db, "Empty")
    resp = client.get(
        f"/api/v1/clients/{account.client_id}/accounts/{account.id}/report"
    )
    assert resp.status_code == 409


# ---------------------------------------------------------------------------
# The summary follows the selected period
# ---------------------------------------------------------------------------


def _two_year_sleeve(db):
    """Bought in 2024; half sold in 2024, the rest in 2025; a second holding kept."""
    from app.services.performance_service import PerformanceService

    account = _account(db, "Windowed")
    sleeve = _sleeve(db, account)
    _closes(db, "SPY", date(2024, 1, 2), [1] * 520)  # market calendar to end-2025
    _closes(db, "ABC", date(2024, 1, 2), [100 + n * 0.1 for n in range(520)])
    _closes(db, "KEEP", date(2024, 1, 2), [50 + n * 0.05 for n in range(520)])
    _trade(db, sleeve, date(2024, 1, 2), "BUY", 20, 100)
    _trade(db, sleeve, date(2024, 1, 2), "BUY", 10, 50, symbol="KEEP")
    _trade(db, sleeve, date(2024, 6, 3), "SELL", 10, 120)
    _trade(db, sleeve, date(2025, 6, 2), "SELL", 10, 150)
    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 12, 30))
    return sleeve, PerformanceService(db)


def test_realised_gain_counts_only_lots_closed_in_the_period(db, no_live_prices):
    sleeve, service = _two_year_sleeve(db)

    first = service.performance([sleeve.id], date(2024, 1, 1), date(2024, 12, 31))[
        "summary"
    ]
    second = service.performance([sleeve.id], date(2025, 1, 1), date(2025, 12, 31))[
        "summary"
    ]
    whole = service.performance([sleeve.id])["summary"]

    assert (first["total_realized_gain"], first["closed_positions_count"]) == (200.0, 1)
    assert (second["total_realized_gain"], second["closed_positions_count"]) == (
        500.0,
        1,
    )
    assert (whole["total_realized_gain"], whole["closed_positions_count"]) == (700.0, 2)
    assert (first["trades_count"], second["trades_count"], whole["trades_count"]) == (
        3,
        1,
        4,
    )


def test_unrealised_gain_is_the_balance_on_the_periods_last_day(db, no_live_prices):
    sleeve, service = _two_year_sleeve(db)

    summary = service.performance([sleeve.id], date(2024, 1, 1), date(2024, 12, 31))[
        "summary"
    ]

    row = (
        db.query(DailyValuation)
        .filter(
            DailyValuation.sleeve_id == sleeve.id,
            DailyValuation.as_of_date <= date(2024, 12, 31),
        )
        .order_by(DailyValuation.as_of_date.desc())
        .first()
    )
    # Open at the end of 2024: 10 ABC at a cost of 100 and 10 KEEP at 50.
    assert summary["total_cost_basis"] == 1500.0
    assert summary["total_market_value"] == pytest.approx(float(row.securities_value))
    assert summary["total_unrealized_gain"] == pytest.approx(
        float(row.securities_value) - 1500.0
    )
    # Not what is open today, when ABC has been sold out entirely.
    today = service.performance([sleeve.id])["summary"]
    assert today["total_cost_basis"] == 500.0


def test_cash_in_a_past_period_is_what_was_held_then(db, no_live_prices):
    from app.services.performance_service import PerformanceService

    ba = _fed_account(
        db,
        [
            _deposit("d1", 10000, "2025-01-06"),
            _buy("b1", "s-abc", 40, 100, "2025-01-07"),
            _deposit("d2", 5000, "2026-02-02"),
        ],
        11000.0,
    )

    past = PerformanceService(db).performance(
        [ba.default_sleeve_id],
        date(2025, 1, 1),
        date(2025, 12, 31),
        cash_account_ids=[ba.account_id],
    )["summary"]
    now = PerformanceService(db).performance(
        [ba.default_sleeve_id], cash_account_ids=[ba.account_id]
    )["summary"]

    # At the end of 2025 the second deposit had not arrived.
    assert past["cash_balance"] == 6000.0
    assert past["total_value"] == pytest.approx(
        past["total_market_value"] + past["cash_balance"]
    )
    assert now["cash_balance"] == 11000.0


# ---------------------------------------------------------------------------
# The realised basis: holdings at cost, unrealised gains left out
# ---------------------------------------------------------------------------


def _held_then_sold(db):
    """Bought at 100, rises to 150 while held, sold at 150 on the last day."""
    account = _account(db, "Realised")
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1] * 5)
    _closes(db, "ABC", start, [100, 120, 140, 150, 150])
    _trade(db, sleeve, start, "BUY", 10, 100)
    _trade(db, sleeve, date(2025, 1, 10), "SELL", 10, 150)
    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 10))
    return account, sleeve


def test_cost_of_what_is_open_is_recorded_each_day(db):
    account, sleeve = _held_then_sold(db)

    rows = (
        db.query(DailyValuation)
        .filter(DailyValuation.sleeve_id == sleeve.id)
        .order_by(DailyValuation.as_of_date)
        .all()
    )
    assert [float(r.securities_value) for r in rows] == [1000, 1200, 1400, 1500, 0]
    # Cost does not move with the price; it goes when the position is closed.
    assert [float(r.cost_value) for r in rows] == [1000, 1000, 1000, 1000, 0]


def test_realised_basis_counts_the_gain_only_when_the_position_closes(db):
    account, sleeve = _held_then_sold(db)
    stats = PerformanceStatsService(db)

    market = stats.periods(stats.daily(sleeve_ids=[sleeve.id]), "day")
    realised = stats.periods(
        stats.daily(sleeve_ids=[sleeve.id], basis="realized"), "day"
    )

    # At market the gain builds day by day; realised, it lands on the sale.
    assert [round(d["twr_pct"], 4) for d in market[1:4]] == [0.2, 0.1667, 0.0714]
    assert [d["twr_pct"] for d in realised[1:4]] == [0.0, 0.0, 0.0]
    assert realised[-1]["gain"] == pytest.approx(500.0)
    assert [d["closing_value"] for d in realised] == [1000, 1000, 1000, 1000, 0]
    # Both bases agree once nothing is left unrealised.
    assert realised[-1]["twr_cumulative_pct"] == pytest.approx(
        market[-1]["twr_cumulative_pct"]
    )


def test_realised_basis_leaves_an_open_gain_out(db):
    account = _account(db, "StillOpen")
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1] * 3)
    _closes(db, "ABC", start, [100, 120, 150])
    _trade(db, sleeve, start, "BUY", 10, 100)
    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 8))
    stats = PerformanceStatsService(db)

    (market,) = stats.periods(stats.daily(sleeve_ids=[sleeve.id]), "week")
    (realised,) = stats.periods(
        stats.daily(sleeve_ids=[sleeve.id], basis="realized"), "week"
    )

    assert market["twr_pct"] == pytest.approx(0.5)
    assert realised["twr_pct"] == pytest.approx(0.0)
    assert realised["closing_value"] == 1000.0


def test_an_account_opening_on_existing_cash_does_not_gain_on_its_first_day(db):
    # The record starts with 5,000 already in the account; 1,000 more arrives.
    account = _account(db, "Opening")
    db.add(
        DailyValuation(
            account_id=account.id,
            as_of_date=date(2025, 1, 6),
            securities_value=D(0),
            cost_value=D(0),
            cash_value=D(6000),
            total_value=D(6000),
            flow_in=D(1000),
            flow_out=D(0),
            return_factor=D(1),
            basis="reconstructed",
        )
    )
    db.commit()
    stats = PerformanceStatsService(db)

    (day,) = stats.daily(account_ids=[account.id], basis="realized")

    assert day.factor == D(1)


def test_period_endpoints_take_a_basis(db, client):
    account, sleeve = _held_then_sold(db)
    base = (
        f"/api/v1/clients/{account.client_id}/accounts/{account.id}"
        f"/sleeves/{sleeve.id}/performance"
    )

    realised = client.get(f"{base}/periods?grain=day&basis=realized").json()
    monthly = client.get(f"{base}/monthly?basis=realized").json()
    series = client.get(f"{base}/returns-series?basis=realized").json()

    assert realised["basis"] == "realized"
    assert realised["periods"][2]["twr_pct"] == 0.0
    assert monthly["months"][0]["return_pct"] == 50.0
    assert series["series"][-1]["twr_cumul"] == pytest.approx(0.5)
    assert client.get(f"{base}/periods?basis=book").status_code == 422


# ---------------------------------------------------------------------------
# History faults found when more accounts were loaded
# ---------------------------------------------------------------------------


def _split_row(db, ba, day, units, row_id):
    db.add(
        BrokerageActivity(
            brokerage_account_id=ba.id,
            source_activity_id=row_id,
            activity_date=day,
            type="SPLIT",
            symbol="ABC",
            outcome="skipped:corporate_action",
            payload={"units": units},
        )
    )


def _linked(db, account, sleeve):
    connection = BrokerageConnection(
        client_id=account.client_id,
        source="snaptrade",
        external_user_id="u",
        external_connection_id="c",
    )
    db.add(connection)
    db.flush()
    ba = BrokerageAccount(
        connection_id=connection.id,
        external_account_ref="ref",
        name="Linked",
        account_id=account.id,
        default_sleeve_id=sleeve.id,
        status="mapped",
    )
    db.add(ba)
    db.commit()
    return ba


def test_a_split_ratio_is_worked_out_in_the_shares_of_its_own_day(db):
    """A later split already on file must not inflate what was held then."""
    account = _account(db)
    sleeve = _sleeve(db, account)
    ba = _linked(db, account, sleeve)
    _trade(db, sleeve, date(2021, 7, 6), "BUY", 3, 800)
    db.add(
        CorporateAction(
            symbol="ABC",
            effective_date=date(2024, 6, 10),
            action_type="SPLIT",
            ratio=D(10),
            source="brokerage",
        )
    )
    _split_row(db, ba, date(2021, 7, 20), 9, "s1")  # 3 shares became 12
    db.commit()

    assert record_splits(db, ba.id) == 1

    split = (
        db.query(CorporateAction)
        .filter(CorporateAction.effective_date == date(2021, 7, 20))
        .one()
    )
    assert split.ratio == D(4)  # not (30 + 9) / 30


def test_a_split_entry_the_brokerage_undid_takes_effect_on_the_day_it_was_undone(db):
    """Sold the day before the split: shares are added, then taken back. The
    sale was in old shares, so the split must fall after it."""
    account = _account(db)
    sleeve = _sleeve(db, account)
    ba = _linked(db, account, sleeve)
    _trade(db, sleeve, date(2021, 7, 6), "BUY", 3, 800)
    _trade(db, sleeve, date(2021, 7, 19), "SELL", 3, 750)
    _split_row(db, ba, date(2021, 7, 19), 9, "s1")
    _split_row(db, ba, date(2021, 7, 20), -9, "s2")
    db.commit()

    assert record_splits(db, ba.id) == 1

    split = db.query(CorporateAction).one()
    assert (split.effective_date, split.ratio) == (date(2021, 7, 20), D(4))
    # Bought and sold in the same shares: nothing is left over.
    assert PortfolioCalculationService(db).calculate_positions(sleeve.id)["open"] == []


def test_shares_exchanged_in_a_merger_carry_their_cost_across(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    _trade(db, sleeve, date(2025, 3, 3), "BUY", 100, 12, symbol="OLD")
    for action, quantity, symbol in [("SELL", 100, "OLD"), ("BUY", 40, "NEW")]:
        db.add(
            Trade(
                sleeve_id=sleeve.id,
                trade_date=date(2026, 1, 9),
                symbol=symbol,
                action=action,
                quantity=D(quantity),
                price=D(0),
                commission=D(0),
                notes="Merger: OLD CORP",
            )
        )
    db.commit()

    assert carry_exchange_costs(db, account.id) == 2

    positions = PortfolioCalculationService(db).calculate_positions(sleeve.id)
    (held,) = positions["open"]
    assert (held["symbol"], held["quantity"], held["cost_basis"]) == (
        "NEW",
        D(40),
        D(1200),
    )
    # Nothing closed: the old shares became the new ones, opening date and all.
    assert positions["closed"] == []
    assert carry_exchange_costs(db, account.id) == 0  # already priced


def test_a_closed_positions_price_scale_does_not_follow_into_the_next_one(db):
    """Held at 700 while the restated series said 140 (a 5-for-1 split came
    later). Shares that arrive after the split, off the market, are worth the
    series' own price, not five times it."""
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1, 1, 1])
    _closes(db, "ABC", start, [140, 140, 104, 105])
    _trade(db, sleeve, start, "BUY", 10, 700)
    _trade(db, sleeve, date(2025, 1, 7), "SELL", 10, 700)
    db.add(
        Trade(
            sleeve_id=sleeve.id,
            trade_date=date(2025, 1, 8),
            symbol="ABC",
            action="BUY",
            quantity=D(500),
            price=D(110),
            commission=D(0),
            notes="Merger: ABC CORP",  # any trade that is not at the market
        )
    )
    db.commit()

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))

    values = {
        r.as_of_date: float(r.securities_value)
        for r in db.query(DailyValuation).filter(DailyValuation.sleeve_id == sleeve.id)
    }
    assert values[date(2025, 1, 8)] == 500 * 104
    assert values[date(2025, 1, 9)] == 500 * 105


def test_a_recent_fetch_does_not_cover_a_span_that_has_since_widened():
    """Another account held the security for longer: the stored series, though
    fetched today, stops short at both ends."""
    from datetime import datetime, timezone

    from app.services.price_history_service import PriceHistoryService

    now = datetime(2026, 10, 12, tzinfo=timezone.utc)
    narrow = (date(2023, 10, 16), date(2023, 11, 13), now)
    covered = PriceHistoryService._covered

    assert covered(narrow, date(2023, 10, 14), date(2023, 11, 14), now)
    assert not covered(narrow, date(2023, 8, 15), date(2024, 5, 17), now)
    # Fetched today and reaching the start: today's close may simply not be in yet.
    assert covered(
        (date(2023, 8, 15), date(2026, 10, 9), now),
        date(2023, 8, 15),
        date(2026, 10, 12),
        now,
    )
    # Nothing older exists at the source, so an early start is as served as it can be.
    assert covered(
        (date(2021, 12, 29), date(2026, 10, 9), now),
        date(2019, 12, 1),
        date(2026, 10, 12),
        now,
    )


# ---------------------------------------------------------------------------
# Assigned options: the premium belongs to the shares
# ---------------------------------------------------------------------------

PUT = "ABC260116P00020000"  # strike 20
CALL = "ABC260116C00030000"  # strike 30


def _noted(db, sleeve, day, action, qty, price, symbol, notes=None, commission=0):
    db.add(
        Trade(
            sleeve_id=sleeve.id,
            trade_date=day,
            symbol=symbol,
            action=action,
            quantity=D(str(qty)),
            price=D(str(price)),
            commission=D(str(commission)),
            notes=notes,
        )
    )
    db.commit()


def _two_sleeves(db):
    """Options in one sleeve and shares in another, as a brokerage account has them."""
    account = _account(db)
    return account, _sleeve(db, account, "Options"), _sleeve(db, account, "Stocks")


def test_an_assigned_puts_premium_lowers_the_cost_of_the_shares(db):
    _, options, stocks = _two_sleeves(db)
    # Sold 5 puts at $2.00 a share ($200 a contract), $5 commission: $995 received.
    _noted(db, options, date(2026, 1, 5), "SELL", 5, 200, PUT, commission=5)
    _noted(
        db,
        options,
        date(2026, 1, 16),
        "BUY",
        5,
        0,
        PUT,
        notes="Assignment: PUT ABC $20",
    )
    _noted(db, stocks, date(2026, 1, 16), "BUY", 500, 20, "ABC")
    calc = PortfolioCalculationService(db)

    option_side = calc.calculate_positions(options.id)
    share_side = calc.calculate_positions(stocks.id)

    # The option shows no profit; the $995 is in the shares' cost instead.
    assert option_side["open"] == []
    assert sum(lot["realized_gain"] for lot in option_side["closed"]) == D(0)
    (held,) = share_side["open"]
    assert held["cost_basis"] == D(500 * 20 - 995)
    assert held["avg_cost"] == D("18.01")
    # Nothing is stored differently: the rule is applied on reading.
    assert db.query(Trade).filter(Trade.symbol == "ABC").one().price == D(20)


def test_an_assigned_calls_premium_raises_the_sale_proceeds(db):
    _, options, stocks = _two_sleeves(db)
    _noted(db, stocks, date(2025, 6, 2), "BUY", 300, 25, "ABC")
    _noted(db, options, date(2026, 1, 5), "SELL", 3, 150, CALL)  # $450 received
    _noted(
        db,
        options,
        date(2026, 1, 16),
        "BUY",
        3,
        0,
        CALL,
        notes="Assignment: CALL ABC $30",
    )
    _noted(db, stocks, date(2026, 1, 16), "SELL", 300, 30, "ABC")
    calc = PortfolioCalculationService(db)

    option_gain = sum(
        lot["realized_gain"] for lot in calc.calculate_positions(options.id)["closed"]
    )
    share_gain = sum(
        lot["realized_gain"] for lot in calc.calculate_positions(stocks.id)["closed"]
    )

    assert option_gain == D(0)
    assert share_gain == D(300 * (30 - 25) + 450)


def test_an_expired_option_keeps_its_premium_as_a_gain(db):
    _, options, stocks = _two_sleeves(db)
    _noted(db, options, date(2026, 1, 5), "SELL", 5, 200, PUT)
    _noted(
        db, options, date(2026, 1, 16), "BUY", 5, 0, PUT, notes="Expired: PUT ABC $20"
    )
    # Shares bought at the strike the same day, by coincidence: not a delivery.
    _noted(db, stocks, date(2026, 1, 16), "BUY", 500, 20, "ABC")
    calc = PortfolioCalculationService(db)

    option_gain = sum(
        lot["realized_gain"] for lot in calc.calculate_positions(options.id)["closed"]
    )

    assert option_gain == D(1000)
    assert calc.calculate_positions(stocks.id)["open"][0]["cost_basis"] == D(10000)


def test_only_the_contracts_assigned_give_up_their_premium(db):
    """Sold 8, assigned on 7: one contract is still written, with its premium."""
    _, options, stocks = _two_sleeves(db)
    _noted(db, options, date(2026, 1, 5), "SELL", 8, 100, PUT)
    _noted(
        db, options, date(2026, 1, 6), "BUY", 7, 0, PUT, notes="Assignment: PUT ABC $20"
    )
    _noted(db, stocks, date(2026, 1, 6), "BUY", 700, 20, "ABC")
    calc = PortfolioCalculationService(db)

    (still_written,) = calc.calculate_positions(options.id)["open"]
    (held,) = calc.calculate_positions(stocks.id)["open"]

    assert (still_written["quantity"], still_written["cost_basis"]) == (D(-1), D(-100))
    assert held["cost_basis"] == D(700 * 20 - 700)


def test_an_assignment_without_its_delivery_on_file_is_left_as_reported(db):
    """The shares have not reached the feed yet: moving the premium now would
    take it out of the option with nowhere to put it."""
    _, options, _stocks = _two_sleeves(db)
    _noted(db, options, date(2026, 1, 5), "SELL", 5, 200, PUT)
    _noted(
        db,
        options,
        date(2026, 1, 16),
        "BUY",
        5,
        0,
        PUT,
        notes="Assignment: PUT ABC $20",
    )

    closed = PortfolioCalculationService(db).calculate_positions(options.id)["closed"]

    assert sum(lot["realized_gain"] for lot in closed) == D(1000)


def test_assignment_moves_money_between_sleeves_but_not_in_total(db):
    account, options, stocks = _two_sleeves(db)
    start = date(2026, 1, 5)
    _closes(db, "SPY", start, [1, 1, 1])
    _closes(db, "ABC", start, [19, 18, 18])
    _noted(db, options, start, "SELL", 5, 200, PUT)
    _noted(
        db, options, date(2026, 1, 6), "BUY", 5, 0, PUT, notes="Assignment: PUT ABC $20"
    )
    _noted(db, stocks, date(2026, 1, 6), "BUY", 500, 20, "ABC")

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2026, 1, 7))

    day = {
        r.sleeve_id: r
        for r in db.query(DailyValuation).filter(
            DailyValuation.as_of_date == date(2026, 1, 6),
            DailyValuation.sleeve_id.isnot(None),
        )
    }
    # $1,000 goes into the option to close it flat, and comes off the shares.
    assert (day[options.id].flow_in, day[stocks.id].flow_in) == (D(1000), D(9000))
    # The shares are worth the market price, not the strike or the adjusted cost.
    assert day[stocks.id].securities_value == D(500 * 18)


def test_an_account_reported_each_day_is_not_rebuilt_past_its_last_report(db):
    """After the custodian's last reported day only its next report can say
    what the account held at market: a rebuilt day would value options from
    their last trade."""
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1, 1, 1])  # the market calendar
    _closes(db, "ABC", start, [100, 110, 99, 121])
    _trade(db, sleeve, start, "BUY", 10, 100)
    db.add(
        DailyValuation(
            account_id=account.id, as_of_date=date(2025, 1, 7), basis="observed",
            securities_value=D(1100), cash_value=D(0), total_value=D(1100),
            flow_in=D(0), flow_out=D(0),
        )
    )
    db.commit()
    _linked(db, account, sleeve)

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))

    days = [
        r.as_of_date
        for r in db.query(DailyValuation).filter(DailyValuation.account_id == account.id)
    ]
    assert max(days) == date(2025, 1, 7)


def test_an_account_without_a_daily_report_is_rebuilt_to_today(db):
    account = _account(db)
    sleeve = _sleeve(db, account)
    start = date(2025, 1, 6)
    _closes(db, "SPY", start, [1, 1, 1, 1])
    _closes(db, "ABC", start, [100, 110, 99, 121])
    _trade(db, sleeve, start, "BUY", 10, 100)

    PerformanceBuildService(db).rebuild_account(account.id, today=date(2025, 1, 9))

    days = [
        r.as_of_date
        for r in db.query(DailyValuation).filter(DailyValuation.sleeve_id == sleeve.id)
    ]
    assert max(days) == date(2025, 1, 9)


def test_a_trade_far_from_the_close_does_not_revalue_a_holding():
    """A delivery the source did not mark (shares at a $20 strike while the
    market is at $10) leaves the holding valued at the market."""
    from app.services.performance_build_service import PerformanceBuildService as B

    assert B._anchor(D(1), D(20), D(10), True) == D(1)
    assert B._anchor(D(1), D("10.5"), D(10), True) == D("1.05")  # an ordinary trade still ties it
    assert B._anchor(None, D(20), D(10), True) == D(2)  # nothing to compare with yet


def test_a_price_history_that_stops_short_carries_its_last_close():
    from app.services.performance_build_service import _Series

    series = _Series([(date(2026, 10, 1), D(8)), (date(2026, 10, 9), D(9))])
    assert series.on(date(2026, 10, 30)) is None  # too stale to call that day's close
    assert series.last_on(date(2026, 10, 30)) == D(9)


def test_an_option_assigned_the_day_it_was_written_closes_the_contracts_that_day(db):
    """Written and assigned on one day: the assignment (at no price) closes the
    contracts written that morning, so the premium goes to the shares and the
    option shows no gain of its own."""
    account = _account(db)
    sleeve = _sleeve(db, account)
    contract = "ABC261218P00020000"
    day = date(2026, 9, 15)
    for action, qty, price, symbol, notes in (
        ("BUY", 2, 0, contract, "Assignment: ABC put"),  # listed first, as buys are
        ("SELL", 2, 150, contract, "Sell to open"),
        ("BUY", 200, 20, "ABC", "Assigned shares"),
    ):
        db.add(Trade(sleeve_id=sleeve.id, trade_date=day, symbol=symbol, action=action,
                     quantity=D(qty), price=D(price), notes=notes))
    db.commit()

    positions = PortfolioCalculationService(db).calculate_positions(sleeve.id)
    assert [p["symbol"] for p in positions["open"]] == ["ABC"]
    shares = positions["open"][0]
    # 200 shares at the $20 strike less the $300 premium received.
    assert shares["cost_basis"] == pytest.approx(D(3700))
    assert all(c["realized_gain"] == 0 for c in positions["closed"] if c["symbol"] == contract)


def test_the_last_market_day_skips_the_exchanges_holidays():
    # The rebuild never makes a holiday a day, so neither may the day it works to.
    assert last_market_day(date(2026, 12, 25)) == date(2026, 12, 24)  # Christmas, a Friday
    assert last_market_day(date(2026, 12, 27)) == date(2026, 12, 24)  # the Sunday after
    assert last_market_day(date(2026, 12, 28)) == date(2026, 12, 28)
    assert last_market_day(date(2027, 1, 1)) == date(2026, 12, 31)  # New Year's Day
