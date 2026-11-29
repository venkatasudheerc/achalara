"""An account's first day carries no return, even when money moved that day.

The record's first day starts at what was there before the day's money moved:
an account opened by a deposit starts at nothing, and one that already held
something starts at that. Before, the deposit was counted on top of the day's
own close, and a $200 opening deposit read as a two-thirds loss.
"""
from datetime import date
from decimal import Decimal as D

from app.models.brokerage_connection import (
    BrokerageAccount,
    BrokerageActivity,
    BrokerageConnection,
)
from app.models.perf import DailyValuation
from app.services.performance_build_service import PerformanceBuildService
from app.services.performance_stats_service import PerformanceStatsService
from tests.test_perf import _account, _sleeve, _weekdays

MONDAY = date(2025, 3, 3)


def _linked(db, cash_now):
    account = _account(db, name="Pat — Brokerage Account — 12345678")
    sleeve = _sleeve(db, account)
    login = BrokerageConnection(client_id=account.client_id, source="plaid",
                                external_user_id=account.client_id,
                                external_connection_id=f"item-{account.id}", institution="Example")
    db.add(login)
    db.flush()
    link = BrokerageAccount(connection_id=login.id, external_account_ref="a", name=account.name,
                            account_id=account.id, default_sleeve_id=sleeve.id, status="mapped",
                            cash_balance=D(str(cash_now)))
    db.add(link)
    db.commit()
    return account, link


def _deposit(db, link, day, amount, ref):
    # A deposit as the feed's own row: the cash ledger reads these.
    db.add(BrokerageActivity(brokerage_account_id=link.id, source_activity_id=ref,
                             activity_date=day, type="CONTRIBUTION", cash_amount=D(str(amount)),
                             is_external_flow=True, outcome="cash", payload={}))
    db.commit()


def _account_rows(db, account):
    return {
        r.as_of_date: r
        for r in db.query(DailyValuation).filter(DailyValuation.account_id == account.id)
    }


def _summary(db, account):
    stats = PerformanceStatsService(db)
    return stats.window_summary(stats.daily(account_ids=[account.id]))


def test_an_account_opened_by_a_deposit_has_no_return_that_day(db):
    account, link = _linked(db, cash_now=200)
    mon, tue, wed = _weekdays(MONDAY, 3)
    _deposit(db, link, mon, 200, "d1")

    PerformanceBuildService(db).rebuild_account(account.id, today=wed)
    rows = _account_rows(db, account)

    assert min(rows) == mon
    assert (rows[mon].total_value, rows[mon].flow_in) == (D("200"), D("200"))
    assert rows[mon].return_factor == D(1)
    summary = _summary(db, account)
    assert summary["opening_value"] == 0
    assert summary["net_flow"] == 200
    assert summary["gain"] == 0
    assert summary["twr_pct"] == 0


def test_a_first_day_with_money_already_there_opens_at_it(db):
    # 900 already held when the record begins; 100 paid in that same day.
    account, link = _linked(db, cash_now=1010)
    mon, tue = _weekdays(MONDAY, 2)
    _deposit(db, link, mon, 100, "d1")
    for day, total in ((mon, "1000"), (tue, "1010")):
        db.add(DailyValuation(account_id=account.id, as_of_date=day, securities_value=D(0),
                              cash_value=D(total), total_value=D(total), basis="observed"))
    db.commit()

    PerformanceBuildService(db).rebuild_account(account.id, today=tue)
    rows = _account_rows(db, account)

    assert rows[mon].flow_in == D("100") and rows[mon].return_factor == D(1)
    summary = _summary(db, account)
    assert summary["opening_value"] == 900
    assert summary["net_flow"] == 100
    assert summary["gain"] == 10
    assert abs(summary["twr_pct"] - 10 / 1000) < 1e-9


def test_a_first_day_with_nothing_moved_still_opens_at_its_value(db):
    account, _ = _linked(db, cash_now=0)
    mon, tue = _weekdays(MONDAY, 2)
    for day, total in ((mon, "1000"), (tue, "1100")):
        db.add(DailyValuation(account_id=account.id, as_of_date=day, securities_value=D(total),
                              cash_value=D(0), total_value=D(total), basis="observed"))
    db.commit()

    PerformanceBuildService(db).rebuild_account(account.id, today=tue)

    summary = _summary(db, account)
    assert summary["opening_value"] == 1000
    assert summary["gain"] == 100
    assert abs(summary["twr_pct"] - 0.1) < 1e-9
