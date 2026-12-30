"""System status — one reading of whether everything is running as it should.

For the advisor's status page: the daily jobs, the brokerage accounts, how
fresh the data is, the last backup, and the latest warnings. ``attention``
lists, in plain words, whatever needs a person to look.
"""
import json
import shutil
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlalchemy import func, text
from sqlalchemy.orm import Session, aliased

from app.config import settings
from app.connectors.models import is_option_symbol
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageActivity, BrokerageConnection
from app.models.client import Client
from app.models.index_bar import IndexBar
from app.models.perf import DailyHolding, DailyPrice, DailyValuation
from app.models.trade import Trade
from app.services import alerts, engine_macro, job_history, run_log, scheduler
from app.services.auth_service import display_name
from app.services.invitation_service import InvitationService
from app.md import read as md_read
from app.md.schedule import MD_JOBS
from app.services.account_health import account_health
from app.services.performance_build_service import last_market_day
from app.utils.market_calendar import is_market_day
from app.services.vanguard_report import NEEDS_A_LOOK, NEEDS_A_LOOK_ON_FILE

# Each scheduled job: its id, its name, and when it runs in plain words (US
# Eastern). ``tests/test_status.py`` checks the ids against ``scheduler._schedule``,
# so a job added there cannot be left off this page or go without its times.
JOBS = (
    (
        "plaid_refresh",
        "Plaid refresh",
        "Tuesday to Saturday, 6:30 AM (records the day before)",
    ),
    (
        "plaid_refresh_evening",
        "Plaid evening refresh",
        "Monday to Saturday, 7:30 PM (brings the day in, records nothing)",
    ),
    ("ticker_changes", "Ticker changes", "Every day, 6:15 AM"),
    ("sector_copy", "Sector copy", "Every day, 6:20 AM"),
    ("market_pattern_copy", "Market pattern copy", "Every day, 6:25 AM"),
    ("price_history", "Price history", "Monday to Friday, 6:30 PM (7:30 PM in summer)"),
    (
        "index_history",
        "Index history",
        "Monday to Friday, 10:00 PM; Tuesday to Saturday, 6:00 AM",
    ),
)
# A backup older than this, or transactions further behind than this, is pointed out.
BACKUP_MAX_AGE = timedelta(hours=36)
TRANSACTIONS_MAX_LAG = timedelta(days=5)
# The engine publishes its macro scores each weekday evening; past this many market days
# without a new day, the Macro view is showing old figures.
ENGINE_STALE_AFTER_MARKET_DAYS = 4
DISK_MIN_FREE_SHARE = 0.15


class _Notes(list):
    """The "needs a look" lines, each with the wording an alert may carry.

    An alert leaves the app for a messaging service, so it must not name a
    client or an account. A line that does is given a plainer twin here.
    """

    def __init__(self):
        super().__init__()
        self.for_alerts: List[str] = []

    def append(self, message: str, alert: Optional[str] = None) -> None:
        super().append(message)
        line = alert or message
        if line not in self.for_alerts:
            self.for_alerts.append(line)


def _aware(moment: Optional[datetime]) -> Optional[datetime]:
    """SQLite hands timestamps back without a zone; they were stored in UTC."""
    if moment is not None and moment.tzinfo is None:
        return moment.replace(tzinfo=timezone.utc)
    return moment


def _eastern_date(moment: datetime) -> date:
    """The day in New York, where the record's market days are counted."""
    return _aware(moment).astimezone(ZoneInfo("America/New_York")).date()


class StatusService:
    def __init__(self, db: Session):
        self.db = db

    def status(self, now: Optional[datetime] = None) -> Dict:
        now = now or datetime.now(timezone.utc)
        attention = _Notes()
        database = self._database(attention)
        jobs = self._jobs(attention)
        links = self._brokerage_links(attention)
        accounts = self._brokerage_accounts(now, attention)
        capture = self._capture(now.date(), accounts, attention)
        backup = self._backup(now, attention)
        disk = self._disk(attention)
        self._held_without_sector(attention)
        self._engine_macro(now, attention)
        waiting = InvitationService(self.db).waiting()
        if waiting:
            attention.append(
                f"{waiting} invitation request{'' if waiting == 1 else 's'} "
                "waiting for a reply."
            )
        if settings.python_env == "production" and not settings.scheduler_enabled:
            attention.append("The daily jobs are switched off on this server.")
        from app.services.ticker_changes import proposals

        likely = proposals(self.db)
        if likely:
            named = ", ".join(f"{p['old']} to {p['new']}" for p in likely)
            attention.append(
                f"{len(likely)} likely ticker change{'' if len(likely) == 1 else 's'} to confirm ({named}): "
                "until then the accounts holding them cannot be worked back.",
                alert="A likely ticker change is waiting to be confirmed on System status.",
            )
        from app.connectors.plaid_connector import configured as plaid_configured

        if settings.python_env == "production" and not plaid_configured():
            attention.append(
                "Linking with Plaid is not set up on this server: nobody can add an account."
            )
        return {
            "generated_at": now,
            "attention": list(attention),
            # Not part of the response: what an alert may say (see _Notes).
            "alert_lines": attention.for_alerts,
            "alerts": {"telegram": alerts.configured()},
            "app": {
                "environment": settings.python_env,
                "started_at": run_log.started_at(),
                "scheduler_enabled": settings.scheduler_enabled,
            },
            "database": database,
            "disk": disk,
            "jobs": jobs,
            "brokerage_links": links,
            "brokerage_accounts": accounts,
            "capture": capture,
            "data": self._data(),
            "backup": backup,
            "webhooks": run_log.webhooks(),
            "recent_log": run_log.recent(),
        }

    def _engine_macro(self, now: datetime, attention: List[str]) -> None:
        """The engine's published macro scores, when it is set up: a line once the latest day is
        more than ENGINE_STALE_AFTER_MARKET_DAYS market days old. Nothing when it is not set up."""
        day = engine_macro.latest_day()
        if day is None:
            return
        today = _eastern_date(now)
        behind = sum(
            1 for k in range(1, (today - day).days + 1) if is_market_day(day + timedelta(days=k))
        )
        if behind > ENGINE_STALE_AFTER_MARKET_DAYS:
            attention.append(
                # No day count: the line, and so the alert, stays the same while it lasts.
                f"The portfolio engine last published its macro scores for {day.isoformat()}, "
                f"more than {ENGINE_STALE_AFTER_MARKET_DAYS} market days ago: the Macro view is "
                "showing old figures. See the engine's log, then run publish-macro."
            )

    def _database(self, attention: List[str]) -> Dict:
        reading = {"ok": True, "size_bytes": None, "migration": None}
        try:
            self.db.execute(text("select 1"))
            if self.db.get_bind().dialect.name == "postgresql":
                reading["size_bytes"] = self.db.execute(
                    text("select pg_database_size(current_database())")
                ).scalar()
                reading["migration"] = self.db.execute(
                    text("select version_num from alembic_version")
                ).scalar()
        except Exception:
            self.db.rollback()
            reading["ok"] = False
            attention.append("The database did not answer.")
        return reading

    def _jobs(self, attention: List[str]) -> List[Dict]:
        times = scheduler.job_times()
        jobs = []
        for job_id, label, schedule in JOBS:
            # Since this start, else the last run on file from before it.
            run = (
                run_log.last_run(job_id) or job_history.last_run(self.db, job_id) or {}
            )
            if run and not run["ok"]:
                attention.append(f"{label} failed on its last run.")
            jobs.append(
                {
                    "id": job_id,
                    "label": label,
                    "schedule": schedule,
                    "next_run_at": times.get(job_id),
                    "last_started_at": run.get("started_at"),
                    "last_finished_at": run.get("finished_at"),
                    "last_ok": run.get("ok"),
                    "last_error": run.get("error"),
                }
            )
        return jobs + self._md_jobs(attention)

    def _held_without_sector(self, attention: List[str]) -> None:
        """Held stocks the market-data jobs could not give a sector (names stay off alerts)."""
        held = {
            symbol
            for (symbol,) in self.db.query(DailyHolding.symbol).distinct()
            # A contract is classified through what it is on, never by itself.
            if symbol and not is_option_symbol(symbol)
        }
        try:
            if not md_read.has_run(self.db, "md_classification"):
                return  # classification has not run yet
            missing = md_read.stocks_without_sector(self.db, held)
        except md_read.MdUnavailable:
            return  # _md_jobs says so
        if missing:
            attention.append(
                f"{missing} held stock{'' if missing == 1 else 's'} without a sector."
            )

    def _md_jobs(self, attention: List[str]) -> List[Dict]:
        """Market-data jobs run in their own worker; their record is ``md.job_run``."""
        now = datetime.now(timezone.utc)
        rows = []
        try:
            runs = {job.id: md_read.last_run(self.db, job.id) for job in MD_JOBS}
        except md_read.MdUnavailable:
            attention.append("Market data's database could not be read.")
            runs = {}
        for job in MD_JOBS:
            last = runs.get(job.id)
            if last is not None and last.outcome == "failed":
                attention.append(f"{job.label} failed on its last run.")
            if job.id == "md_index_levels" and last is not None:
                try:
                    stale = md_read.stale_index_levels(self.db)
                except md_read.MdUnavailable:
                    stale = None
                if stale:
                    attention.append(stale)
            if job.id == "md_macro_series":
                # Read from each series' own last read, never the run: a run is recorded
                # even when every series in it failed.
                try:
                    old_series = md_read.stale_macro_series(self.db)
                except md_read.MdUnavailable:
                    old_series = None
                if old_series:
                    attention.append(old_series)
            next_run = job.trigger().get_next_fire_time(None, now)
            rows.append(
                {
                    "id": job.id,
                    "label": job.label,
                    "next_run_at": next_run,
                    "last_started_at": _aware(last.started_at) if last else None,
                    "last_finished_at": _aware(last.finished_at) if last else None,
                    # Skipped is not failed: the job ran and had nothing to do.
                    "last_ok": (last.outcome in ("ok", "skipped")) if last else None,
                    "last_error": last.note
                    if last is not None and last.outcome == "failed"
                    else None,
                    "last_skipped": last.note
                    if last is not None and last.outcome == "skipped"
                    else None,
                }
            )
        return rows

    def _brokerage_links(self, attention: List[str]) -> List[Dict]:
        """Each brokerage login on file, and whether the source still shares it."""
        counts = dict(
            self.db.query(
                BrokerageAccount.connection_id, func.count(BrokerageAccount.id)
            )
            .filter(BrokerageAccount.status != "ignored")
            .group_by(BrokerageAccount.connection_id)
        )
        rows = (
            self.db.query(BrokerageConnection, Client)
            .outerjoin(Client, BrokerageConnection.client_id == Client.id)
            .filter(BrokerageConnection.status != "deleted")
            .order_by(BrokerageConnection.institution)
        )
        links = []
        for connection, client in rows:
            name = connection.institution or "Brokerage"
            disabled_at = _aware(connection.disabled_at)
            if connection.status != "active":
                since = f" on {disabled_at.date().isoformat()}" if disabled_at else ""
                attention.append(
                    f"The {name} link stopped sharing data{since}. "
                    "Its owner needs to sign in to it again."
                )
            links.append(
                {
                    "id": connection.id,
                    "institution": name,
                    "source": connection.source,
                    "status": connection.status,
                    "checked_at": _aware(connection.status_checked_at),
                    "disabled_at": disabled_at,
                    "client_id": connection.client_id,
                    "client": client.name if client else None,
                    "accounts": counts.get(connection.id, 0),
                }
            )
        return links

    def _brokerage_accounts(self, now: datetime, attention: List[str]) -> List[Dict]:
        captured = dict(
            self.db.query(
                DailyValuation.account_id, func.max(DailyValuation.as_of_date)
            )
            .filter(
                DailyValuation.account_id.isnot(None),
                DailyValuation.basis == "observed",
            )
            .group_by(DailyValuation.account_id)
        )
        login_owner = aliased(Client)
        rows = (
            self.db.query(BrokerageAccount, BrokerageConnection, Account, Client, login_owner)
            .join(
                BrokerageConnection,
                BrokerageAccount.connection_id == BrokerageConnection.id,
            )
            .outerjoin(Account, BrokerageAccount.account_id == Account.id)
            .outerjoin(Client, Account.client_id == Client.id)
            .outerjoin(login_owner, login_owner.id == BrokerageConnection.client_id)
            .filter(BrokerageAccount.status != "ignored")
            .order_by(Client.name, BrokerageAccount.name)
            .all()
        )

        def first(person) -> str:
            return (person.name if person else "someone").split()[0]

        def login_of(connection, person) -> str:
            return f"{first(person)}’s {connection.institution or 'Plaid'} login"

        # The accounts a login already updates, to say when another login's entry is the same one.
        updated = {
            ((c.institution or "").strip().lower(), ba.mask): lo
            for ba, c, _account, _owner, lo in rows
            if ba.status == "mapped" and ba.mask
        }
        # Rows of a custodian's file the reader could not read, kept with their cash.
        not_read = dict(
            self.db.query(BrokerageActivity.brokerage_account_id, func.count(BrokerageActivity.id))
            .filter(BrokerageActivity.outcome.in_((NEEDS_A_LOOK, NEEDS_A_LOOK_ON_FILE)))
            .group_by(BrokerageActivity.brokerage_account_id)
        )
        accounts = []
        for ba, connection, account, owner, owner_of_login in rows:
            # Never the full account number, which the brokerage puts in the name.
            name = display_name(account or ba)
            if not_read.get(ba.id):
                count = not_read[ba.id]
                attention.append(
                    f"{name}: {count} row{'s' if count != 1 else ''} of a custodian's file could not "
                    f"be read. {'Their' if count != 1 else 'Its'} cash is kept as money in or out "
                    "until the reader knows the row's type.",
                    alert="Rows of a custodian's file could not be read and need a look.",
                )
            last = _aware(ba.last_synced_at)
            reconciliation = ba.reconciliation or {}
            through = ba.transactions_synced_through
            if (
                ba.status == "mapped"
                and through is not None
                and now.date() - through > TRANSACTIONS_MAX_LAG
            ):
                attention.append(
                    f"Transactions for {name} stop at {through.isoformat()}.",
                    alert="Transactions are more than a few days behind for an account.",
                )
            if ba.status == "mapped" and account is not None:
                health = account_health(self.db, account, now.date())
                if health["state"] == "incomplete":
                    start = health["download_from"]
                    attention.append(
                        f"The record of {name} is incomplete: {' '.join(health['reasons'])}"
                        + (
                            f" Download its activity from {start.isoformat()}."
                            if start
                            else ""
                        ),
                        alert="An account's record is incomplete: a transaction is missing.",
                    )
            note = None
            if ba.status != "mapped":
                twin = updated.get(((connection.institution or "").strip().lower(), ba.mask))
                note = (
                    f"Same account as one {first(twin)}’s login updates. Nothing to add."
                    if twin is not None
                    else f"New: waiting for {first(owner_of_login)} to add it."
                )
            accounts.append(
                {
                    "id": ba.id,
                    "name": name,
                    "number_last4": ba.number_last4,
                    "owner": owner.name if owner else None,
                    # Whose login brought it in, and for an entry not added yet, why it waits.
                    "login": login_of(connection, owner_of_login),
                    "note": note,
                    "status": ba.status,
                    "connection_status": connection.status,
                    "last_synced_at": last,
                    "next_sync_allowed_at": None,
                    "transactions_synced_through": through,
                    "captured_through": captured.get(ba.account_id),
                    **self._holdings(
                        account, reconciliation if ba.reconciliation else None
                    ),
                    "skipped_rows": sum(
                        (reconciliation.get("skipped_rows") or {}).values()
                    ),
                }
            )
        return accounts

    def _holdings(self, account, reconciliation) -> Dict:
        """How many holdings differ from the custodian's record, since when, and
        from which date a report should be downloaded to cover it: the same check
        an upload makes (``AccountImportService.holdings_check``). Before any
        record, the count from the last reconciliation with the feed."""
        from app.services.account_import_service import AccountImportService

        check = (
            AccountImportService(self.db).holdings_check(account) if account else None
        )
        if check is None:
            return {
                "holdings_differ": len(reconciliation.get("drifted") or [])
                if reconciliation is not None
                else None,
                "holdings_differ_since": None,
                "download_from": None,
            }
        return {
            "holdings_differ": len(check["differences"]),
            "holdings_differ_since": check["first_differed"],
            "download_from": check["download_from"],
        }

    def _capture(self, today: date, accounts: List[Dict], attention: List[str]) -> Dict:
        """Whether every mapped account has the last finished market day on record."""
        day = last_market_day(today - timedelta(days=1))
        mapped = [
            a
            for a in accounts
            if a["status"] == "mapped" and a["connection_status"] == "active"
        ]
        # A bank, card or loan linked after that day has no record of it to
        # give: a balance read on a weekend is not recorded under the Friday
        # (``plaid_link_service.balance_day``), and the next weekday morning's
        # refresh records its first day.
        linked_since = {
            ba.id
            for ba in self.db.query(BrokerageAccount).filter(
                BrokerageAccount.id.in_([a["id"] for a in mapped] or [""]),
                BrokerageAccount.plaid_type.isnot(None),
                BrokerageAccount.plaid_type != "investment",
            )
            if ba.created_at is not None
            and _eastern_date(ba.created_at) > day
        }
        missing = [
            a["name"]
            for a in mapped
            if (a["captured_through"] is None or a["captured_through"] < day)
            and not (a["captured_through"] is None and a["id"] in linked_since)
        ]
        if missing:
            attention.append(
                f"{len(missing)} of {len(mapped)} accounts have no record for {day.isoformat()}."
            )
        return {"market_day": day, "accounts": len(mapped), "missing": missing}

    def _data(self) -> Dict:
        prices = self.db.query(
            func.count(func.distinct(DailyPrice.symbol)),
            func.max(DailyPrice.price_date),
        ).one()
        indices = (
            self.db.query(
                IndexBar.symbol, func.max(IndexBar.bar_date), func.count(IndexBar.id)
            )
            .group_by(IndexBar.symbol)
            .order_by(IndexBar.symbol)
        )
        return {
            "clients": self.db.query(func.count(Client.id)).scalar(),
            "accounts": self.db.query(func.count(Account.id)).scalar(),
            "trades": self.db.query(func.count(Trade.id)).scalar(),
            "latest_trade_date": self.db.query(func.max(Trade.trade_date)).scalar(),
            "priced_symbols": prices[0],
            "latest_price_date": prices[1],
            "indices": [
                {"symbol": symbol, "latest_date": latest, "days": days}
                for symbol, latest, days in indices
            ],
        }

    def _backup(self, now: datetime, attention: List[str]) -> Dict:
        """The nightly backup's last result, as the server's script reported it."""
        unknown = {"known": False, "at": None, "file": None, "size_bytes": None}
        if not settings.status_dir:
            return unknown
        try:
            report = json.loads((Path(settings.status_dir) / "backup.json").read_text())
            at = datetime.fromisoformat(report["at"].replace("Z", "+00:00"))
        except (OSError, ValueError, KeyError):
            attention.append("No database backup has been reported yet.")
            return unknown
        if now - at > BACKUP_MAX_AGE:
            attention.append(
                f"The last database backup was on {at.date().isoformat()}."
            )
        return {
            "known": True,
            "at": at,
            "file": report.get("file"),
            "size_bytes": report.get("size_bytes"),
        }

    def _disk(self, attention: List[str]) -> Dict:
        usage = shutil.disk_usage("/")
        if usage.free / usage.total < DISK_MIN_FREE_SHARE:
            attention.append("The server's disk is nearly full.")
        return {"total_bytes": usage.total, "free_bytes": usage.free}
