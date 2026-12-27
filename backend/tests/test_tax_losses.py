"""The Tax page's "Losses you can use": holdings at a loss on the viewer's return,
by term, and the wash-sale watch. Every name, account and figure here is invented.
"""
from datetime import date

import pytest

from app.models.account import Account
from app.services import live_quotes, tax_losses_service
from app.services.tax_losses_service import TaxLossesService
from app.services.tax_return_service import TaxReturnService
from tests.test_tax_returns import YEAR, _signed_in, family  # noqa: F401 - fixture
from tests.test_tax_year import _sleeve, _trade

TODAY = date(2026, 12, 20)
PRICES = {"XYZ": 8, "BBB": 55, "CCC": 25, "DDD": 4}


@pytest.fixture
def held(db, family, monkeypatch):
    """Pat's brokerage: XYZ bought long ago and again this month, BBB at a gain,
    CCC a year old in days, AAA sold at a loss this month. Pat's Roth bought AAA
    after that sale. Sam's private account holds DDD at a loss."""
    live_quotes.forget()
    monkeypatch.setattr(live_quotes, "_fetch", lambda symbols: {s: PRICES[s] for s in symbols if s in PRICES})
    brokerage = _sleeve(db, family["pat_brokerage"])
    _trade(db, brokerage, date(2024, 3, 1), "BUY", "10", "10")            # long-term, 10 × -2
    _trade(db, brokerage, date(2026, 12, 10), "BUY", "5", "12")           # short-term, 5 × -4; recent
    _trade(db, brokerage, date(2026, 9, 20), "BUY", "4", "50", "BBB")     # a gain
    _trade(db, brokerage, date(2025, 12, 25), "BUY", "2", "30", "CCC")    # long-term on 2026-12-26
    _trade(db, brokerage, date(2026, 11, 2), "BUY", "10", "20", "AAA")
    _trade(db, brokerage, date(2026, 12, 5), "SELL", "10", "15", "AAA")   # a $50 loss
    roth = _sleeve(db, family["pat_roth"])
    _trade(db, roth, date(2026, 12, 15), "BUY", "3", "16", "AAA")         # after the loss
    private = _sleeve(db, family["sam_private"])
    _trade(db, private, date(2026, 6, 1), "BUY", "10", "5", "DDD")        # 10 × -1
    db.commit()
    return family


def _losses(db, client):
    return TaxLossesService(db, client.id).losses(today=TODAY)


def test_holdings_at_a_loss_are_split_by_term_at_todays_price(db, held):
    found = _losses(db, held["pat"])
    assert found["short_term_loss"] == pytest.approx(-30)  # XYZ's new lot -20, CCC -10
    assert found["long_term_loss"] == pytest.approx(-20)   # XYZ's old lot
    symbols = [h["symbol"] for h in found["holdings"]]
    assert symbols == ["XYZ", "CCC"]  # worst first; BBB is at a gain; Sam's DDD is not Pat's
    xyz = found["holdings"][0]
    assert (xyz["cost"], xyz["value"], xyz["loss"]) == (pytest.approx(160), pytest.approx(120), pytest.approx(-40))
    assert xyz["custodian_cost"] is None  # the same cost both ways: nothing to say
    assert xyz["bought_recently"]["date"] == date(2026, 12, 10)
    assert xyz["bought_recently"]["until"] == date(2027, 1, 9)
    assert found["turning_long_term"][0]["symbol"] == "CCC"
    assert found["turning_long_term"][0]["date"] == date(2026, 12, 26)


def test_a_recent_loss_sale_is_watched_across_the_viewers_retirement_accounts(db, held):
    sale = _losses(db, held["pat"])["recent_loss_sales"]
    assert [(s["symbol"], s["date"], s["loss"], s["until"]) for s in sale] == [
        ("AAA", date(2026, 12, 5), pytest.approx(-50), date(2027, 1, 4)),
    ]
    # The Roth's purchase is the custodian's to miss: it is in another account.
    assert [(b["account_id"], b["date"]) for b in sale[0]["bought_since"]] == [
        (held["pat_roth"].id, date(2026, 12, 15)),
    ]


def test_a_joint_return_reads_the_spouses_own_account_and_says_what_it_cannot(db, held):
    pat, sam, users = held["pat"], held["sam"], held["users"]
    assert "DDD" not in [h["symbol"] for h in _losses(db, pat)["holdings"]]
    db.add(Account(client_id=sam.id, name="Sam Example IRA", kind="retirement"))
    db.commit()
    joint = TaxReturnService(db, pat.id).propose(users["pat"], YEAR, sam.id)
    TaxReturnService(db, sam.id).confirm(users["sam"], joint.id)
    found = _losses(db, pat)
    ddd = next(h for h in found["holdings"] if h["symbol"] == "DDD")
    assert (ddd["owner"], ddd["loss"]) == ("Sam", pytest.approx(-10))
    assert found["spouse_retirement_not_read"] is True  # Sam's IRA is not shared with Pat


def test_an_incomplete_record_is_named_and_left_out(db, held, monkeypatch):
    def health(db, account, today=None):
        bad = account.id == held["pat_brokerage"].id
        return {"state": "incomplete" if bad else "complete", "download_from": date(2026, 4, 1) if bad else None}

    monkeypatch.setattr(tax_losses_service, "account_health", health)
    found = _losses(db, held["pat"])
    assert found["holdings"] == [] and found["recent_loss_sales"] == []
    assert [(a["account_id"], a["download_from"]) for a in found["left_out"]] == [
        (held["pat_brokerage"].id, date(2026, 4, 1)),
    ]


def test_the_route_answers_the_signed_in_client(anon_client, db, held):
    answer = _signed_in("pat@example.com").get("/api/v1/portal/tax/losses")
    assert answer.status_code == 200, answer.text
    assert {"holdings", "recent_loss_sales", "turning_long_term", "carried"} <= set(answer.json())
