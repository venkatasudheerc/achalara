"""Command-line tasks that have no place behind an HTTP route.

    python -m app.cli create-admin --email you@example.com --name "Your Name"
    python -m app.cli set-price --symbol SPX271217P06000000 --date 2026-12-31 --close 312.40
    python -m app.cli load-index-history --full
    python -m app.cli load-index-file --symbol DJI --file dow.csv --source some-name
    python -m app.cli md-index-membership
"""
import argparse
from typing import List, Optional
import getpass
import sys
from datetime import date
from decimal import Decimal, InvalidOperation

from app.db.database import SessionLocal
from app.services.auth_service import (
    MIN_PASSWORD_LENGTH,
    AuthError,
    AuthService,
    password_problems,
)
from app.services.index_history_service import (
    INDICES,
    IndexHistoryService,
    read_csv_bars,
)
from app.services.price_history_service import set_manual_price


def create_admin(email: str, name: str) -> int:
    """Create an admin login. The password is asked for, never passed as an argument."""
    print(
        f"Choose a password: at least {MIN_PASSWORD_LENGTH} characters, with a "
        "letter and a number, and not containing your email's name."
    )
    while True:
        password = getpass.getpass("Password: ")
        # Said at once, before asking for it a second time.
        problems = password_problems(password, email)
        if problems:
            print(" ".join(problems), file=sys.stderr)
            continue
        if password == getpass.getpass("Repeat password: "):
            break
        print("The two passwords differ. Start again.", file=sys.stderr)
    db = SessionLocal()
    try:
        # Read before the session closes; a committed row cannot be read after.
        created = AuthService(db).create_admin(email, name, password).email
    except AuthError as error:
        print(error.detail, file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"Admin created: {created}")
    return 0


def set_price(symbol: str, on: str, close: str) -> int:
    """Enter a price by hand: the year-end price an index option is marked to."""
    try:
        day, price = date.fromisoformat(on), Decimal(close)
    except (ValueError, InvalidOperation):
        print("Give the date as YYYY-MM-DD and the price as a number.", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        row = set_manual_price(db, symbol, day, price)
        saved = f"{row.symbol} on {row.price_date}: {row.close}"
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"Price recorded for {saved} (per share, as quoted)")
    return 0


def set_lot_method(last_four: str, method: str, symbol, since, until, apply: bool) -> int:
    """Record the method a brokerage ran past sales with (FIFO or MIN_TAX), from
    its realised lot details. Shows the sales it would change; --apply sets them
    and rebuilds."""
    from app.models.account import Account
    from app.services import lot_methods

    try:
        start = date.fromisoformat(since) if since else None
        end = date.fromisoformat(until) if until else None
    except ValueError:
        print("Give the dates as YYYY-MM-DD.", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        accounts = db.query(Account).filter(Account.last_four == last_four).all()
        if len(accounts) != 1:
            print(f"{len(accounts)} accounts end in {last_four}; give one that is unique.", file=sys.stderr)
            return 1
        try:
            changes = lot_methods.plan(db, accounts[0], method, symbol, start, end)
        except ValueError as error:
            print(error, file=sys.stderr)
            return 1
        for c in changes:
            print(f"{c.day} SELL {c.symbol} {c.quantity:g}: {c.was or 'account default'} -> {method}")
        print(f"{len(changes)} sale(s) read another way now.")
        if apply:
            lot_methods.apply(db, changes, method)
            print("Stored, and the account rebuilt.")
        elif changes:
            print("Nothing written. Add --apply to store them.")
    finally:
        db.close()
    return 0


def set_day_order(last_four: str, symbol: str, day: str, side: str, order, clear: bool, apply: bool) -> int:
    """Record the order a brokerage took one symbol's same-day trades in, from its
    lot details. Lists the day's trades numbered as they are read now; --order
    gives those numbers first to last, --clear forgets a by-hand order, and
    --apply stores it and rebuilds."""
    from app.models.account import Account
    from app.services import same_day_order

    try:
        on = date.fromisoformat(day)
    except ValueError:
        print("Give the date as YYYY-MM-DD.", file=sys.stderr)
        return 1
    try:
        wanted = [int(n) for n in order.split(",")] if order else None
    except ValueError:
        print("Give --order as numbers from the list, such as 2,1.", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        accounts = db.query(Account).filter(Account.last_four == last_four).all()
        if len(accounts) != 1:
            print(f"{len(accounts)} accounts end in {last_four}; give one that is unique.", file=sys.stderr)
            return 1
        trades = same_day_order.trades_on(db, accounts[0], symbol, on, side)
        print(f"{side} {symbol} on {on}, in the order they are read now:")
        for number, t in enumerate(trades, 1):
            mark = f" (set by hand {t.day_position_set_at:%Y-%m-%d})" if t.day_position else ""
            print(f"  {number}. {float(t.quantity):g} @ {float(t.price):.4f}{mark}")
        if len(trades) < 2:
            print("Nothing to order.")
            return 0
        if wanted is None and not clear:
            print("Give --order with these numbers first to last (such as 2,1) to change it.")
            return 0
        if wanted is not None:
            if sorted(wanted) != list(range(1, len(trades) + 1)):
                print(f"Give each of the numbers 1 to {len(trades)} once.", file=sys.stderr)
                return 1
            print("New order: " + ", ".join(
                f"{float(trades[n - 1].quantity):g} @ {float(trades[n - 1].price):.4f}" for n in wanted))
        else:
            print("The by-hand order is forgotten: read in the order they were stored.")
        if apply:
            same_day_order.set_order(db, accounts[0], trades, None if clear else wanted)
            print("Stored, and the account rebuilt.")
        else:
            print("Nothing written. Add --apply to store it.")
    finally:
        db.close()
    return 0


def add_ticker_change(old: str, new: str, on: str) -> int:
    """Record that ``old`` trades as ``new`` from ``on``, then rebuild the
    accounts that traded or held either, so their openings and records follow."""
    from app.services.ticker_changes import record

    try:
        day = date.fromisoformat(on)
    except ValueError:
        print("Give the date as YYYY-MM-DD.", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        rebuilt = record(db, old, new, day, "manual")
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"{old.upper()} is read as {new.upper()} from {day}; {rebuilt} account(s) rebuilt.")
    return 0


def repair_duplicate_splits(apply: bool) -> int:
    """A split recorded twice (the same symbol within three days) makes shares
    that were never held. Shows them; with --apply removes the later copies and
    rebuilds the accounts that traded the symbol. Safe to repeat."""
    from app.services.corporate_actions import repair_duplicate_splits as repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["duplicates"]:
        print("No split is recorded twice.")
        return 0
    for item in result["duplicates"]:
        keep = item["keep"]
        print(f"{item['symbol']}: keep {keep[0]} (x{keep[1]:g}); "
              + ", ".join(f"{d} (x{r:g})" for d, r in item["remove"]) + (" removed" if apply else " would be removed"))
    print(f"{result['rebuilt']} account(s) rebuilt." if apply else "Nothing changed. Add --apply to remove them and rebuild.")
    return 0


def sector_copy() -> int:
    """Copy market data's sector for each held symbol into the app now (the
    morning job does this at 6:20 AM Eastern). Safe to repeat."""
    from app.services.sector_copy import refresh

    db = SessionLocal()
    try:
        changed = refresh(db)
    finally:
        db.close()
    print(f"Sector copy: {changed} row(s) added or changed.")
    return 0


def rebuild_performance(account: Optional[str]) -> int:
    """Rebuild the daily record of every account, or of one by its last four:
    the rebuilt days and the rebuild's daily reading of each holding (what
    drove a period reads it). Observed days are never changed. Safe to repeat."""
    from app.models.brokerage_connection import BrokerageAccount
    from app.services.performance_build_service import PerformanceBuildService

    db = SessionLocal()
    try:
        service = PerformanceBuildService(db)
        if account:
            found = db.query(BrokerageAccount).filter(
                BrokerageAccount.mask == account, BrokerageAccount.status == "mapped"
            ).all()
            if len(found) != 1:
                print(f"No single linked account ends {account}.", file=sys.stderr)
                return 1
            written = {found[0].account_id: service.rebuild_account(found[0].account_id)}
        else:
            written = service.rebuild_all()
    finally:
        db.close()
    print(f"{len(written)} account(s) rebuilt, {sum(written.values())} daily row(s) written.")
    return 0


def plaid_refresh(client: Optional[str]) -> int:
    """The morning's Plaid refresh, now: every active login, or one client's.
    Safe to repeat (rows are matched by Plaid's ids; the cursor only moves
    forward). It records the day before, as the morning job does."""
    from app.models.brokerage_connection import BrokerageConnection
    from app.models.client import Client
    from app.services.plaid_refresh_service import PlaidRefreshService

    db = SessionLocal()
    try:
        logins = db.query(BrokerageConnection).filter(
            BrokerageConnection.source == "plaid", BrokerageConnection.status == "active"
        )
        if client:
            found = (
                db.query(Client)
                .filter((Client.id == client) | (Client.name.ilike(client)))
                .all()
            )
            if len(found) != 1:
                print(f"No single client is called {client!r}.", file=sys.stderr)
                return 1
            logins = logins.filter(BrokerageConnection.client_id == found[0].id)
        service = PlaidRefreshService(db)
        logins = logins.all()
        if not logins:
            print("No active Plaid login to refresh.")
            return 0
        failed = 0
        for login in logins:
            try:
                outcome = service.refresh(login)
            except Exception as error:  # one login never stops the rest
                db.rollback()
                outcome, failed = f"failed ({type(error).__name__})", failed + 1
            print(f"{login.institution or 'A login'}: {outcome}")
        return 1 if failed else 0
    finally:
        db.close()


def repair_feed_twins(apply: bool) -> int:
    """A feed's purchase that a custodian's file already counts (the feed sends one
    row for several of the file's, one per source of a plan's money) is counted
    twice. Shows them; with --apply removes the feed's trade, keeps the file's
    rows and rebuilds. Safe to repeat."""
    from app.services.feed_twins import repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["duplicates"]:
        print("No feed trade repeats a file's.")
        return 0
    for item in result["duplicates"]:
        print(f"{item['date']} {item['action']} {item['quantity']:f} {item['symbol']}: "
              f"is {item['file_rows']} row(s) of the file" + (" (removed)" if apply else ""))
    print(f"{result['rebuilt']} account(s) rebuilt." if apply else "Nothing changed. Add --apply to remove them and rebuild.")
    return 0


def repair_unnamed_on_file(apply: bool) -> int:
    """A feed's trade it could not name that still counts its cash although the
    custodian's file names it, so the trade's cash counts twice. Shows them; with
    --apply the feed's rows keep no cash and the accounts are rebuilt. Safe to repeat."""
    from app.services.unnamed_trades import repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["rows"]:
        print("No feed trade the file names still counts its cash.")
        return 0
    for item in result["rows"]:
        print(f"{item['account']} {item['date']} {item['type']}: the file's row counts it"
              + (" (taken back)" if apply else ""))
    print(f"{result['rebuilt']} account(s) rebuilt." if apply else "Nothing changed. Add --apply to take them back and rebuild.")
    return 0


def repair_bank_sweeps(apply: bool) -> int:
    """Sweeps a cash management account stored as money in or out before they were
    set aside. Shows them; with --apply sets them aside and rebuilds. Safe to repeat."""
    from app.services.bank_sweeps import repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["accounts"]:
        print("No sweep is counted as money in or out.")
        return 0
    for item in result["accounts"]:
        print(f"{item['account']}: {item['rows']} sweep row(s) adding to {item['net']:.2f}"
              + (f", {item['pending']} pending" if item["pending"] else "")
              + (" (set aside)" if apply else ""))
    print(f"{result['rebuilt']} account(s) rebuilt." if apply else "Nothing changed. Add --apply to set them aside and rebuild.")
    return 0


def repair_plan_cash(apply: bool) -> int:
    """Cash a 401(k) or 529's recorded days hold that the plan never held (a balance
    a day newer than its holdings). Shows them; with --apply sets it to nothing and rebuilds."""
    from app.services.plan_cash import repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["accounts"]:
        print("No plan has a recorded day with cash.")
        return 0
    for item in result["accounts"]:
        print(f"{item['account']}: {item['days']} recorded day(s) with cash, {item['first']} to {item['last']}"
              f" ({item['last_cash']:.2f} on the last)" + (" (set to nothing)" if apply else ""))
    print(f"{result['rebuilt']} account(s) rebuilt." if apply else "Nothing changed. Add --apply to set it to nothing and rebuild.")
    return 0


def reread_plaid_history(last_four: Optional[str], apply: bool, add_new: bool = False) -> int:
    """An investment account's whole Plaid history read again by today's reader.
    Shows the stored rows that would read differently; --apply stores them and rebuilds.
    Rows not on file are listed and added only with --add-new."""
    from app.services.plaid_link_service import PlaidLinkService
    from app.services.plaid_reread import reread

    db = SessionLocal()
    try:
        result = reread(db, PlaidLinkService(db), last_four, apply, add_new=add_new)
    finally:
        db.close()
    if not result["accounts"]:
        print("No linked investment account matches that.")
        return 0
    for item in result["accounts"]:
        print(f"{item['account']}: {item['rows']} row(s) from Plaid, {item['new']} not on file")
        for change in item["changed"]:
            print(f"   {change['rows']} {change['symbol'] or '(no symbol)'} row(s): {change['from']} -> {change['to']}")
        for row in item["new_rows"]:
            print(f"   not on file: {row['date']} {row['type']} {row['symbol'] or '(no symbol)'} "
                  f"{row['outcome']} {row['cash']:.2f}" + ("" if add_new and apply else " (left alone)"))
    if not apply:
        print("Nothing changed. Add --apply to store the rows on file that read differently, and rebuild"
              " (--add-new also adds the rows not on file).")
    else:
        print("Stored and rebuilt." + ("" if add_new else " Rows not on file were left alone."))
    return 0


def move_named_funds(apply: bool) -> int:
    """Holdings with no ticker (a plan's trust, a 529's portfolio) are funds: shows those
    outside an account's Mutual funds strategy; --apply moves them there and rebuilds."""
    from app.services.fund_placement import repair

    db = SessionLocal()
    try:
        result = repair(db, apply)
    finally:
        db.close()
    if not result["moves"]:
        print("Every holding with no ticker is in its account's Mutual funds strategy.")
        return 0
    for item in result["moves"]:
        print(f"{item['account']}: {', '.join(item['symbols'])} from {item['from']} to {item['to']}"
              + (" (moved)" if apply else ""))
    print("Moved and rebuilt." if apply else "Nothing changed. Add --apply to move them and rebuild.")
    return 0


def plaid_securities(client: Optional[str]) -> int:
    """Read only: what Plaid calls each security a login holds (name, type,
    ticker, CUSIP, ISIN) and whether the app reads it. A holding with no ticker
    is not read, so it is left out of the account's holdings; this shows what
    else Plaid gives for it. No quantity, value or access key is printed."""
    from app.connectors.plaid_connector import PlaidClient, configured
    from app.models.brokerage_connection import BrokerageConnection
    from app.models.client import Client
    from app.services.plaid_link_service import PlaidLinkService

    if not configured():
        print("Plaid is not set up on this machine.", file=sys.stderr)
        return 1
    db = SessionLocal()
    try:
        logins = db.query(BrokerageConnection).filter(
            BrokerageConnection.source == "plaid", BrokerageConnection.status == "active"
        )
        if client:
            found = db.query(Client).filter((Client.id == client) | (Client.name.ilike(client))).all()
            if len(found) != 1:
                print(f"No single client is called {client!r}.", file=sys.stderr)
                return 1
            logins = logins.filter(BrokerageConnection.client_id == found[0].id)
        links = PlaidLinkService(db, PlaidClient())
        for login in logins.all():
            try:
                answer = links.client.holdings(links._access_token(login))
            except Exception as error:  # one login never stops the rest
                print(f"{login.institution or 'A login'}: failed ({type(error).__name__})")
                continue
            held = {h.get("security_id") for h in answer.get("holdings") or []}
            print(f"{login.institution or 'A login'}:")
            for sec in answer.get("securities") or []:
                if sec.get("security_id") not in held:
                    continue
                read = bool(sec.get("ticker_symbol")) and sec.get("type") != "derivative"
                print(
                    f"  {'read' if read else 'NOT READ':8} type={sec.get('type')} "
                    f"ticker={sec.get('ticker_symbol')} cusip={sec.get('cusip')} isin={sec.get('isin')} "
                    f"name={sec.get('name')!r}"
                )
        return 0
    finally:
        db.close()


def plaid_raw(
    login: Optional[str], client: Optional[str], product: Optional[str], days: int, rows: int,
    account_id: Optional[str] = None,
) -> int:
    """Read only: Plaid's own answer for one login, as JSON (full account and routing
    numbers removed, the access key never printed). Without --product, lists the logins."""
    import json

    from app.services import plaid_inspector

    db = SessionLocal()
    try:
        if not product:
            for row in plaid_inspector.logins(db):
                print(f"{row['id']}  {row['institution'] or '?':24} {row['status'] or '?':8} {row['client_name'] or '?'}")
            return 0
        if not login:
            print("Name the login with --login (its id, or part of its institution's name).", file=sys.stderr)
            return 1
        try:
            found = plaid_inspector.find_login(db, login, client)
            out = plaid_inspector.inspect(db, found, product, days=days, rows=rows, account_id=account_id)
        except plaid_inspector.InspectError as error:
            print(error.detail, file=sys.stderr)
            return 1
        print(json.dumps(out, indent=2, default=str))
        return 0
    finally:
        db.close()


def compare_feeds(client: str, days: int) -> int:
    """Read only: for a client's new Plaid login, whether its trades match what an
    existing feed of the same account already stored (by id, or by what they were)."""
    from app.models.brokerage_connection import BrokerageAccount, BrokerageConnection
    from app.models.client import Client
    from app.services.feed_compare import compare

    db = SessionLocal()
    try:
        found = (
            db.query(Client).filter((Client.id == client) | (Client.name.ilike(client))).all()
        )
        if len(found) != 1:
            print(f"No single client is called {client!r}.", file=sys.stderr)
            return 1
        logins = (
            db.query(BrokerageConnection)
            .join(BrokerageAccount)
            .filter(
                BrokerageConnection.client_id == found[0].id,
                BrokerageConnection.source == "plaid",
                BrokerageAccount.status == "unmapped",
            )
            .distinct()
            .all()
        )
        if not logins:
            print("No login of this client has accounts waiting to be added.")
            return 0
        for login in logins:
            print(f"{login.institution or 'A login'}:")
            for row in compare(db, login, days):
                label = f"  {row['name']} ··{row['mask'] or '?'}"
                if "error" in row:
                    print(f"{label}: Plaid said: {row['error']}")
                    continue
                print(
                    f"{label}: new login {row['new_login_trades']} trades in {row['days']} days; "
                    f"same id {row['same_id']}, same trade under another id {row['same_trade_other_id']}, "
                    f"not on file {row['not_on_file']} (stored {row['stored_trades']})"
                )
        return 0
    finally:
        db.close()


def load_index_history(symbols, full: bool) -> int:
    """Load or top up the daily bars of the market indices."""
    db = SessionLocal()
    try:
        service = IndexHistoryService(db)
        written = service.refresh(symbols or None, full=full)
        extent = service.extent()
    except ValueError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        db.close()
    for symbol, days in written.items():
        held = extent.get(symbol)
        span = (
            f"on file {held['first']} to {held['last']}, {held['days']} days"
            if held
            else "nothing on file"
        )
        print(f"{symbol}: {days} days written; {span}")
    return 0


def load_index_file(symbol: str, path: str, source: str, replace: bool) -> int:
    """Load an index's daily bars from a downloaded file."""
    db = SessionLocal()
    try:
        bars = read_csv_bars(path)
        written = IndexHistoryService(db).load_file(symbol, bars, source, replace)
    except (OSError, KeyError, ValueError) as error:
        print(f"Could not load {path}: {error}", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(
        f"{symbol.upper()}: {written} days written, {bars[0]['bar_date']} to {bars[-1]['bar_date']}"
    )
    return 0


def md_index_weights() -> int:
    """Store the weights in the index fund files already kept (safe to repeat)."""
    from app.md.database import MdSession
    from app.md.membership import backfill_index_weights

    db = MdSession()
    try:
        added, skipped = backfill_index_weights(db)
        for code, count in added.items():
            print(f"{code}: {count} weights added")
        for line in skipped:  # a file that added nothing says why
            print(f"  {line}")
    finally:
        db.close()
    return 0


def md_index_membership() -> int:
    """Fetch the index funds' holdings now and bring membership up to date."""
    from app.md.database import MdSession
    from app.md.membership import run_index_membership
    from app.md.seed import seed_securities
    from app.services.held_symbols import held_symbols

    app_db = SessionLocal()
    db = MdSession()
    try:
        added = seed_securities(db, held_symbols(app_db), date.today())
        print(f"Held securities added to the security master: {added}")
        print(run_index_membership(db).summary())
    finally:
        db.close()
        app_db.close()
    return 0


def md_identifiers(names_only: bool = False) -> int:
    """Fill in Webull ids, SEC companies and FIGIs now, or with ``names_only`` just the
    Webull list and the names it gives."""
    from app.md.database import MdSession
    from app.md.identifiers import run_identifiers

    db = MdSession()
    try:
        print(run_identifiers(db, date.today(), names_only=names_only))
    finally:
        db.close()
    return 0


def md_classification(refresh: bool) -> int:
    """Work out sectors and industries now."""
    from app.md.classification import run_classification
    from app.md.database import MdSession

    db = MdSession()
    try:
        print(run_classification(db, date.today(), refresh=refresh))
    finally:
        db.close()
    return 0


def md_daily_closes() -> int:
    """Capture the latest day's prices as traded, now."""
    from app.md.closes import run_daily_closes
    from app.md.database import MdSession

    db = MdSession()
    try:
        print(run_daily_closes(db))
    finally:
        db.close()
    return 0


def md_macro_series() -> int:
    """The macro series from FRED now (their whole revision history the first time)."""
    from app.md.database import MdSession
    from app.md.macro import run_macro_series

    db = MdSession()
    try:
        print(run_macro_series(db))
    finally:
        db.close()
    return 0


def md_shiller() -> int:
    """Shiller's S&P data now: price, dividends, earnings and CAPE since 1871."""
    from app.md.database import MdSession
    from app.md.shiller import run_shiller

    db = MdSession()
    try:
        print(run_shiller(db))
    finally:
        db.close()
    return 0


def md_fund_figures() -> int:
    """Today's bond fund yields and BlackRock's forecasts, for the engine (by hand)."""
    from app.md.database import MdSession
    from app.md.fund_figures import FundFigures

    db = MdSession()
    try:
        for line in FundFigures(db).run():
            print(line)
    finally:
        db.close()
    return 0


def md_backfill(symbols: Optional[List[str]], check_only: bool) -> int:
    """Older adjusted closes from Yahoo, checked against Webull's (or the checks alone)."""
    from app.md.backfill import BackfillService
    from app.md.database import MdSession

    db = MdSession()
    try:
        service = BackfillService(db)
        outcomes = service.check_only() if check_only else service.load(symbols)
        for outcome in outcomes:
            print(outcome.line())
        joined = sum(1 for o in outcomes if o.check and o.check.joined)
    finally:
        db.close()
    print(f"{joined} of {len(outcomes)} joined to Webull's history in md.security_close")
    return 0


def md_adjusted_history() -> int:
    """Fetch adjusted history now: in full for securities without it."""
    from app.md.adjusted import run_adjusted_history
    from app.md.database import MdSession

    db = MdSession()
    try:
        print(run_adjusted_history(db))
    finally:
        db.close()
    return 0


def md_index_levels(market: Optional[str] = None) -> int:
    """Fetch index levels now (one market, or each in turn): in full for an index without any."""
    from app.md.database import MdSession
    from app.md.levels import run_index_levels

    db = MdSession()
    try:
        print(run_index_levels(db, market=market))
    finally:
        db.close()
    return 0


def md_refresh_returns() -> int:
    """Refresh the stored week and month return tables now."""
    from app.md.database import MdSession
    from app.md.views import refresh_return_views

    db = MdSession()
    try:
        print(refresh_return_views(db))
    finally:
        db.close()
    return 0


def md_track_fund_list(path: str, apply: bool) -> int:
    """Check a list of funds with Webull; with ``apply``, track the ones it knows."""
    from app.md.closes import read_fund_list, track_fund_list
    from app.md.database import MdSession
    from app.md.webull import WebullClient, WebullError

    webull = WebullClient()
    if not webull.configured():
        print("Webull is not configured; nothing checked", file=sys.stderr)
        return 1
    with open(path, encoding="utf-8") as handle:
        entries = read_fund_list(handle)
    db = MdSession()
    try:
        report = track_fund_list(db, webull, entries, date.today(), apply=apply)
    except WebullError as exc:
        print(f"Webull could not be asked ({exc}); nothing added", file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"{len(entries)} in the list")
    print(f"Already tracked ({len(report['already_tracked'])}): {' '.join(report['already_tracked'])}")
    print(f"Webull lists as ETFs ({len(report['to_add'])}): {' '.join(report['to_add'])}")
    print(f"Webull does not list as ETFs, not added ({len(report['unknown'])}): {' '.join(report['unknown'])}")
    if apply:
        print(f"Added ({len(report['added'])}). Their history loads on the next adjusted-history "
              "run, or now with: python -m app.cli md-adjusted-history")
    else:
        print("Nothing changed. Run again with --apply to add them.")
    return 0


def md_track_fund(symbol: Optional[str], group: Optional[str], remove: bool) -> int:
    """Track a fund (priced each evening), stop tracking one, or list them."""
    from app.md.closes import track_fund, tracked, untrack_fund
    from app.md.database import MdSession

    db = MdSession()
    try:
        if symbol is None:
            for name, asset_group in tracked(db):
                print(f"{asset_group:15} {name}")
            return 0
        if remove:
            if untrack_fund(db, symbol, date.today()):
                print(f"{symbol} is no longer tracked; its prices stay")
                return 0
            print(f"{symbol} is not tracked", file=sys.stderr)
            return 1
        if not group:
            print("--group is needed to track a fund", file=sys.stderr)
            return 1
        track_fund(db, symbol, group.strip().lower(), date.today())
        print(f"{symbol} tracked as {group.strip().lower()}")
    finally:
        db.close()
    return 0


def md_set_sector(symbol: str, sector: Optional[str], industry: Optional[str]) -> int:
    """Set a security's sector and/or industry by hand; never overwritten by a source."""
    from app.md.classification import ClassificationService
    from app.md.database import MdSession
    from app.md.sectors import SECTORS

    codes = {code for code, _, _ in SECTORS}
    if sector and sector not in codes:
        print(f"Sector must be one of: {', '.join(sorted(codes))}", file=sys.stderr)
        return 1
    db = MdSession()
    try:
        ClassificationService(db).set_manual(
            symbol.strip().upper(), sector, industry, date.today()
        )
    except LookupError as error:
        print(error, file=sys.stderr)
        return 1
    finally:
        db.close()
    print(f"{symbol.upper()}: set by hand")
    return 0


def _qty(value) -> str:
    """A quantity as people write it: 100, 2.5, 0.044."""
    return format(abs(Decimal(value)).normalize(), "f")


def _brokerage_account(db, key: str):
    """A brokerage account by its id, or by the last digits of its number."""
    from app.models.brokerage_connection import BrokerageAccount

    account = db.get(BrokerageAccount, key)
    if account is not None:
        return account
    digits = "".join(ch for ch in key if ch.isdigit())
    found = [
        a
        for a in db.query(BrokerageAccount).filter(BrokerageAccount.status == "mapped")
        if digits
        and (
            a.number_last4 == digits[-4:]
            or digits in "".join(ch for ch in (a.name or "") if ch.isdigit())
        )
    ]
    if len(found) == 1:
        return found[0]
    print(
        f"{len(found) or 'No'} mapped accounts match {key!r}; give the brokerage "
        "account's id instead.",
        file=sys.stderr,
    )
    for a in found:
        print(f"  {a.id}  {a.name}", file=sys.stderr)
    return None


def import_vanguard_report(
    account_key: str,
    path: str,
    start: Optional[str],
    end: Optional[str],
    apply: bool,
) -> int:
    """Add the trades and cash rows in Vanguard's activity report that are not on
    file. Shows what it would add; nothing is written without ``apply``."""
    import re
    from pathlib import Path

    from app.services.account_import_service import AccountImportService
    from app.services.connection_service import ConnectionService
    from app.utils.symbols import app_symbol
    from app.services.vanguard_report import (
        ReportError,
        VanguardReportImport,
        read_report,
    )

    file = Path(path)
    try:
        start_day = date.fromisoformat(start) if start else None
        end_day = date.fromisoformat(end) if end else None
        rows = read_report(file)
    except (ValueError, ReportError, OSError) as error:
        print(error, file=sys.stderr)
        return 1

    db = SessionLocal()
    try:
        ba = _brokerage_account(db, account_key)
        if ba is None:
            return 1
        # Vanguard names the download after the account's number: refuse a
        # file that names a different account.
        named = re.findall(r"\d{6,}", file.name)
        account_digits = "".join(ch for ch in ba.name if ch.isdigit())
        if named and not any(n in account_digits for n in named):
            print(
                f"{file.name} names account {named[0]}, not {ba.name}.", file=sys.stderr
            )
            return 1

        importer = VanguardReportImport(db, ConnectionService(db, connector=object()))
        plan = importer.plan(ba, rows, start_day, end_day)
        print(f"{ba.name}")
        print(
            f"  report: {plan.rows} rows, trade dates {plan.first} to {plan.last}"
        )
        print(
            f"  already on file: {plan.held_trades} trades, {plan.held_cash} cash rows"
        )
        print(
            f"  set aside: {dict(plan.skipped) or 'none'}"
        )
        print(f"  to add: {len(plan.trades)} trades, {len(plan.cash)} cash rows, {len(plan.splits)} splits")
        if plan.feed_from:
            print(
                f"  from {plan.feed_from} the feed is the record: {len(plan.left_to_feed)} rows left to it "
                "(only options, splits and mergers are added for those days)"
            )
        for day, count in plan.new_days.items():
            items = [
                f"{t.action.value.lower()} {_qty(t.quantity)} {t.symbol}"
                for r, t in plan.trades
                if r.traded == day
            ] + [f"{c.type.lower()} {c.amount}" for r, c in plan.cash if r.traded == day] + [
                f"split {r.symbol} +{_qty(r.quantity)}" for r in plan.splits if r.traded == day
            ]
            print(f"    {day}: {count}  ({', '.join(items)})")
        renamed = [
            (r, o)
            for r, o in plan.loose_matches
            if app_symbol(o["symbol"]) != app_symbol(r.symbol)
        ]
        dated = len(plan.loose_matches) - len(renamed)
        if dated:
            print(
                f"  {dated} on file a trading day later (options' expiries and "
                "assignments, and the shares they delivered)"
            )
        if renamed:
            print(
                f"  {len(renamed)} on file under another spelling of the symbol "
                "(a delisted stock by name, a renamed one by its new ticker), e.g.:"
            )
            shown = {}
            for row, ours in renamed:
                shown.setdefault((row.symbol, ours["symbol"]), row)
            for (theirs, ours_symbol), row in list(shown.items())[:12]:
                print(f"    {theirs or row.name} = {ours_symbol}")
        if plan.needs_a_look:
            print("  not read (kept with their cash as money in or out, and listed on System status):")
            for row in plan.needs_a_look:
                print(
                    f"    line {row.line}: {row.traded} {row.kind} {row.symbol or row.name} "
                    f"{_qty(row.quantity) if row.quantity else ''} {row.amount or ''}"
                )
        if not apply:
            print("\nNothing written. Add --apply to add these rows.")
            return 0
        if not (plan.trades or plan.cash or plan.splits or plan.needs_a_look or plan.retaxed):
            print("\nNothing to add.")
            return 0
        holdings = AccountImportService(db).last_holdings(ba.account_id)
        result = importer.apply(ba, plan, holdings)
        print(
            f"\nAdded {result['imported']} trades and {result['cash_imported']} cash rows "
            f"({result['duplicates']} recognised as already on file); history rebuilt."
        )
        return 0
    finally:
        db.close()


def split_into_strategies(account_key: Optional[str], apply: bool) -> int:
    """Sort accounts linked as one sleeve into Stocks, ETFs, Mutual funds,
    Options and Cash. Shows what it would do; --apply writes. Safe to repeat."""
    from app.models.account import Account
    from app.models.brokerage_connection import BrokerageAccount
    from app.services import strategy_split

    db = SessionLocal()
    try:
        if account_key:
            one = _brokerage_account(db, account_key)
            if one is None:
                return 1
            links = [one]
        else:
            links = (
                db.query(BrokerageAccount)
                .filter(BrokerageAccount.status == "mapped", BrokerageAccount.account_id.isnot(None))
                .all()
            )
        for link in links:
            account = db.get(Account, link.account_id)
            label = f"{account.display_name or account.name}" + (
                f" ··{link.number_last4}" if link.number_last4 else ""
            )
            plan = strategy_split.plan(db, link)
            if plan.nothing_to_do:
                print(f"{label}: nothing to do")
                continue
            print(f"{label}:")
            if plan.becomes:
                print(f"  its sleeve becomes {plan.becomes}")
            for move in plan.moves:
                shown = ", ".join(move.symbols[:6]) + (" …" if len(move.symbols) > 6 else "")
                print(f"  to {move.to_strategy}: {len(move.symbols)} symbols, {move.trades} trades ({shown})")
            if plan.unnamed_cash:
                print(f"  to Cash: {plan.unnamed_cash} cash rows with no security")
            if plan.untyped:
                print(f"  no type known, stays in Stocks: {', '.join(plan.untyped)}")
            if apply:
                strategy_split.apply(db, link)
                print("  done")
        if not apply:
            print("Nothing written. Run again with --apply to split.")
        return 0
    finally:
        db.close()


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.cli")
    commands = parser.add_subparsers(dest="command", required=True)
    admin = commands.add_parser("create-admin", help="create an admin login")
    admin.add_argument("--email", required=True)
    admin.add_argument("--name", required=True)
    price = commands.add_parser(
        "set-price", help="enter a year-end price for an index option"
    )
    price.add_argument("--symbol", required=True)
    price.add_argument("--date", required=True, help="YYYY-MM-DD")
    price.add_argument("--close", required=True, help="per share, as quoted")
    lots = commands.add_parser(
        "set-lot-method",
        help="record the lot method (FIFO or MIN_TAX) a brokerage ran past sales with, from its lot details (shows only; --apply writes)",
    )
    lots.add_argument("--account", required=True, help="the account's last four")
    lots.add_argument("--method", required=True, choices=["FIFO", "MIN_TAX"])
    lots.add_argument("--symbol", help="one security's sales only")
    lots.add_argument("--from", dest="since", help="sales on or after this day, YYYY-MM-DD")
    lots.add_argument("--to", dest="until", help="sales on or before this day, YYYY-MM-DD")
    lots.add_argument("--apply", action="store_true")
    unnamed = commands.add_parser(
        "repair-unnamed-on-file",
        help="a feed trade with no symbol that still counts its cash beside the file's row naming it (shows only; --apply takes it back and rebuilds)",
    )
    unnamed.add_argument("--apply", action="store_true")
    day_order = commands.add_parser(
        "set-day-order",
        help="record the order a brokerage took one symbol's same-day trades in, from its lot details (lists; --order and --apply write)",
    )
    day_order.add_argument("--account", required=True, help="the account's last four")
    day_order.add_argument("--symbol", required=True)
    day_order.add_argument("--date", required=True, help="YYYY-MM-DD")
    day_order.add_argument("--side", default="BUY", choices=["BUY", "SELL"])
    order_or_clear = day_order.add_mutually_exclusive_group()
    order_or_clear.add_argument("--order", help="the listed numbers, first to last, such as 2,1")
    order_or_clear.add_argument("--clear", action="store_true", help="forget a by-hand order")
    day_order.add_argument("--apply", action="store_true")
    indices = commands.add_parser(
        "load-index-history", help="load or top up the market indices' daily bars"
    )
    indices.add_argument(
        "--symbol", action="append", help=f"one of {', '.join(INDICES)}; repeatable"
    )
    indices.add_argument(
        "--full", action="store_true", help="reload from each index's first day"
    )
    from_file = commands.add_parser(
        "load-index-file", help="load an index's daily bars from a downloaded file"
    )
    from_file.add_argument("--symbol", required=True)
    from_file.add_argument(
        "--file", required=True, help="CSV with Date, Open, High, Low, Close, Volume"
    )
    from_file.add_argument("--source", required=True, help="where the file came from")
    from_file.add_argument(
        "--replace", action="store_true", help="remove the index's stored days first"
    )
    rebuild = commands.add_parser(
        "rebuild-performance",
        help="rebuild every account's daily record now (or one, --account LAST4); safe to repeat",
    )
    rebuild.add_argument("--account", help="the account's last four")
    commands.add_parser(
        "sector-copy",
        help="copy market data's sector for each held symbol into the app now",
    )
    commands.add_parser(
        "md-index-membership",
        help="market data: fetch index holdings now and update membership",
    )
    commands.add_parser(
        "md-index-weights",
        help="market data: store the weights in the fund files already kept",
    )
    identifiers = commands.add_parser(
        "md-identifiers", help="market data: Webull ids, SEC companies, FIGIs now"
    )
    identifiers.add_argument(
        "--names-only",
        action="store_true",
        help="only Webull's instrument list (a few requests) and the names it gives",
    )
    classify = commands.add_parser(
        "md-classification", help="market data: sectors and industries now"
    )
    classify.add_argument(
        "--refresh", action="store_true", help="also refresh older Webull profiles"
    )
    manual = commands.add_parser(
        "md-set-sector", help="market data: set a sector or industry by hand"
    )
    manual.add_argument("--symbol", required=True)
    manual.add_argument(
        "--sector", help="IT, HC, FIN, CD, CS, COM, EN, IND, MAT, RE, UT"
    )
    manual.add_argument("--industry")
    commands.add_parser(
        "md-daily-closes", help="market data: capture the latest day's prices now"
    )
    commands.add_parser(
        "md-adjusted-history",
        help="market data: adjusted daily closes now (in full where none are on file)",
    )
    commands.add_parser(
        "md-macro-series",
        help="market data: macro series from FRED now (every revision the first time)",
    )
    commands.add_parser("md-shiller", help="market data: Shiller's S&P price, dividends, earnings and CAPE now")
    commands.add_parser(
        "md-fund-figures",
        help="market data: bond funds' yields and BlackRock's forecasts now, for the engine (by hand, before a run)",
    )
    backfill = commands.add_parser(
        "md-backfill",
        help="market data: funds' older adjusted closes from Yahoo, checked against Webull's "
        "(every tracked fund, or those named); run by hand, once",
    )
    backfill.add_argument("--symbol", action="append", help="one fund; repeat for more")
    backfill.add_argument(
        "--check-only", action="store_true", help="work out the checks again, fetching nothing"
    )
    levels_cmd = commands.add_parser(
        "md-index-levels", help="market data: index levels now (in full the first time)"
    )
    levels_cmd.add_argument(
        "--market", choices=["US", "IN"], help="one market's indices; both when left out"
    )
    commands.add_parser(
        "md-refresh-returns",
        help="market data: refresh the stored week and month return tables now",
    )
    fund = commands.add_parser(
        "md-track-fund",
        help="market data: track a fund, stop tracking one (--remove), or list them",
    )
    fund.add_argument("--symbol")
    fund.add_argument("--group", help="benchmark, sector, gold, … (any short word)")
    fund.add_argument("--remove", action="store_true")
    fund.add_argument(
        "--file",
        help="a list of 'SYMBOL group  # note' lines: checked with Webull; nothing changes without --apply",
    )
    fund.add_argument("--apply", action="store_true", help="with --file: track the ones Webull knows")
    rename = commands.add_parser(
        "add-ticker-change",
        help="a company now trades under a new ticker: read its earlier trades under it",
    )
    rename.add_argument("--from", dest="old", required=True)
    rename.add_argument("--to", dest="new", required=True)
    rename.add_argument("--date", required=True, help="the first day under the new ticker, YYYY-MM-DD")
    twins = commands.add_parser(
        "repair-feed-twins",
        help="a feed's purchase a custodian's file already counts: show them (--apply removes them and rebuilds)",
    )
    twins.add_argument("--apply", action="store_true")
    sweeps = commands.add_parser(
        "repair-bank-sweeps",
        help="sweeps a cash management account stored as money in or out: show them (--apply sets them aside and rebuilds)",
    )
    sweeps.add_argument("--apply", action="store_true")
    plans = commands.add_parser(
        "repair-plan-cash",
        help="cash a 401(k) or 529's recorded days hold that it never held: show them (--apply sets it to nothing and rebuilds)",
    )
    plans.add_argument("--apply", action="store_true")
    reread = commands.add_parser(
        "reread-plaid-history",
        help="an investment account's whole Plaid history read again by today's reader: show what changes (--apply stores it and rebuilds)",
    )
    reread.add_argument("--account", help="the account's last four; every linked investment account without it")
    reread.add_argument("--apply", action="store_true")
    named = commands.add_parser(
        "move-named-funds",
        help="holdings with no ticker are funds: show those outside Mutual funds (--apply moves them and rebuilds)",
    )
    named.add_argument("--apply", action="store_true")
    reread.add_argument(
        "--add-new", action="store_true",
        help="also add rows Plaid has that are not on file (check first that no custodian's file holds them)",
    )
    securities = commands.add_parser(
        "plaid-securities",
        help="read only: what Plaid calls each security a login holds, and whether the app reads it",
    )
    securities.add_argument("--client", help="one client's logins (name or id); every active login without it")
    dupes = commands.add_parser(
        "repair-duplicate-splits",
        help="a split recorded twice makes shares never held: show them (--apply removes the copies and rebuilds)",
    )
    dupes.add_argument("--apply", action="store_true")
    refresh = commands.add_parser(
        "plaid-refresh",
        help="the morning's Plaid refresh, now: every active login, or one client's",
    )
    refresh.add_argument("--client", help="the client's id or name; all clients when left out")
    raw_cmd = commands.add_parser(
        "plaid-raw",
        help="read only: Plaid's own answer for one login as JSON; with no --product, list the logins",
    )
    raw_cmd.add_argument("--login", help="a login's id, or part of its institution's name")
    raw_cmd.add_argument("--client", help="the client's id or name, when two clients have a login there")
    raw_cmd.add_argument("--product", help="accounts, holdings, investment_transactions, transactions or liabilities")
    raw_cmd.add_argument("--account", help="Plaid's id for one account, to see only that account")
    raw_cmd.add_argument("--days", type=int, default=30, help="window for investment_transactions (default 30)")
    raw_cmd.add_argument("--rows", type=int, default=100, help="newest rows kept of a long list (default 100)")
    compare_cmd = commands.add_parser(
        "compare-feeds",
        help="read only: do a new Plaid login's trades match what another login's feed of the same account stored",
    )
    compare_cmd.add_argument("--client", required=True, help="the client's id or name")
    compare_cmd.add_argument("--days", type=int, default=90, help="how far back to compare (default 90)")
    report = commands.add_parser(
        "import-vanguard-report",
        help="add the trades and cash rows in Vanguard's activity report that are not on file",
    )
    report.add_argument(
        "--account", required=True, help="brokerage account id, or its number's last digits"
    )
    report.add_argument("--file", required=True, help="the report, downloaded as Excel")
    report.add_argument("--from", dest="start", help="first trade date to read, YYYY-MM-DD")
    report.add_argument("--to", dest="end", help="last trade date to read, YYYY-MM-DD")
    report.add_argument("--apply", action="store_true", help="write; without it, only show")
    split = commands.add_parser(
        "split-into-strategies",
        help="sort accounts linked as one sleeve into Stocks, ETFs, Mutual funds, Options and Cash",
    )
    split.add_argument("--account", help="one brokerage account (id, or its number's last digits); all when left out")
    split.add_argument("--apply", action="store_true", help="write; without it, only show")
    args = parser.parse_args(argv)
    if args.command == "split-into-strategies":
        return split_into_strategies(args.account, args.apply)
    if args.command == "repair-feed-twins":
        return repair_feed_twins(args.apply)
    if args.command == "repair-bank-sweeps":
        return repair_bank_sweeps(args.apply)
    if args.command == "repair-plan-cash":
        return repair_plan_cash(args.apply)
    if args.command == "move-named-funds":
        return move_named_funds(args.apply)
    if args.command == "reread-plaid-history":
        return reread_plaid_history(args.account, args.apply, args.add_new)
    if args.command == "plaid-securities":
        return plaid_securities(args.client)
    if args.command == "repair-duplicate-splits":
        return repair_duplicate_splits(args.apply)
    if args.command == "add-ticker-change":
        return add_ticker_change(args.old, args.new, args.date)
    if args.command == "sector-copy":
        return sector_copy()
    if args.command == "rebuild-performance":
        return rebuild_performance(args.account)
    if args.command == "plaid-refresh":
        return plaid_refresh(args.client)
    if args.command == "plaid-raw":
        return plaid_raw(args.login, args.client, args.product, args.days, args.rows, args.account)
    if args.command == "compare-feeds":
        return compare_feeds(args.client, args.days)
    if args.command == "import-vanguard-report":
        return import_vanguard_report(
            args.account, args.file, args.start, args.end, args.apply
        )
    if args.command == "md-daily-closes":
        return md_daily_closes()
    if args.command == "md-adjusted-history":
        return md_adjusted_history()
    if args.command == "md-macro-series":
        return md_macro_series()
    if args.command == "md-shiller":
        return md_shiller()
    if args.command == "md-fund-figures":
        return md_fund_figures()
    if args.command == "md-backfill":
        return md_backfill(args.symbol, args.check_only)
    if args.command == "md-index-levels":
        return md_index_levels(args.market)
    if args.command == "md-refresh-returns":
        return md_refresh_returns()
    if args.command == "md-track-fund":
        if args.file:
            return md_track_fund_list(args.file, args.apply)
        return md_track_fund(args.symbol, args.group, args.remove)
    if args.command == "md-identifiers":
        return md_identifiers(names_only=args.names_only)
    if args.command == "md-classification":
        return md_classification(args.refresh)
    if args.command == "md-set-sector":
        return md_set_sector(args.symbol, args.sector, args.industry)
    if args.command == "md-index-weights":
        return md_index_weights()
    if args.command == "md-index-membership":
        return md_index_membership()
    if args.command == "create-admin":
        return create_admin(args.email, args.name)
    if args.command == "set-price":
        return set_price(args.symbol, args.date, args.close)
    if args.command == "set-lot-method":
        return set_lot_method(args.account, args.method, args.symbol, args.since, args.until, args.apply)
    if args.command == "repair-unnamed-on-file":
        return repair_unnamed_on_file(args.apply)
    if args.command == "set-day-order":
        return set_day_order(args.account, args.symbol, args.date, args.side, args.order, args.clear, args.apply)
    if args.command == "load-index-file":
        return load_index_file(args.symbol, args.file, args.source, args.replace)
    if args.command == "load-index-history":
        return load_index_history(args.symbol, args.full)
    return 2


if __name__ == "__main__":
    sys.exit(main())
