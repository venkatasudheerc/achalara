"""Who files together for a tax year, confirmed by each person, never inferred.

Nothing is combined for tax by itself: sharing an account, being someone's
spouse (``clients.spouse_id``) or owning an account jointly never puts two
people on one return. A joint return is proposed by one spouse and is in force
for its year only once **each person on it** has confirmed it with their own
sign-in; either may withdraw it. With none in force, everyone is on a return of
their own, which needs no row.

**Consent is the person's own.** An admin or advisor previewing a client
(``as_client``) sees the same answer as the client, but every write here
(propose, confirm, withdraw, the carried loss) needs the client's own login:
this is the one place a preview may not do what the client does.

Only spouses file one return, so the only person who may be proposed is the
viewer's spouse, as both sides record it (``spouse_id``, kept in pairs), and
only once they have a sign-in to confirm with. A person is on at most one open
(proposed or in force) return per year. Postgres cannot hold that in an index:
the year and the withdrawal live on ``tax_returns`` and the person on
``tax_return_members``, and a partial index cannot span two tables, so the
check is made here with both people's rows locked.
"""
from datetime import datetime, timezone
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.models.account import Account, AccountOwner
from app.models.brokerage_connection import BrokerageAccount
from app.models.client import Client
from app.models.tax_return import TaxCarryover, TaxReturn, TaxReturnMember
from app.models.user import ROLE_CLIENT, User
from app.services.account_tax import TAXABLE, tax_treatment
from app.services.auth_service import AuthService
from app.services.portal_service import PortalService


class TaxReturnError(Exception):
    def __init__(self, status_code: int, detail: str):
        super().__init__(detail)
        self.status_code = status_code
        self.detail = detail


def first_name(name: Optional[str]) -> str:
    return (name or "").strip().split(" ")[0] if name else ""


def _now() -> datetime:
    return datetime.now(timezone.utc)


class TaxReturnService:
    """The tax return of one client (the portal's viewer).

    ``advisor_user_id`` is an advisor's preview: the accounts counted as seen
    stop at what is shared with that login, as everywhere in the portal.
    """

    def __init__(self, db: Session, client_id: str, advisor_user_id: Optional[str] = None):
        self.db = db
        self.client_id = client_id
        self.advisor_user_id = advisor_user_id
        self.client = db.get(Client, client_id)

    # -- reading -----------------------------------------------------------

    def open_return(self, client_id: str, year: int) -> Optional[TaxReturn]:
        """The client's joint return for the year that nobody has withdrawn:
        proposed and waiting, or in force."""
        return (
            self.db.query(TaxReturn)
            .join(TaxReturnMember, TaxReturnMember.return_id == TaxReturn.id)
            .filter(
                TaxReturnMember.client_id == client_id,
                TaxReturn.tax_year == year,
                TaxReturn.withdrawn_at.is_(None),
            )
            .first()
        )

    def return_for(self, client_id: str, year: int) -> Optional[TaxReturn]:
        """The joint return in force for the client and year, or None: then the
        client files alone."""
        joint = self.open_return(client_id, year)
        return joint if joint is not None and joint.in_force else None

    def spouse(self) -> Optional[Client]:
        """The viewer's spouse, as both of them record it."""
        if self.client is None or not self.client.spouse_id:
            return None
        other = self.db.get(Client, self.client.spouse_id)
        if other is None or other.spouse_id != self.client.id:
            return None
        return other

    def _members(self, year: int) -> List[str]:
        joint = self.return_for(self.client_id, year)
        if joint is None:
            return [self.client_id]
        return [m.client_id for m in joint.members]

    def accounts_on_return(self, year: int) -> Tuple[List[str], int]:
        """The taxable accounts on the viewer's return for the year, as
        ``(ids the viewer may read for tax, how many they may not)``."""
        readable, hidden = self._on_return(year)
        return sorted(a.id for a, _ in readable), hidden

    def readable(self, year: int) -> List[Tuple[Account, bool]]:
        """The accounts on the viewer's return they may read for tax, each with
        whether it is someone else's (the portal's ``shared``)."""
        return self._on_return(year)[0]

    def _on_return(self, year: int) -> Tuple[List[Tuple[Account, bool]], int]:
        """Which taxable accounts are on the viewer's return, and which of them
        the viewer may read for tax.

        On a joint return in force: every account owned by anyone on it (once,
        however many of them own it). Otherwise the viewer's own accounts,
        never one merely shared with them. An account held for a minor is on
        the minor's return, never the custodian's. Only accounts taxed on what
        they earn each year count (``account_tax.TAXABLE``): a Roth, a 401(k)
        or a 529 is on no return here.

        **A joint return's accounts are read for tax by everyone on it.** Each
        member confirmed it with their own sign-in, and the form combines them,
        so on the Tax page each sees the other's figures, whether or not the
        account itself is shared: that consent reaches the tax figures only,
        and every other screen still follows ``accounts_for_client``. Filing
        alone, or with a return only proposed, nothing of anyone else's is
        read. An advisor's preview stops, as everywhere, at what is shared with
        the advisor; the rest is a count, never a name or a figure.
        """
        members = self._members(year)
        owned = (
            self.db.query(Account)
            .join(AccountOwner, AccountOwner.account_id == Account.id)
            .filter(AccountOwner.client_id.in_(members), Account.beneficiary_id.is_(None))
            .all()
        )
        held_for = (
            self.db.query(Account).filter(Account.beneficiary_id.in_(members)).all()
        )
        accounts = {a.id: a for a in owned + held_for}
        subtypes = {
            row.account_id: row.plaid_subtype
            for row in self.db.query(BrokerageAccount).filter(
                BrokerageAccount.account_id.in_(list(accounts)),
                BrokerageAccount.status == "mapped",
            )
        }
        taxable = [
            a for a in accounts.values()
            if tax_treatment(a, subtypes.get(a.id)) == TAXABLE
        ]
        seen = self._seen_ids()
        joint = len(members) > 1
        if self.advisor_user_id or not joint:
            may_read = [a for a in taxable if a.id in seen]
        else:
            may_read = taxable
        mine = {
            row[0]
            for row in self.db.query(AccountOwner.account_id).filter(
                AccountOwner.client_id == self.client_id
            )
        }
        readable = [
            (a, a.id not in mine and a.beneficiary_id != self.client_id)
            for a in sorted(may_read, key=lambda a: a.id)
        ]
        return readable, len(taxable) - len(readable)

    def _seen_ids(self) -> set:
        """What the viewer may see, exactly as the portal decides it."""
        return {
            a.id for a, _ in PortalService(self.db, self.client_id, self.advisor_user_id).visible
        }

    def carryover(self, year: int) -> Optional[TaxCarryover]:
        joint = self.return_for(self.client_id, year)
        query = self.db.query(TaxCarryover).filter(TaxCarryover.tax_year == year)
        if joint is not None:
            return query.filter(TaxCarryover.return_id == joint.id).first()
        return query.filter(TaxCarryover.client_id == self.client_id).first()

    def view(self, year: int, can_act: bool) -> Dict:
        """Everything the Tax page's filing section shows for the year.
        ``can_act`` is False in a staff preview: the same answer, no actions."""
        spouse = self.spouse()
        auth = AuthService(self.db)
        joint = self.open_return(self.client_id, year)
        you = None
        if joint is not None:
            you = next(m for m in joint.members if m.client_id == self.client_id)
        names = {}
        if joint is not None:
            for m in joint.members:
                person = self.db.get(Client, m.client_id)
                names[m.client_id] = first_name(person.name if person else "")
        proposer = (
            self.db.get(User, joint.proposed_by_user_id)
            if joint is not None and joint.proposed_by_user_id
            else None
        )

        cannot_propose = None  # with a return open, it is confirmed or withdrawn instead
        if joint is not None:
            pass
        elif spouse is None:
            cannot_propose = "Only spouses file one return, and no spouse is recorded."
        elif not auth.has_login(spouse.id):
            cannot_propose = (
                f"{first_name(spouse.name)} needs a sign-in of their own to confirm a joint return."
            )
        elif self.open_return(spouse.id, year) is not None:
            cannot_propose = f"{first_name(spouse.name)} is already on another return for {year}."

        visible, hidden = self.accounts_on_return(year)
        carried = self.carryover(year)
        entered_by = (
            self.db.get(User, carried.entered_by_user_id)
            if carried is not None and carried.entered_by_user_id
            else None
        )
        waiting = joint is not None and you is not None and you.confirmed_at is None
        return {
            "tax_year": year,
            "can_act": can_act,
            "spouse": None if spouse is None else {
                "id": spouse.id,
                "first_name": first_name(spouse.name),
                "has_login": auth.has_login(spouse.id),
            },
            "joint": None if joint is None else {
                "id": joint.id,
                "in_force": joint.in_force,
                "proposed_by_you": proposer is not None and proposer.client_id == self.client_id,
                "members": [
                    {
                        "client_id": m.client_id,
                        "first_name": names[m.client_id],
                        "confirmed": m.confirmed_at is not None,
                        "is_you": m.client_id == self.client_id,
                    }
                    for m in sorted(joint.members, key=lambda m: m.client_id != self.client_id)
                ],
            },
            "filing": "joint" if joint is not None and joint.in_force else "own",
            "waiting_for_you": waiting,
            "can_propose": can_act and cannot_propose is None and joint is None,
            "cannot_propose": cannot_propose,
            "can_confirm": can_act and waiting,
            "can_withdraw": can_act and joint is not None,
            "accounts": {"account_ids": visible, "visible": len(visible), "hidden": hidden},
            "carryover": None if carried is None else {
                "short_term": carried.short_term,
                "long_term": carried.long_term,
                "note": carried.note,
                "entered_at": carried.entered_at,
                "entered_by": first_name(entered_by.name) if entered_by else None,
            },
        }

    # -- writing: the person's own sign-in only ------------------------------

    def _own_sign_in(self, actor: User) -> None:
        """Consent is given by the person, never on their behalf: a staff
        preview, or anyone else's login, is refused (403)."""
        if actor.role != ROLE_CLIENT or actor.client_id != self.client_id:
            raise TaxReturnError(
                403, "Only the person themselves can do this, with their own sign-in."
            )

    def _lock(self, *client_ids: str) -> None:
        """Hold both people's rows until the change is committed, so two
        proposals at once cannot put a person on two returns (Postgres)."""
        (
            self.db.query(Client.id)
            .filter(Client.id.in_(sorted(client_ids)))
            .with_for_update()
            .all()
        )

    def propose(self, actor: User, year: int, partner_id: str) -> TaxReturn:
        """Propose filing one return for ``year`` with the viewer's spouse. The
        proposer's own place is confirmed by proposing; the spouse's waits."""
        self._own_sign_in(actor)
        spouse = self.spouse()
        if spouse is None or spouse.id != partner_id:
            # Any other person, known or not, gets the same answer.
            raise TaxReturnError(422, "Only your spouse can file one return with you.")
        if not AuthService(self.db).has_login(spouse.id):
            raise TaxReturnError(
                409,
                f"{first_name(spouse.name)} needs a sign-in of their own to confirm a joint return.",
            )
        self._lock(self.client_id, spouse.id)
        if self.open_return(self.client_id, year) is not None:
            raise TaxReturnError(409, f"You are already on a return for {year}.")
        if self.open_return(spouse.id, year) is not None:
            raise TaxReturnError(
                409, f"{first_name(spouse.name)} is already on another return for {year}."
            )
        now = _now()
        joint = TaxReturn(tax_year=year, proposed_by_user_id=actor.id)
        joint.members = [
            TaxReturnMember(
                client_id=self.client_id, confirmed_at=now, confirmed_by_user_id=actor.id
            ),
            TaxReturnMember(client_id=spouse.id),
        ]
        self.db.add(joint)
        self.db.commit()
        return joint

    def _member_of(self, return_id: str) -> Tuple[TaxReturn, TaxReturnMember]:
        joint = self.db.get(TaxReturn, return_id)
        member = None
        if joint is not None:
            member = next((m for m in joint.members if m.client_id == self.client_id), None)
        if member is None:
            raise TaxReturnError(404, "Return not found")
        if joint.withdrawn_at is not None:
            raise TaxReturnError(409, "This return was withdrawn.")
        return joint, member

    def confirm(self, actor: User, return_id: str) -> TaxReturn:
        """The viewer's own confirmation. Once everyone on it has confirmed,
        the return is in force."""
        self._own_sign_in(actor)
        joint, member = self._member_of(return_id)
        if member.confirmed_at is not None:
            raise TaxReturnError(409, "You have already confirmed this return.")
        member.confirmed_at = _now()
        member.confirmed_by_user_id = actor.id
        self.db.commit()
        return joint

    def withdraw(self, actor: User, return_id: str) -> TaxReturn:
        """Either person ends a joint return, proposed or in force; each is
        then on their own return. The row is kept."""
        self._own_sign_in(actor)
        joint, _ = self._member_of(return_id)
        joint.withdrawn_at = _now()
        self.db.commit()
        return joint

    def set_carryover(
        self,
        actor: User,
        year: int,
        short_term: Decimal,
        long_term: Decimal,
        note: Optional[str] = None,
    ) -> TaxCarryover:
        """The loss carried into ``year`` as the prior return states it, for the
        viewer's return: the joint one when in force (any member may enter it),
        else the viewer's own. Both amounts are zero or less."""
        self._own_sign_in(actor)
        if short_term > 0 or long_term > 0:
            raise TaxReturnError(422, "A carried loss is entered as zero or less.")
        row = self.carryover(year)
        if row is None:
            joint = self.return_for(self.client_id, year)
            row = TaxCarryover(
                tax_year=year,
                return_id=joint.id if joint is not None else None,
                client_id=None if joint is not None else self.client_id,
            )
            self.db.add(row)
        row.short_term = short_term
        row.long_term = long_term
        row.note = (note or "").strip() or None
        row.entered_by_user_id = actor.id
        row.entered_at = _now()
        self.db.commit()
        return row

    def clear_carryover(self, actor: User, year: int) -> None:
        """Back to "not entered"."""
        self._own_sign_in(actor)
        row = self.carryover(year)
        if row is not None:
            self.db.delete(row)
            self.db.commit()
