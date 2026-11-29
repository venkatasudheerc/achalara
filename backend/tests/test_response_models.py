"""Routes that once returned a plain dictionary answer through their response model.

Each is called once with data, so a model that no longer fits what the route
builds fails here (a 500) rather than on a screen.
"""
from tests.conftest import create_test_strategy


def _trade(client, sleeve_id, day, action, quantity, price, symbol="AAA"):
    response = client.post(
        "/api/v1/trades/",
        json={
            "sleeve_id": sleeve_id,
            "trade_date": day,
            "symbol": symbol,
            "action": action,
            "quantity": quantity,
            "price": price,
            "commission": 0.0,
        },
    )
    assert response.status_code == 201


def _setup(client):
    client_id, account_id, sleeve_id = create_test_strategy(
        client, client_email="models@example.com"
    )
    _trade(client, sleeve_id, "2024-01-15", "BUY", 10, 100.0)
    _trade(client, sleeve_id, "2024-03-15", "SELL", 4, 120.0)
    return client_id, account_id, sleeve_id


def test_returns_series_at_every_level(client):
    client_id, account_id, sleeve_id = _setup(client)
    strategy_id = client.get(
        f"/api/v1/clients/{client_id}/accounts/{account_id}/sleeves/{sleeve_id}"
    ).json()["strategy_id"]
    account = f"/api/v1/clients/{client_id}/accounts/{account_id}"
    for level, ident, url in (
        ("client", client_id, f"/api/v1/clients/{client_id}"),
        ("account", account_id, account),
        ("sleeve", sleeve_id, f"{account}/sleeves/{sleeve_id}"),
        ("strategy", strategy_id, f"/api/v1/strategies/{strategy_id}"),
    ):
        response = client.get(f"{url}/performance/returns-series")
        assert response.status_code == 200, (level, response.text)
        body = response.json()
        assert body["level"] == level and body["id"] == ident
        assert body["series"], level
        assert set(body["series"][0]) == {"date", "twr_cumul", "mwr_cumul"}


def test_trade_lists_name_each_trades_sleeve(client):
    client_id, account_id, sleeve_id = _setup(client)
    sleeve = client.get(
        f"/api/v1/clients/{client_id}/accounts/{account_id}/sleeves/{sleeve_id}/trades"
    ).json()
    everyone = client.get(f"/api/v1/clients/{client_id}/trades").json()
    assert sleeve["total"] == everyone["total"] == 2
    assert [t["action"] for t in sleeve["trades"]] == ["SELL", "BUY"]
    assert {t["sleeve_id"] for t in sleeve["trades"] + everyone["trades"]} == {sleeve_id}
    assert sleeve["trades"][0]["quantity"] == 4.0 and sleeve["trades"][0]["notes"] == ""
    assert (everyone["skip"], everyone["limit"]) == (0, 100)


def test_positions_of_a_client_and_an_account(client):
    client_id, account_id, _ = _setup(client)
    whole = client.get(f"/api/v1/clients/{client_id}/positions").json()
    one = client.get(f"/api/v1/clients/{client_id}/accounts/{account_id}/positions").json()
    assert whole.pop("client_id") == client_id and one.pop("account_id") == account_id
    assert whole == one
    assert one["positions_count"] == 1 and one["positions"][0]["symbol"] == "AAA"
    assert set(one["positions"][0]) == {
        "symbol", "quantity", "cost_basis", "avg_cost", "current_price",
        "market_value", "unrealized_gain", "unrealized_gain_pct", "trades_count",
    }


def test_one_account_reads_as_the_list_gives_it(client):
    client_id, account_id, _ = _setup(client)
    base = f"/api/v1/clients/{client_id}/accounts"
    listed = next(a for a in client.get(base).json() if a["id"] == account_id)
    one = client.get(f"{base}/{account_id}").json()
    assert one == listed
    assert one["owner_name"] == "Test Client" and one["shared"] is False

    changed = client.patch(f"{base}/{account_id}", json={"cost_basis_method": "MIN_TAX"})
    assert changed.status_code == 200
    assert changed.json() == {**listed, "cost_basis_method": "MIN_TAX"}

    made = client.post(base, json={"name": "Second"})
    assert made.status_code == 201
    assert made.json()["description"] == "" and made.json()["owner_name"] == "Test Client"


def test_sleeves_list_names_the_strategy(client):
    client_id, account_id, sleeve_id = _setup(client)
    sleeves = client.get(f"/api/v1/clients/{client_id}/accounts/{account_id}/sleeves").json()
    assert sleeves == [
        {
            "id": sleeve_id,
            "account_id": account_id,
            "strategy_id": sleeves[0]["strategy_id"],
            "strategy_name": "Test Strategy",
        }
    ]


def test_manual_prices_say_what_was_set(client):
    client_id, account_id, sleeve_id = _setup(client)
    body = client.post(
        f"/api/v1/clients/{client_id}/accounts/{account_id}/sleeves/{sleeve_id}/market-prices",
        json={"prices": {"AAA": 130.0}},
    ).json()
    assert body == {"status": "success", "updated": 1, "prices": {"AAA": 130.0}}


def test_rebuild_says_how_much_it_wrote(client):
    _, account_id, _ = _setup(client)
    one = client.post("/api/v1/admin/rebuild-performance", params={"account_id": account_id})
    assert one.status_code == 200
    body = one.json()
    assert body["status"] == "success" and body["accounts_rebuilt"] == 1
    assert isinstance(body["rows_written"], int)
