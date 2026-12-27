"""The Tax page's "Losses you can use": what the accounts on the viewer's return
hold at a loss today, how long each loss has been held, the wash-sale losses
still carried in shares, and a wash-sale watch.

Facts and dates only. Nothing here says to sell or to buy: it says what is held,
what it cost as the custodian states it, what it is worth now, and which dates a
purchase or a sale would be read against under the wash-sale rule.

Which accounts: exactly ``TaxReturnService.readable`` for this year's return (a
confirmed joint return's every account; otherwise the viewer's own taxable
accounts), and for the watch also the viewer's own retirement accounts in view,
since a purchase there washes a loss for good. A spouse's retirement account is
read only where it is shared with the viewer; the page says the law counts it.

Shares and funds only. Options have no live price here, and a contract is its
own security for the wash-sale rule, so they are counted and named, not priced.
An account whose record is incomplete is left out and named: a missing
transaction could be a sale or a purchase.
"""
from datetime import date, timedelta
from decimal import Decimal
from typing import Dict, List, Optional, Tuple

from sqlalchemy.orm import Session

from app.connectors.models import is_option_symbol
from app.models.account import Account
from app.models.client import Client
from app.models.trade import Trade
from app.services.account_health import INCOMPLETE, account_health
from app.services.account_kind import INVESTED, RETIREMENT, kind_of
from app.services.auth_service import display_name, last_four
from app.services.opening_position import NOT_OPENING
from app.services.portal_service import PortalService
from app.services.tax_lots import LONG_TERM_DAYS
from app.services.tax_return_service import TaxReturnService, first_name

# The wash-sale window: 30 days either side of a sale at a loss. Day 30 counts.
WASH_DAYS = 30
# How far ahead a short-term lot's turning long-term is worth saying.
TURNING_DAYS = 90


def _money(value: Decimal) -> float:
    return float(value.quantize(Decimal("0.01")))


class TaxLossesService:
    def __init__(self, db: Session, client_id: str, advisor_user_id: Optional[str] = None):
        self.db = db
        self.client_id = client_id
        self.advisor_user_id = advisor_user_id

    def losses(self, today: Optional[date] = None) -> Dict:
        today = today or date.today()
        returns = TaxReturnService(self.db, self.client_id, self.advisor_user_id)
        readable = returns.readable(today.year)
        hidden = returns.accounts_on_return(today.year)[1]

        portal = PortalService(self.db, self.client_id, self.advisor_user_id)
        in_view = list(portal.visible)
        # The return's accounts (a spouse's own included on a joint return), then
        # the viewer's retirement accounts in view, for purchases only.
        on_return = {a.id for a, _ in readable}
        extra = [
            (a, shared) for a, shared in in_view
            if a.id not in on_return and kind_of(a) in INVESTED
        ]
        portal.visible = list(readable) + extra

        left_out: List[Dict] = []
        counted: List[Tuple[Account, bool]] = []
        for account, theirs in readable:
            health = account_health(self.db, account, today)
            if health["state"] == INCOMPLETE:
                left_out.append({**self._name(account, theirs), "download_from": health.get("download_from")})
            else:
                counted.append((account, theirs))

        prices = self._prices(portal, {a.id for a, _ in counted})
        holdings, options = self._holdings(portal, counted, prices, today)
        recent_buys = self._recent_buys(portal.visible, today)
        recent_sales = self._recent_loss_sales(portal, counted, today)

        for row in holdings:
            buys = [b for b in recent_buys if b["symbol"] == row["symbol"]]
            if buys and row["loss"] < 0:
                last = max(buys, key=lambda b: b["date"])
                row["bought_recently"] = {**last, "until": last["date"] + timedelta(days=WASH_DAYS)}
        for sale in recent_sales:
            sale["bought_since"] = [b for b in recent_buys if b["symbol"] == sale["symbol"] and b["date"] >= sale["date"]]

        at_loss = [h for h in holdings if h["loss"] < 0]
        return {
            "as_of": today,
            "short_term_loss": _money(sum((Decimal(str(h["short_term_loss"])) for h in at_loss), Decimal(0))),
            "long_term_loss": _money(sum((Decimal(str(h["long_term_loss"])) for h in at_loss), Decimal(0))),
            "carried": round(portal._carried_losses(self._refs(portal, {a.id for a, _ in counted})), 2),
            "holdings": sorted(at_loss, key=lambda h: h["loss"]),
            "turning_long_term": self._turning(holdings, today),
            "recent_loss_sales": recent_sales,
            "options_not_priced": options,
            "left_out": left_out,
            "hidden": hidden,
            # A spouse's retirement account washes a loss by law; it is read only where shared.
            "spouse_retirement_not_read": self._spouse_retirement_unread(returns, in_view, today.year),
        }

    # -- what is held -----------------------------------------------------

    @staticmethod
    def _refs(portal: PortalService, account_ids: set):
        return [r for r in portal._refs() if r.account.id in account_ids]

    def _name(self, account: Account, theirs: bool) -> Dict:
        owner = self.db.get(Client, account.client_id) if theirs else None
        return {
            "account_id": account.id,
            "account_name": account.display_name or display_name(account),
            "last_four": last_four(account),
            "owner": first_name(owner.name) if owner else None,
        }

    @staticmethod
    def _prices(portal: PortalService, account_ids: set) -> Dict[Tuple[str, str], Tuple]:
        """Each holding's price now, by (sleeve, symbol): live where a quote is
        had, else the custodian's, exactly as the Holdings view shows it; with
        the cost and shares the Holdings view gives it (the custodian's own
        cost where it states one)."""
        prices = {}
        for row in portal.positions(live=True)["positions"]:
            if row["account_id"] in account_ids:
                prices[(row["sleeve_id"], row["symbol"])] = (
                    row["price"], row.get("price_source"), row.get("cost_basis"), row.get("quantity"),
                )
        return prices

    def _holdings(self, portal: PortalService, counted, prices, today: date) -> Tuple[List[Dict], int]:
        """Each holding of shares or a fund, its lots split by term at today's price."""
        rows: List[Dict] = []
        options = 0
        names = {a.id: self._name(a, theirs) for a, theirs in counted}
        for ref in self._refs(portal, set(names)):
            for symbol, lots in portal._matched(ref.sleeve.id).get("lots", {}).items():
                if is_option_symbol(symbol):
                    options += 1
                    continue
                price, source, stated, stated_qty = prices.get((ref.sleeve.id, symbol), (None, None, None, None))
                if price is None:
                    continue  # no longer listed by the custodian, or never priced
                now = Decimal(str(price))
                short, long_, cost, value, quantity = Decimal(0), Decimal(0), Decimal(0), Decimal(0), Decimal(0)
                turns: Optional[date] = None
                for lot in lots:
                    qty = Decimal(str(lot["quantity"]))
                    if qty <= 0:
                        continue
                    lot_cost = qty * Decimal(str(lot["tax_unit"]))
                    lot_value = qty * now
                    result = lot_value - lot_cost
                    long_term = (today - lot["held_from"]).days > LONG_TERM_DAYS
                    if long_term:
                        long_ += min(result, Decimal(0))
                    else:
                        short += min(result, Decimal(0))
                        becomes = lot["held_from"] + timedelta(days=LONG_TERM_DAYS + 1)
                        if turns is None or becomes < turns:
                            turns = becomes
                    cost += lot_cost
                    value += lot_value
                    quantity += qty
                if quantity == 0:
                    continue
                rows.append({
                    **names[ref.account.id],
                    "symbol": symbol,
                    "quantity": float(quantity),
                    "price": float(now),
                    "price_source": source,
                    "cost": _money(cost),
                    "value": _money(value),
                    "loss": _money(value - cost),
                    "short_term_loss": _money(short),
                    "long_term_loss": _money(long_),
                    "turns_long_term_on": turns,
                    # The custodian's own cost, where it differs from what the lots add
                    # up to by more than a dollar for the same shares: both are said.
                    "custodian_cost": (
                        float(stated)
                        if stated is not None and stated_qty is not None
                        and Decimal(str(stated_qty)) == quantity
                        and abs(Decimal(str(stated)) - cost) > 1
                        else None
                    ),
                    "bought_recently": None,
                })
        return rows, options

    @staticmethod
    def _turning(holdings: List[Dict], today: date) -> List[Dict]:
        """Holdings with shares that pass a year held in the next 90 days."""
        soon = [
            {k: h[k] for k in ("account_id", "account_name", "last_four", "owner", "symbol", "loss")}
            | {"date": h["turns_long_term_on"]}
            for h in holdings
            if h["turns_long_term_on"] and today < h["turns_long_term_on"] <= today + timedelta(days=TURNING_DAYS)
        ]
        return sorted(soon, key=lambda s: (s["date"], s["symbol"]))

    # -- the wash-sale watch -------------------------------------------------

    def _recent_buys(self, accounts, today: date) -> List[Dict]:
        """Purchases of shares or funds in the last 30 days, in every account read."""
        names = {a.id: self._name(a, theirs) for a, theirs in accounts}
        sleeves = {s.id: a.id for a, _ in accounts for s in a.sleeves}
        if not sleeves:
            return []
        buys = []
        for t in self.db.query(Trade).filter(
            Trade.sleeve_id.in_(list(sleeves)),
            Trade.action == "BUY",
            Trade.trade_date >= today - timedelta(days=WASH_DAYS),
            Trade.trade_date <= today,
            NOT_OPENING,
        ):
            if is_option_symbol(t.symbol):
                continue
            buys.append({**names[sleeves[t.sleeve_id]], "symbol": t.symbol, "date": t.trade_date,
                         "quantity": float(t.quantity)})
        return sorted(buys, key=lambda b: (b["date"], b["symbol"]))

    def _recent_loss_sales(self, portal: PortalService, counted, today: date) -> List[Dict]:
        """Sales at a loss the custodian still reports, in the last 30 days: a
        purchase of the same shares until 30 days after would be read against it."""
        since = today - timedelta(days=WASH_DAYS)
        names = {a.id: self._name(a, theirs) for a, theirs in counted}
        sales: Dict[Tuple[str, str, date], Decimal] = {}
        for account_id in names:
            for lot in portal.realized(start=since, end=today, account_id=account_id)["positions"]:
                if is_option_symbol(lot["symbol"]) or lot["realized_gain"] >= 0:
                    continue
                key = (account_id, lot["symbol"], lot["closed_at"])
                sales[key] = sales.get(key, Decimal(0)) + Decimal(str(lot["realized_gain"]))
        return [
            {**names[account_id], "symbol": symbol, "date": day, "loss": _money(loss),
             "until": day + timedelta(days=WASH_DAYS)}
            for (account_id, symbol, day), loss in sorted(sales.items(), key=lambda kv: (kv[0][2], kv[0][1]))
        ]

    def _spouse_retirement_unread(self, returns: TaxReturnService, in_view, year: int) -> bool:
        """On a joint return, whether the spouse has a retirement account the
        viewer cannot see: its purchases wash a loss by law but are not read."""
        joint = returns.return_for(self.client_id, year)
        if joint is None:
            return False
        others = [m.client_id for m in joint.members if m.client_id != self.client_id]
        seen = {a.id for a, _ in in_view}
        theirs = self.db.query(Account).filter(Account.client_id.in_(others)).all()
        return any(kind_of(a) == RETIREMENT and a.id not in seen for a in theirs)
