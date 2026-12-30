"""The advisor's system status: what it reports and what it points out."""
import json
import logging
from datetime import date, datetime, timezone

import pytest

from app.config import settings
from app.models.account import Account
from app.models.brokerage_connection import BrokerageAccount, BrokerageConnection
from app.models.client import Client
from app.models.perf import DailyValuation
from app.services import alerts, run_log
from app.services.status_service import StatusService

# A Wednesday; the last finished market day before it is Tuesday the 6th.
NOW = datetime(2026, 10, 7, 15, 0, tzinfo=timezone.utc)


def _linked_account(db, synced_through=date(2026, 10, 5), connection_status="active"):
    client = Client(name="Maya Rao", email="maya-status@example.com")
    db.add(client)
    db.flush()
    account = Account(
        client_id=client.id, name="Brokerage — 12345678", account_number="12345678"
    )
    connection = BrokerageConnection(
        client_id=client.id,
        source="snaptrade",
        external_user_id="user",
        external_connection_id="conn-status",
        institution="A Brokerage",
        status=connection_status,
    )
    db.add_all([account, connection])
    db.flush()
    linked = BrokerageAccount(
        connection_id=connection.id,
        external_account_ref="ref-status",
        name="Brokerage",
        number_last4="5678",
        account_id=account.id,
        status="mapped",
        transactions_synced_through=synced_through,
        last_synced_at=datetime(2026, 10, 6, 16, 30, tzinfo=timezone.utc),
        reconciliation={"drifted": [], "skipped_rows": {"unsupported": 2}},
    )
    db.add(linked)
    db.commit()
    return account


def _observed(db, account, day):
    db.add(
        DailyValuation(
            account_id=account.id,
            as_of_date=day,
            securities_value=1000,
            total_value=1000,
            basis="observed",
        )
    )
    db.commit()


def test_status_reports_accounts_capture_and_data(db, client):
    account = _linked_account(db)
    _observed(db, account, date(2026, 10, 6))

    body = client.get("/api/v1/admin/status").json()

    assert body["database"]["ok"] is True
    job_ids = [j["id"] for j in body["jobs"]]
    assert job_ids[:7] == [
        "plaid_refresh",
        "plaid_refresh_evening",
        "ticker_changes",
        "sector_copy",
        "market_pattern_copy",
        "price_history",
        "index_history",
    ]
    # The sheet sync is retired: no job and no line for it.
    assert "daily_sheets_sync" not in job_ids
    (linked,) = body["brokerage_accounts"]
    # The full account number never appears, only its last four.
    assert (linked["name"], linked["number_last4"]) == ("Brokerage", "5678")
    assert linked["owner"] == "Maya Rao"
    assert linked["transactions_synced_through"] == "2026-10-05"
    assert linked["next_sync_allowed_at"] is None  # no pull limit since SnapTrade left
    assert (linked["holdings_differ"], linked["skipped_rows"]) == (0, 2)
    assert body["data"]["clients"] == 1 and body["data"]["accounts"] == 1
    assert body["backup"]["known"] is False


def test_status_points_out_what_needs_a_look(db):
    account = _linked_account(
        db, synced_through=date(2026, 9, 25), connection_status="broken"
    )
    _observed(db, account, date(2026, 10, 2))  # nothing for the 6th

    status = StatusService(db).status(now=NOW)

    assert status["capture"]["market_day"] == date(2026, 10, 6)
    assert (
        status["capture"]["missing"] == []
    )  # a broken link is not expected to capture
    # Said once for the link, not once for each account under it.
    assert (
        "The A Brokerage link stopped sharing data. "
        "Its owner needs to sign in to it again."
    ) in status["attention"]
    (link,) = status["brokerage_links"]
    assert (link["institution"], link["status"], link["accounts"]) == (
        "A Brokerage",
        "broken",
        1,
    )
    assert link["client"] == "Maya Rao"
    assert "Transactions for Brokerage stop at 2026-09-25." in status["attention"]


def test_a_day_not_captured_is_pointed_out(db):
    account = _linked_account(db)
    _observed(db, account, date(2026, 10, 5))

    status = StatusService(db).status(now=NOW)

    assert status["capture"]["missing"] == ["Brokerage"]
    assert "1 of 1 accounts have no record for 2026-10-06." in status["attention"]


def test_a_job_that_logs_an_error_is_marked_failed(db):
    run_log.install()

    @run_log.tracked("price_history")
    def failing_job():
        logging.getLogger("app.test").error("the source did not answer")

    failing_job()
    status = StatusService(db).status(now=NOW)

    capture = next(j for j in status["jobs"] if j["id"] == "price_history")
    assert capture["last_ok"] is False
    assert capture["last_error"] == "the source did not answer"
    assert "Price history failed on its last run." in status["attention"]
    assert status["recent_log"][0]["message"] == "the source did not answer"

    @run_log.tracked("price_history")
    def working_job():
        return None

    working_job()
    assert "Price history failed on its last run." not in (
        StatusService(db).status(now=NOW)["attention"]
    )


def test_the_backup_result_is_read_from_the_servers_status_folder(
    db, tmp_path, monkeypatch
):
    monkeypatch.setattr(settings, "status_dir", str(tmp_path))
    service = StatusService(db)
    assert (
        "No database backup has been reported yet."
        in service.status(now=NOW)["attention"]
    )

    report = {"at": "2026-10-07T07:15:04Z", "file": "a.dump", "size_bytes": 2048}
    (tmp_path / "backup.json").write_text(json.dumps(report))
    fresh = service.status(now=NOW)
    assert fresh["backup"]["known"] and fresh["backup"]["size_bytes"] == 2048
    assert not [line for line in fresh["attention"] if "backup" in line]

    report["at"] = "2026-10-04T07:15:04Z"
    (tmp_path / "backup.json").write_text(json.dumps(report))
    assert (
        "The last database backup was on 2026-10-04."
        in service.status(now=NOW)["attention"]
    )


def test_an_account_not_yet_added_shows_no_full_number(db):
    account = _linked_account(db, connection_status="broken")
    linked = db.query(BrokerageAccount).one()
    linked.account_id, linked.status = None, "unmapped"
    linked.name = "Brokerage Account — 12345678"
    db.delete(account)
    db.commit()

    status = StatusService(db).status(now=NOW)

    assert status["brokerage_accounts"][0]["name"] == "Brokerage Account"
    assert not [line for line in status["attention"] if "12345678" in line]


def test_a_client_user_cannot_read_the_status(anon_client):
    assert anon_client.get("/api/v1/admin/status").status_code == 401


# -- alerts ------------------------------------------------------------------


@pytest.fixture
def telegram(monkeypatch):
    """A configured bot whose messages are collected here, never sent."""
    sent = []
    monkeypatch.setattr(settings, "telegram_bot_token", "test-token")
    monkeypatch.setattr(settings, "telegram_chat_id", "12345")
    monkeypatch.setattr(alerts, "_post", lambda token, chat, text: sent.append(text))
    return sent


def test_an_alert_says_what_appeared_and_later_what_cleared(db, telegram):
    watch = alerts.StatusWatch()
    account = _linked_account(db, connection_status="broken")

    first = watch.evaluate(db)

    assert len(first) == 1 and first[0].startswith("Achalara: needs a look")
    assert "The A Brokerage link stopped sharing data." in first[0]
    # Nothing has changed, so nothing more is said.
    assert watch.evaluate(db) == []

    connection = db.query(BrokerageConnection).one()
    connection.status = "active"
    _observed(db, account, date.today())
    db.commit()
    cleared = watch.evaluate(db)
    assert any(text.startswith("Achalara: resolved") for text in cleared)
    assert len(telegram) == len(first) + len(cleared)


def test_an_alert_never_names_a_client_or_an_account(db, telegram):
    _linked_account(db, synced_through=date(2020, 1, 2))

    (message,) = alerts.StatusWatch().evaluate(db)[:1]

    assert "Transactions are more than a few days behind for an account." in message
    assert "Brokerage" not in message and "Maya" not in message
    # The page itself, for the signed-in advisor, still names the account.
    assert any(
        line.startswith("Transactions for Brokerage stop at")
        for line in StatusService(db).status()["attention"]
    )


def test_without_a_bot_nothing_is_sent_and_nothing_fails(db, client, monkeypatch):
    monkeypatch.setattr(settings, "telegram_bot_token", "")
    assert alerts.send("anything") is False
    alerts.run_status_watch(db)
    assert client.get("/api/v1/admin/status").json()["alerts"] == {"telegram": False}
    assert client.post("/api/v1/admin/status/test-alert").status_code == 503


def test_a_test_alert_goes_through_the_bot(client, telegram):
    assert client.post("/api/v1/admin/status/test-alert").json() == {"sent": True}
    assert telegram == ["Achalara: this is a test alert. Alerts are working."]


def test_a_failed_delivery_is_not_an_error_and_keeps_the_token_out_of_the_log(
    monkeypatch, telegram, caplog
):
    def refuse(token, chat, text):
        raise OSError(f"could not reach https://example.invalid/bot{token}/send")

    monkeypatch.setattr(alerts, "_post", refuse)
    with caplog.at_level("WARNING"):
        assert alerts.send("anything") is False
    assert "test-token" not in caplog.text


def test_a_market_data_job_with_nothing_to_do_is_skipped_not_failed(db):
    from app.md.models import JobRun

    db.add(JobRun(job="md_prune_prices", started_at=datetime(2026, 11, 13, 2, 45, tzinfo=timezone.utc),
                  finished_at=datetime(2026, 11, 13, 2, 45, tzinfo=timezone.utc),
                  outcome="skipped", note="No limit set; nothing removed"))
    db.commit()
    status = StatusService(db).status()
    (job,) = [j for j in status["jobs"] if j["id"] == "md_prune_prices"]
    assert (job["last_ok"], job["last_error"], job["last_skipped"]) == (
        True, None, "No limit set; nothing removed"
    )
    assert not any("history limit" in line for line in status["attention"])


def test_a_server_without_plaid_says_so(db, monkeypatch):
    monkeypatch.setattr(settings, "python_env", "production")
    monkeypatch.setattr(settings, "scheduler_enabled", True)
    monkeypatch.setattr(settings, "plaid_client_id", "")
    assert any("Plaid is not set up" in line for line in StatusService(db).status()["attention"])


def test_every_scheduled_job_is_listed_with_its_times():
    """A job added to the scheduler must appear on System status, with its
    times in words."""
    from app.services import scheduler, status_service

    scheduled = {job_id for job_id, *_ in scheduler._schedule()}
    assert {job_id for job_id, _, _ in status_service.JOBS} == scheduled
    assert all(schedule.strip() for _, _, schedule in status_service.JOBS)


def test_a_bank_linked_after_the_day_is_not_said_to_miss_it(db):
    """A checking account linked on Sunday has no record of Friday to give: its
    balance is not filed under Friday, and Tuesday morning records Monday."""
    account = _linked_account(db)
    link = db.query(BrokerageAccount).filter(BrokerageAccount.account_id == account.id).one()
    link.plaid_type = "depository"
    link.created_at = datetime(2026, 10, 11, 15, 0, tzinfo=timezone.utc)  # Sunday
    db.commit()
    monday = datetime(2026, 10, 12, 15, 0, tzinfo=timezone.utc)

    assert StatusService(db).status(now=monday)["capture"]["missing"] == []

    # Linked before the day, it is still pointed out.
    link.created_at = datetime(2026, 10, 1, 15, 0, tzinfo=timezone.utc)
    db.commit()
    assert StatusService(db).status(now=monday)["capture"]["missing"] == ["Brokerage"]


ENGINE_LINE = "The portfolio engine last published its macro scores"


def _engine_published(monkeypatch, day):
    from types import SimpleNamespace

    from app.services import engine_macro

    rows = [] if day is None else [SimpleNamespace(day=day, scores="{}", published_at=None)]
    monkeypatch.setattr(engine_macro, "_rows", lambda: rows)


@pytest.mark.parametrize("latest, now, said", [
    (date(2026, 10, 1), NOW, False),  # Thursday: four market days before Wednesday
    (date(2026, 9, 30), NOW, True),  # five
    # Thanksgiving is not a market day: Friday the 20th to Friday the 27th is four.
    (date(2026, 11, 20), datetime(2026, 11, 27, 15, 0, tzinfo=timezone.utc), False),
    (None, NOW, False),  # nothing published
], ids=["four days", "five days", "a holiday between", "nothing published"])
def test_the_engines_macro_scores_need_a_look_once_four_market_days_old(db, monkeypatch, latest, now, said):
    _engine_published(monkeypatch, latest)
    status = StatusService(db).status(now=now)
    lines = [line for line in status["attention"] if line.startswith(ENGINE_LINE)]
    assert bool(lines) is said
    if said:
        assert lines[0] == (
            f"{ENGINE_LINE} for 2026-09-30, more than 4 market days ago: the Macro view is showing "
            "old figures. See the engine's log, then run publish-macro."
        )
        assert lines[0] in status["alert_lines"]  # names no client or account


def test_an_engine_that_is_not_set_up_is_not_a_line(db, monkeypatch):
    from app.services import engine_macro

    def missing():
        raise RuntimeError("relation saa.macro_page does not exist")

    monkeypatch.setattr(engine_macro, "_rows", missing)
    status = StatusService(db).status(now=NOW)
    assert not any(line.startswith(ENGINE_LINE) for line in status["attention"])


def test_the_engines_line_sends_no_new_alert_on_a_second_day(db, monkeypatch, telegram):
    _engine_published(monkeypatch, date(2026, 9, 30))
    clock = [NOW]
    original = StatusService.status
    monkeypatch.setattr(StatusService, "status", lambda self, now=None: original(self, now=clock[0]))
    watch = alerts.StatusWatch()
    first = watch.evaluate(db)
    assert any(ENGINE_LINE in text for text in first)
    clock[0] = datetime(2026, 10, 8, 15, 0, tzinfo=timezone.utc)  # Thursday: six market days
    assert watch.evaluate(db) == []  # neither a new alert nor a false "resolved"


def test_old_fred_series_are_a_line_on_system_status(db, monkeypatch):
    from app.md import macro
    from app.md.models import MacroSeries

    monkeypatch.setattr(macro, "SERIES", [macro.Series("ZZRATE", "policy")])
    db.add(MacroSeries(code="ZZRATE", source="fred", area="policy", name="Invented",
                       fetched_at=datetime(2020, 1, 2, tzinfo=timezone.utc)))
    db.flush()
    attention = StatusService(db).status(now=NOW)["attention"]
    assert ("Macro series from FRED not read for more than 4 market days: ZZRATE (last read 2020-01-01). "
            "Check FRED_API_KEY and the market-data worker's log.") in attention
