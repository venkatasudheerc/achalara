"""Tax returns: who files together, confirmed by each person, never inferred.

Every name, account and figure here is invented.
"""
from decimal import Decimal as D

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError

from app.main import app
from app.models.account import Account, AccountOwner
from app.models.client import Client
from app.models.tax_return import TaxCarryover, TaxReturn
from app.models.user import AccountAccess, User
from app.services.auth_service import AuthService
from app.services.tax_return_service import TaxReturnError, TaxReturnService

YEAR = 2026
PASSWORD = "a long passphrase 2026"


def _login(db, client):
    """A client's own sign-in (an accepted invite)."""
    service = AuthService(db)
    token, _ = service.invite_client(client.id)
    service.accept_link(token, PASSWORD)
    return db.query(User).filter(User.client_id == client.id).one()


@pytest.fixture
def family(db):
    """Pat and Sam, spouses with sign-ins; Kit, Pat's minor; Lee, a friend.

    Pat: a brokerage account, a Roth IRA, a 401(k), a custodial account held for
    Kit. Pat and Sam: a joint brokerage account. Sam: a brokerage account shared
    with Pat, and one not shared with Pat.
    """
    pat = Client(name="Pat Example", email="pat@example.com")
    sam = Client(name="Sam Example", email="sam@example.com")
    kit = Client(name="Kit Example")
    lee = Client(name="Lee Friend", email="lee@example.com")
    db.add_all([pat, sam, kit, lee])
    db.flush()
    AuthService(db).set_spouse(pat.id, sam.id)
    kit.guardian_id = pat.id

    def account(owner, name, kind, **extra):
        row = Account(client_id=owner.id, name=name, kind=kind, **extra)
        db.add(row)
        db.flush()
        return row

    a = {
        "pat_brokerage": account(pat, "Individual Brokerage", "taxable"),
        "pat_roth": account(pat, "Roth IRA", "retirement"),
        "pat_401k": account(pat, "Example Co 401(k)", "retirement"),
        "kit_custodial": account(pat, "Custodial Account", "kids", beneficiary_id=kit.id),
        "joint": account(pat, "Joint Brokerage", "taxable"),
        "sam_shared": account(sam, "Sam Brokerage", "taxable"),
        "sam_private": account(sam, "Sam Trading", "taxable"),
    }
    db.add(AccountOwner(account_id=a["joint"].id, client_id=sam.id))
    db.add(AccountAccess(client_id=pat.id, account_id=a["sam_shared"].id))
    db.commit()
    users = {"pat": _login(db, pat), "sam": _login(db, sam)}
    return {"pat": pat, "sam": sam, "kit": kit, "lee": lee, "users": users, **a}


def _signed_in(email):
    browser = TestClient(app)
    assert browser.post(
        "/api/v1/auth/login", json={"email": email, "password": PASSWORD}
    ).status_code == 200
    return browser


def _svc(db, client):
    return TaxReturnService(db, client.id)


# -- propose, confirm, withdraw ----------------------------------------------


def test_a_joint_return_is_in_force_only_once_both_confirm(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)

    assert _svc(db, pat).return_for(pat.id, YEAR) is None  # Sam has not confirmed
    pat_view = _svc(db, pat).view(YEAR, can_act=True)
    assert pat_view["filing"] == "own" and pat_view["joint"]["in_force"] is False
    assert pat_view["waiting_for_you"] is False and pat_view["can_confirm"] is False
    sam_view = _svc(db, sam).view(YEAR, can_act=True)
    assert sam_view["waiting_for_you"] is True and sam_view["can_confirm"] is True
    assert sam_view["joint"]["members"][0] == {
        "client_id": sam.id, "first_name": "Sam", "confirmed": False, "is_you": True,
    }

    _svc(db, sam).confirm(users["sam"], joint.id)
    assert _svc(db, pat).return_for(pat.id, YEAR).id == joint.id
    assert _svc(db, sam).view(YEAR, can_act=True)["filing"] == "joint"


def test_either_person_withdraws_and_each_is_on_their_own_again(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    _svc(db, sam).confirm(users["sam"], joint.id)

    _svc(db, sam).withdraw(users["sam"], joint.id)
    assert _svc(db, pat).return_for(pat.id, YEAR) is None
    assert db.get(TaxReturn, joint.id).withdrawn_at is not None  # kept
    view = _svc(db, pat).view(YEAR, can_act=True)
    assert view["joint"] is None and view["can_propose"] is True
    with pytest.raises(TaxReturnError) as refused:
        _svc(db, pat).confirm(users["pat"], joint.id)
    assert refused.value.status_code == 409


def test_only_a_spouse_can_be_proposed(db, family):
    pat, users = family["pat"], family["users"]
    for other in (family["lee"], family["kit"]):
        with pytest.raises(TaxReturnError) as refused:
            _svc(db, pat).propose(users["pat"], YEAR, other.id)
        assert refused.value.status_code == 422
    with pytest.raises(TaxReturnError) as refused:
        _svc(db, pat).propose(users["pat"], YEAR, "no-such-person")
    assert refused.value.status_code == 422


def test_a_spouse_with_no_sign_in_cannot_be_on_a_joint_return(db):
    ash = Client(name="Ash Example", email="ash@example.com")
    rin = Client(name="Rin Example", email="rin@example.com")
    db.add_all([ash, rin])
    db.flush()
    AuthService(db).set_spouse(ash.id, rin.id)
    db.commit()
    ash_login = _login(db, ash)
    view = _svc(db, ash).view(YEAR, can_act=True)
    assert view["can_propose"] is False and "Rin needs a sign-in" in view["cannot_propose"]
    with pytest.raises(TaxReturnError) as refused:
        _svc(db, ash).propose(ash_login, YEAR, rin.id)
    assert refused.value.status_code == 409


def test_one_return_per_person_per_year(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    for who, partner in (("pat", sam), ("sam", pat)):
        with pytest.raises(TaxReturnError) as refused:
            _svc(db, family[who]).propose(users[who], YEAR, partner.id)
        assert refused.value.status_code == 409
    # Another year is its own question.
    _svc(db, pat).propose(users["pat"], YEAR + 1, sam.id)


def test_nobody_confirms_for_another(db, family):
    """Pat's login cannot confirm Sam's place, and an admin cannot either."""
    pat, sam, users = family["pat"], family["sam"], family["users"]
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    admin = User(id="admin-1", email="admin@example.com", name="Admin", role="admin")
    for actor in (users["pat"], admin):
        with pytest.raises(TaxReturnError) as refused:
            _svc(db, sam).confirm(actor, joint.id)
        assert refused.value.status_code == 403
    assert _svc(db, pat).return_for(pat.id, YEAR) is None


# -- the accounts on the return ------------------------------------------------


def test_filing_alone_counts_only_the_viewers_own_taxable_accounts(db, family):
    visible, hidden = _svc(db, family["pat"]).accounts_on_return(YEAR)
    # Not the Roth, the 401(k), the custodial account held for Kit, nor Sam's
    # account merely shared with Pat.
    assert set(visible) == {family["pat_brokerage"].id, family["joint"].id}
    assert hidden == 0


def test_a_joint_return_is_read_by_both_whether_or_not_an_account_is_shared(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    # Only proposed: nothing of Sam's that is not shared with Pat is read.
    visible, hidden = _svc(db, pat).accounts_on_return(YEAR)
    assert family["sam_private"].id not in visible

    _svc(db, sam).confirm(users["sam"], joint.id)
    visible, hidden = _svc(db, pat).accounts_on_return(YEAR)
    # Every taxable account on the return, the joint one once, Sam's private one included.
    assert sorted(visible) == sorted([
        family["pat_brokerage"].id, family["joint"].id,
        family["sam_shared"].id, family["sam_private"].id,
    ])
    assert hidden == 0
    view = _svc(db, pat).view(YEAR, can_act=True)
    assert view["accounts"] == {"account_ids": sorted(visible), "visible": 4, "hidden": 0}
    # Read as someone else's: Sam's two, and not Pat's own or the joint one.
    theirs = {a.id for a, other in _svc(db, pat).readable(YEAR) if other}
    assert theirs == {family["sam_shared"].id, family["sam_private"].id}

    # Sam reads Pat's brokerage for tax, though Pat never shared it.
    sam_visible, sam_hidden = _svc(db, sam).accounts_on_return(YEAR)
    assert family["pat_brokerage"].id in sam_visible and sam_hidden == 0

    # Stopping filing together reads only one's own again.
    _svc(db, pat).withdraw(users["pat"], joint.id)
    visible, _ = _svc(db, pat).accounts_on_return(YEAR)
    assert family["sam_private"].id not in visible and family["sam_shared"].id not in visible


def test_an_advisors_preview_of_a_joint_return_stops_at_what_is_shared_with_the_advisor(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    _svc(db, sam).confirm(users["sam"], joint.id)
    advisor = User(email="adv@example.com", name="Ari Advisor", role="advisor")
    db.add(advisor)
    db.flush()
    db.add(AccountAccess(user_id=advisor.id, account_id=family["pat_brokerage"].id))
    db.commit()
    visible, hidden = TaxReturnService(db, pat.id, advisor.id).accounts_on_return(YEAR)
    assert visible == [family["pat_brokerage"].id] and hidden == 3


def test_a_custodial_account_is_on_the_minors_own_return(db, family):
    visible, hidden = _svc(db, family["kit"]).accounts_on_return(YEAR)
    assert visible == [family["kit_custodial"].id] and hidden == 0


# -- the loss carried in -------------------------------------------------------


def test_a_carried_loss_is_not_entered_until_it_is(db, family):
    pat, users = family["pat"], family["users"]
    assert _svc(db, pat).view(YEAR, can_act=True)["carryover"] is None
    _svc(db, pat).set_carryover(users["pat"], YEAR, D("-1200"), D("-3000"), "From the 2025 return")
    carried = _svc(db, pat).view(YEAR, can_act=True)["carryover"]
    assert (carried["short_term"], carried["long_term"]) == (D("-1200"), D("-3000"))
    assert carried["entered_by"] == "Pat"
    with pytest.raises(TaxReturnError) as refused:
        _svc(db, pat).set_carryover(users["pat"], YEAR, D("50"), D("0"))
    assert refused.value.status_code == 422
    _svc(db, pat).clear_carryover(users["pat"], YEAR)
    assert _svc(db, pat).view(YEAR, can_act=True)["carryover"] is None


def test_a_joint_returns_carried_loss_is_entered_by_either_member(db, family):
    pat, sam, users = family["pat"], family["sam"], family["users"]
    _svc(db, pat).set_carryover(users["pat"], YEAR, D("-100"), D("0"))  # Pat's own
    joint = _svc(db, pat).propose(users["pat"], YEAR, sam.id)
    _svc(db, sam).confirm(users["sam"], joint.id)
    assert _svc(db, pat).view(YEAR, can_act=True)["carryover"] is None  # the joint one: not entered

    _svc(db, sam).set_carryover(users["sam"], YEAR, D("-500"), D("-700"))
    carried = _svc(db, pat).view(YEAR, can_act=True)["carryover"]
    assert carried["long_term"] == D("-700") and carried["entered_by"] == "Sam"


def test_the_carryover_table_holds_its_rules(db, family):
    pat_id = family["pat"].id
    for row in (
        TaxCarryover(tax_year=YEAR, short_term=D("0"), long_term=D("0")),  # no owner
        TaxCarryover(tax_year=YEAR, client_id=pat_id, return_id="r", short_term=D("0"), long_term=D("0")),
        TaxCarryover(tax_year=YEAR, client_id=pat_id, short_term=D("10"), long_term=D("0")),  # a gain
    ):
        savepoint = db.begin_nested()
        db.add(row)
        with pytest.raises(IntegrityError):
            db.flush()
        savepoint.rollback()


# -- the routes ----------------------------------------------------------------


def test_the_routes_propose_and_confirm_with_each_persons_own_sign_in(anon_client, db, family):
    pat, sam = _signed_in("pat@example.com"), _signed_in("sam@example.com")
    path = "/api/v1/portal/tax/returns"

    first = pat.get(path, params={"year": YEAR})
    assert first.status_code == 200
    assert first.json()["spouse"]["first_name"] == "Sam" and first.json()["can_propose"] is True

    proposed = pat.post(path, json={"tax_year": YEAR, "partner_id": family["sam"].id})
    assert proposed.status_code == 201 and proposed.json()["filing"] == "own"
    return_id = proposed.json()["joint"]["id"]

    waiting = sam.get(path, params={"year": YEAR}).json()
    assert waiting["waiting_for_you"] is True
    confirmed = sam.post(f"{path}/{return_id}/confirm")
    assert confirmed.status_code == 200 and confirmed.json()["filing"] == "joint"

    carried = pat.put("/api/v1/portal/tax/carryover",
                      json={"tax_year": YEAR, "short_term": -250, "long_term": 0})
    assert carried.json()["carryover"]["short_term"] == -250
    positive = pat.put("/api/v1/portal/tax/carryover",
                       json={"tax_year": YEAR, "short_term": 5, "long_term": 0})
    assert positive.status_code == 422


def test_a_staff_preview_sees_the_answer_but_cannot_consent(client, db, family):
    """403: the preview is understood and refused. Consent is the person's own,
    so this is not a conflict of state (409) but who is asking."""
    path = "/api/v1/portal/tax/returns"
    as_pat = {"as_client": family["pat"].id}
    seen = client.get(path, params={"year": YEAR, **as_pat})
    assert seen.status_code == 200
    body = seen.json()
    assert body["can_act"] is False and body["can_propose"] is False

    refused = client.post(path, params=as_pat, json={"tax_year": YEAR, "partner_id": family["sam"].id})
    assert refused.status_code == 403
    joint = _svc(db, family["sam"]).propose(family["users"]["sam"], YEAR, family["pat"].id)
    assert client.get(path, params={"year": YEAR, **as_pat}).json()["can_confirm"] is False
    assert client.post(f"{path}/{joint.id}/confirm", params=as_pat).status_code == 403
    assert client.post(f"{path}/{joint.id}/withdraw", params=as_pat).status_code == 403
    assert client.put("/api/v1/portal/tax/carryover", params=as_pat,
                      json={"tax_year": YEAR, "short_term": -1, "long_term": 0}).status_code == 403
    assert client.delete("/api/v1/portal/tax/carryover",
                         params={"year": YEAR, **as_pat}).status_code == 403
    assert _svc(db, family["pat"]).return_for(family["pat"].id, YEAR) is None
