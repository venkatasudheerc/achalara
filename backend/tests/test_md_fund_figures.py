"""Fund companies' figures and BlackRock's forecasts: read from invented files."""
from datetime import date, datetime, timezone
from decimal import Decimal
from io import BytesIO

from openpyxl import Workbook

from app.md import fund_figures
from app.md.fund_figures import FundFigures, blackrock_returns, ishares_yield, ssga_yields
from app.md.models import MacroSeries, MacroValueHist, SourceFile

NOW = datetime(2026, 12, 28, 23, 0, tzinfo=timezone.utc)


def _row(*cells):
    return "<ss:Row>" + "".join(f'<ss:Cell><ss:Data ss:Type="String">{c}</ss:Data></ss:Cell>' for c in cells) + "</ss:Row>"


def _ishares(bonds):
    head = ["Name", "Asset Class", "Weight (%)", "YTM (%)"]
    rows = [_row("Fund Holdings as of", "Dec 24, 2026"), _row(*head)]
    rows += [_row(n, c, w, y) for n, c, w, y in bonds]
    return (
        '<?xml version="1.0"?><ss:Workbook><ss:Worksheet ss:Name="Holdings"><ss:Table>'
        + "".join(rows)
        + '</ss:Table></ss:Worksheet><ss:Worksheet ss:Name="Historical"></ss:Worksheet></ss:Workbook>'
    ).encode()


def _xlsx(rows):
    book = Workbook()
    for row in rows:
        book.active.append(row)
    out = BytesIO()
    book.save(out)
    return out.getvalue()


SSGA = _xlsx(
    [
        ("Invented product data",),
        ("As of** ", "Ticker", "Name", "Yield to Maturity"),
        ("Dec 23 2026", "ZZBW", "Invented bond fund", "3.66%"),
        ("Dec 23 2026", "ZZEQ", "Invented equity fund", "-"),
    ]
)
BLACKROCK = _xlsx(
    [
        ("Invented assumptions",),
        ("November 2026, data as of 30 September 2026", "Invented", "Expected returns"),
        ("Currency", "Asset class", "Asset", "Index", "5 year", "7 year", "10 year"),
        ("USD", "Equities", "US large cap equities", "Invented index", 0.10, 0.099, 0.0977),
        ("EUR", "Equities", "US large cap equities", "Invented index", 0.09, 0.09, 0.09),
        ("USD", "Fixed income", "US cash", "Invented bills", 0.04, 0.043, 0.0434),
    ]
)


def test_an_ishares_funds_yield_is_its_bonds_weighted_and_cash_left_out():
    content = _ishares([("A", "Fixed Income", "60", "5.0"), ("B", "Fixed Income", "39", "6.0"), ("Cash", "Cash", "1", "0")])
    as_of, value = ishares_yield(content)
    assert as_of == date(2026, 12, 24)
    assert value == Decimal(f"{(60 * 5 + 39 * 6) / 99:.6f}")


def test_state_streets_and_blackrocks_files_are_read():
    assert ssga_yields(SSGA, ("ZZBW", "ZZEQ")) == {"ZZBW": (date(2026, 12, 23), Decimal("3.66"))}
    as_of, assets = blackrock_returns(BLACKROCK)
    assert as_of == date(2026, 9, 30)
    assert assets == {
        "SURVEY_BLK_US_LARGE_CAP_EQUITIES": ("US large cap equities", Decimal("9.770000")),
        "SURVEY_BLK_US_CASH": ("US cash", Decimal("4.340000")),
    }


def test_a_run_keeps_every_file_and_stores_each_figure_once(db, monkeypatch):
    monkeypatch.setattr(fund_figures, "ISHARES_BOND_FUNDS", ("HYG",))
    monkeypatch.setattr(fund_figures, "SSGA_BOND_FUNDS", ("ZZBW",))
    answers = {fund_figures.SSGA_PRODUCT_URL: SSGA, fund_figures.BLACKROCK_URL: BLACKROCK}

    def fetch(url):
        return answers.get(url) or _ishares([("A", "Fixed Income", "100", "8.0")])

    lines = FundFigures(db, fetch).run(NOW)
    assert lines == [
        "HYG: yield 8.00% on 2026-12-24",
        "ZZBW: yield 3.66% on 2026-12-23",
        "BlackRock: 2 US-dollar assets, data as of 2026-09-30",
    ]
    assert {f.source for f in db.query(SourceFile)} == {"ishares_returns", "ssga_product", "blackrock_cma"}
    assert db.get(MacroSeries, "SURVEY_BLK_US_CASH").area == "survey"
    FundFigures(db, fetch).run(NOW)
    rows = db.query(MacroValueHist).filter_by(code="FUND_YTM_HYG").all()
    assert [(r.observed, r.value, r.known_from) for r in rows] == [(date(2026, 12, 24), Decimal("8.000000"), date(2026, 12, 28))]


def test_one_file_failing_leaves_the_others(db, monkeypatch):
    monkeypatch.setattr(fund_figures, "ISHARES_BOND_FUNDS", ("HYG",))

    def fetch(url):
        if url == fund_figures.BLACKROCK_URL:
            raise OSError("no answer")
        return SSGA if url == fund_figures.SSGA_PRODUCT_URL else _ishares([("A", "Fixed Income", "100", "8.0")])

    lines = FundFigures(db, fetch).run(NOW)
    assert lines[0].startswith("HYG: yield") and lines[-1] == "BlackRock: not read (OSError)"


def test_a_run_at_two_utc_is_known_from_new_yorks_day(db, monkeypatch):
    # 02:00 UTC on 29 December is 9:00 PM on the 28th in New York: the figures are known from the 28th.
    monkeypatch.setattr(fund_figures, "ISHARES_BOND_FUNDS", ("HYG",))
    monkeypatch.setattr(fund_figures, "SSGA_BOND_FUNDS", ())
    answers = {fund_figures.BLACKROCK_URL: BLACKROCK}
    FundFigures(db, lambda url: answers.get(url) or _ishares([("A", "Fixed Income", "100", "8.0")])).run(
        datetime(2026, 12, 29, 2, 0, tzinfo=timezone.utc))
    row = db.query(MacroValueHist).filter_by(code="FUND_YTM_HYG").one()
    assert row.known_from == date(2026, 12, 28)
    assert {f.as_of for f in db.query(SourceFile)} == {date(2026, 12, 28)}
