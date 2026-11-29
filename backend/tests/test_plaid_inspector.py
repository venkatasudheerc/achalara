"""The admin's read of Plaid's own answer for a login: read only, redacted, admin only."""
import json

import pytest
from cryptography.fernet import Fernet

from app.api.deps import get_current_user
from app.config import settings
from app.connectors.plaid_connector import PlaidError
from app.main import app
from app.models.brokerage_connection import BrokerageConnection
from app.models.client import Client
from app.models.user import User
from app.services import plaid_inspector
from app.utils.secret_box import seal

KEY = "access-secret-123"


class FakePlaid:
    """Plaid as the inspector sees it; remembers what it was asked."""

    def __init__(self, refuse=None):
        self.asked = []
        self.refuse = refuse

    def _answer(self, name, answer):
        self.asked.append((name, self.token))
        if self.refuse:
            raise self.refuse
        return answer

    def accounts(self, access_token):
        self.token = access_token
        return self._answer("accounts", {
            "accounts": [{"account_id": "a1", "name": "Rewards Card", "mask": "2222",
                          "balances": {"current": 906.0, "limit": 10000}}],
            "numbers": {"ach": [{"account": "000123456789", "routing": "011000015", "account_id": "a1"}]},
            "access_token": access_token,
        })

    def holdings(self, access_token):
        self.token = access_token
        return self._answer("holdings", {
            "accounts": [{"account_id": "a1"}, {"account_id": "a2"}],
            "holdings": [
                {"account_id": "a1", "security_id": "s-aaa", "quantity": 10},
                {"account_id": "a2", "security_id": "s-bbb", "quantity": 5},
            ],
            "securities": [{"security_id": "s-aaa", "ticker_symbol": "AAA"},
                           {"security_id": "s-bbb", "ticker_symbol": "BBB"}],
        })

    def investment_transactions(self, access_token, start, end):
        self.token = access_token
        self.window = (start, end)
        rows = [{"investment_transaction_id": f"t{i}", "date": f"2026-11-{i:02d}"} for i in range(1, 11)]
        return self._answer("investment_transactions", {"investment_transactions": rows, "securities": []})

    def transactions_sync(self, access_token, cursor=""):
        self.token = access_token
        self.cursor = cursor
        return self._answer("transactions", {"added": [], "modified": [], "removed": [], "next_cursor": "c9"})

    def liabilities(self, access_token):
        self.token = access_token
        return self._answer("liabilities", {"liabilities": {"credit": [
            {"account_id": "a1", "last_statement_balance": 612.4, "minimum_payment_amount": 25.0}]}})


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    monkeypatch.setattr(settings, "plaid_client_id", "client")
    monkeypatch.setattr(settings, "plaid_secret", "secret")
    monkeypatch.setattr(settings, "plaid_token_key", Fernet.generate_key().decode())


@pytest.fixture
def login(db):
    owner = Client(name="Pat Example", email="pat@example.com")
    db.add(owner)
    db.flush()
    row = BrokerageConnection(
        client_id=owner.id, source="plaid", external_user_id=owner.id, external_connection_id="item-1",
        institution="Example Bank", status="active", access_token_enc=seal(KEY),
    )
    db.add(row)
    db.commit()
    return row


def test_the_answer_is_plaids_own_with_account_numbers_and_the_key_removed(db, login):
    fake = FakePlaid()
    out = plaid_inspector.inspect(db, login, "accounts", client=fake)

    assert fake.asked == [("accounts", KEY)]
    assert out["response"]["accounts"][0]["mask"] == "2222"
    assert out["response"]["accounts"][0]["balances"]["current"] == 906.0
    text = json.dumps(out, default=str)
    assert KEY not in text and "000123456789" not in text and "011000015" not in text
    assert out["response"]["numbers"]["ach"] == [{"account_id": "a1"}]
    assert out["institution"] == "Example Bank" and out["connection_id"] == login.id


def test_a_long_list_keeps_the_newest_rows_and_says_how_many_there_were(db, login):
    fake = FakePlaid()
    out = plaid_inspector.inspect(db, login, "investment_transactions", days=7, rows=3, client=fake)

    kept = [r["investment_transaction_id"] for r in out["response"]["investment_transactions"]]
    assert kept == ["t10", "t9", "t8"] and out["trimmed"] == {"investment_transactions": 10}
    assert (fake.window[1] - fake.window[0]).days == 7


def test_transactions_are_read_from_an_empty_cursor_and_nothing_is_stored(db, login):
    fake = FakePlaid()
    plaid_inspector.inspect(db, login, "transactions", client=fake)

    assert fake.cursor == ""
    db.refresh(login)
    assert login.transactions_cursor is None


def test_a_product_that_is_not_offered_or_a_bad_window_is_refused(db, login):
    for product, days in (("remove", 30), ("accounts", 0), ("accounts", 5000)):
        with pytest.raises(plaid_inspector.InspectError) as refused:
            plaid_inspector.inspect(db, login, product, days=days, client=FakePlaid())
        assert refused.value.status_code == 422


def test_plaids_refusal_and_a_key_that_does_not_open_are_said_plainly(db, login):
    with pytest.raises(plaid_inspector.InspectError) as refused:
        plaid_inspector.inspect(db, login, "liabilities",
                                client=FakePlaid(refuse=PlaidError("PRODUCTS_NOT_SUPPORTED", "not offered")))
    assert refused.value.status_code == 502 and "PRODUCTS_NOT_SUPPORTED" in refused.value.detail

    login.access_token_enc = "not a sealed value"
    with pytest.raises(plaid_inspector.InspectError) as broken:
        plaid_inspector.inspect(db, login, "accounts", client=FakePlaid())
    assert broken.value.status_code == 503 and "not a sealed value" not in broken.value.detail


def test_a_login_is_found_by_id_or_by_its_institution_and_never_guessed(db, login):
    assert plaid_inspector.find_login(db, login.id).id == login.id
    assert plaid_inspector.find_login(db, "example").id == login.id
    db.add(BrokerageConnection(client_id=login.client_id, source="plaid", external_user_id="u",
                               external_connection_id="item-2", institution="Example Bank",
                               status="active", access_token_enc=seal(KEY)))
    db.commit()
    with pytest.raises(plaid_inspector.InspectError) as two:
        plaid_inspector.find_login(db, "example")
    assert two.value.status_code == 409
    with pytest.raises(plaid_inspector.InspectError) as none:
        plaid_inspector.find_login(db, "nowhere")
    assert none.value.status_code == 404


def test_the_routes_list_logins_and_answer_for_an_admin(client, db, login, monkeypatch):
    fake = FakePlaid()
    monkeypatch.setattr(plaid_inspector, "PlaidClient", lambda: fake)

    listed = client.get("/api/v1/admin/plaid/logins").json()
    assert listed == [{"id": login.id, "institution": "Example Bank", "client_id": login.client_id,
                       "client_name": "Pat Example", "status": "active", "status_checked_at": None}]
    assert "access" not in json.dumps(listed)

    body = client.get(f"/api/v1/admin/plaid/logins/{login.id}/raw", params={"product": "liabilities"}).json()
    assert body["response"]["liabilities"]["credit"][0]["last_statement_balance"] == 612.4
    assert KEY not in json.dumps(body)
    assert client.get(f"/api/v1/admin/plaid/logins/{login.id}/raw", params={"product": "x"}).status_code == 422
    assert client.get("/api/v1/admin/plaid/logins/nope/raw", params={"product": "accounts"}).status_code == 404


def test_an_advisor_or_a_client_cannot_read_it(client, db, login):
    for role in ("advisor", "client"):
        person = User(id=f"u-{role}", email=f"{role}@example.com", name=role, role=role)
        app.dependency_overrides[get_current_user] = lambda p=person: p
        assert client.get("/api/v1/admin/plaid/logins").status_code == 403
        assert client.get(f"/api/v1/admin/plaid/logins/{login.id}/raw", params={"product": "accounts"}).status_code == 403


def test_one_account_can_be_asked_for_and_the_securities_follow_it(db, login):
    both = plaid_inspector.inspect(db, login, "holdings", client=FakePlaid())["response"]
    assert len(both["holdings"]) == 2 and len(both["securities"]) == 2

    out = plaid_inspector.inspect(db, login, "holdings", client=FakePlaid(), account_id="a2")
    assert out["account_id"] == "a2"
    assert [h["security_id"] for h in out["response"]["holdings"]] == ["s-bbb"]
    assert [x["ticker_symbol"] for x in out["response"]["securities"]] == ["BBB"]
    assert out["response"]["accounts"] == [{"account_id": "a2"}]


def test_an_account_the_login_does_not_share_is_a_404_not_an_empty_answer(db, login):
    with pytest.raises(plaid_inspector.InspectError) as nope:
        plaid_inspector.inspect(db, login, "holdings", client=FakePlaid(), account_id="zzz")
    assert nope.value.status_code == 404


def test_the_route_takes_the_account(client, db, login, monkeypatch):
    monkeypatch.setattr(plaid_inspector, "PlaidClient", lambda: FakePlaid())
    body = client.get(f"/api/v1/admin/plaid/logins/{login.id}/raw",
                      params={"product": "holdings", "account_id": "a1"}).json()
    assert [h["security_id"] for h in body["response"]["holdings"]] == ["s-aaa"]
