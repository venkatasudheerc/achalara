"""Each sale closes the lots its brokerage closed.

A brokerage fixes a sale's lot method when the sale is made, so each sale keeps
its own. Every account, ticker and figure here is invented.
"""
from datetime import date
from decimal import Decimal as D

import pytest

from app.models.account import Account
from app.models.client import Client
from app.models.sleeve import Sleeve
from app.models.strategy import Strategy
from app.models.trade import Trade
from app.services import lot_methods
from app.services.portfolio_calculation import PortfolioCalculationService


@pytest.fixture
def sleeve(db):
    owner = Client(name="Pat Example", email="pat@example.com")
    db.add(owner)
    db.flush()
    account = Account(client_id=owner.id, name="Brokerage", last_four="0001")
    strategy = Strategy(name="Stocks")
    db.add_all([account, strategy])
    db.flush()
    sleeve = Sleeve(account_id=account.id, strategy_id=strategy.id, accounting_method="FIFO")
    db.add(sleeve)
    db.commit()
    return sleeve


def _trade(db, sleeve, day, action, qty, price, *, method=None):
    trade = Trade(
        sleeve_id=sleeve.id, trade_date=date.fromisoformat(day), symbol="XYZ", action=action,
        quantity=D(qty), price=D(price), commission=D(0), lot_method=method,
    )
    db.add(trade)
    db.commit()
    return trade


def _closed(db, sleeve):
    closed = PortfolioCalculationService(db).calculate_positions(sleeve.id)["closed"]
    return sorted(closed, key=lambda c: (c["closed_at"], c["opened_at"]))


def test_a_new_sale_keeps_its_accounts_method_from_the_day_it_was_stored(db, sleeve):
    account = db.get(Account, sleeve.account_id)
    first = _trade(db, sleeve, "2026-03-02", "SELL", "1", "10")
    account.cost_basis_method = "MIN_TAX"
    db.commit()
    second = _trade(db, sleeve, "2026-11-02", "SELL", "1", "10")
    assert (first.lot_method, second.lot_method) == ("FIFO", "MIN_TAX")


def test_a_past_sale_is_set_to_the_method_its_brokerage_ran_it_with(db, sleeve):
    account = db.get(Account, sleeve.account_id)
    _trade(db, sleeve, "2026-01-05", "BUY", "10", "100")
    _trade(db, sleeve, "2026-02-02", "BUY", "10", "120")
    _trade(db, sleeve, "2026-09-01", "SELL", "5", "110")
    _trade(db, sleeve, "2026-10-20", "SELL", "5", "110")
    # Stored as the account's FIFO: both close the $100 lot.
    assert [c["cost"] for c in _closed(db, sleeve)] == [D(500), D(500)]

    # The brokerage's default changed to MinTax on Oct 16: only the later sale moves.
    changes = lot_methods.plan(db, account, "MIN_TAX", since=date(2026, 10, 16))
    assert [c.day for c in changes] == [date(2026, 10, 20)]
    lot_methods.apply(db, changes, "MIN_TAX")

    assert [c["cost"] for c in _closed(db, sleeve)] == [D(500), D(600)]
    # Asked again, nothing is left to change.
    assert lot_methods.plan(db, account, "MIN_TAX", since=date(2026, 10, 16)) == []
    with pytest.raises(ValueError):
        lot_methods.plan(db, account, "LIFO")


def test_one_securitys_sales_can_be_set_apart(db, sleeve):
    account = db.get(Account, sleeve.account_id)
    _trade(db, sleeve, "2026-01-05", "BUY", "10", "100")
    _trade(db, sleeve, "2026-03-02", "SELL", "5", "90")
    other = Trade(
        sleeve_id=sleeve.id, trade_date=date(2026, 3, 2), symbol="AAA", action="SELL",
        quantity=D(1), price=D(10), commission=D(0),
    )
    db.add(other)
    db.commit()

    changes = lot_methods.plan(db, account, "MIN_TAX", symbol="XYZ")

    assert [c.symbol for c in changes] == ["XYZ"]


def _signed_in_as(db, client_id, user_id="u-pat"):
    from app.api.deps import get_current_user
    from app.main import app
    from app.models.user import User

    user = User(id=user_id, email=f"{user_id}@example.com", name="Pat Example", role="client",
                client_id=client_id)
    db.add(user)
    db.commit()
    app.dependency_overrides[get_current_user] = lambda: user
    return user


def test_the_owner_sets_a_sales_method_on_the_cost_basis_tab(db, sleeve, client):
    account = db.get(Account, sleeve.account_id)
    _trade(db, sleeve, "2026-01-05", "BUY", "10", "100")
    _trade(db, sleeve, "2026-02-02", "BUY", "10", "120")
    sale = _trade(db, sleeve, "2026-10-20", "SELL", "5", "110")
    _signed_in_as(db, account.client_id)
    lots = client.get("/api/v1/portal/realized").json()["positions"]
    assert [(lot["sale_id"], lot["lot_method"], lot["lot_method_set_by"]) for lot in lots] == [
        (sale.id, "FIFO", None)
    ]

    done = client.put(f"/api/v1/portal/accounts/{account.id}/sales/{sale.id}/lot-method",
                      json={"method": "MIN_TAX"})

    assert done.status_code == 200, done.text
    assert (done.json()["lot_method"], done.json()["lot_method_set_by"]) == ("MIN_TAX", "Pat")
    lot = client.get("/api/v1/portal/realized").json()["positions"][0]
    assert (lot["lot_method"], lot["lot_method_set_by"], lot["cost"]) == ("MIN_TAX", "Pat", 600.0)
    assert lot["lot_method_set_at"] is not None


def test_a_sale_cannot_be_set_on_a_shared_account_or_out_of_its_account(db, sleeve, client):
    from app.models.user import AccountAccess

    account = db.get(Account, sleeve.account_id)
    _trade(db, sleeve, "2026-01-05", "BUY", "10", "100")
    buy = _trade(db, sleeve, "2026-01-06", "BUY", "1", "100")
    sale = _trade(db, sleeve, "2026-10-20", "SELL", "5", "110")
    friend = Client(name="Sam Example", email="sam@example.com")
    db.add(friend)
    db.flush()
    db.add(AccountAccess(client_id=friend.id, account_id=account.id))
    db.commit()
    url = f"/api/v1/portal/accounts/{account.id}/sales"

    _signed_in_as(db, friend.id, "u-sam")
    assert client.put(f"{url}/{sale.id}/lot-method", json={"method": "MIN_TAX"}).status_code == 404

    _signed_in_as(db, account.client_id)
    assert client.put(f"{url}/{buy.id}/lot-method", json={"method": "MIN_TAX"}).status_code == 404
    assert client.put(f"{url}/{sale.id}/lot-method", json={"method": "LIFO"}).status_code == 422
    assert db.get(Trade, sale.id).lot_method == "FIFO"
