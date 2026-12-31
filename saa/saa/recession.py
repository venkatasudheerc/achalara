"""Research: can the chance of a US recession in the next 12 months be estimated well enough to
show on the Macro view?

Run by hand (``python -m saa.recession``); it prints a report and changes nothing. It is not
part of a run, of ``publish-macro`` or of any schedule, and it reads only ``md.macro_value``.

The model is a probit of "a recession in any of the next 12 months" on the month's average of
the 10-year less 3-month Treasury spread (``T10Y3M``), with one more input tried at a time. Each
past month's estimate is fitted only on what was known at the end of that month:

- **Inputs** are read as they were known then (``known_from`` and ``known_to``). Before a
  series' first stored vintage, each value is taken as first stored, which is a later vintage
  (the assumption is printed with the report).
- **Recession months** are those FRED's ``USREC`` marked as known then. FRED's vintages of
  ``USREC`` begin in May 2011; before that, what was known is rebuilt from the NBER's
  announcement dates (``NBER``), in ``USREC``'s convention: the months after a peak through the
  trough, and while a trough is not yet announced, every month since the peak.
- **A month counts as "no recession" only once ``LAG`` months have passed.** The NBER took up to
  12 months to call a peak (December 2007, called on 1 December 2008), so a recent month with no
  recession declared is left out of the fit, never read as calm.

Nothing here is advice or a forecast on any page: it is a test of whether one could be shown.
"""
import argparse
import math
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Callable, Dict, List, Optional, Sequence, Tuple

import numpy as np
from scipy import optimize, stats

# The NBER's business cycle dates since 1980 and the days each turn was announced
# (nber.org/research/business-cycle-dating): peak month, trough month, peak called, trough called.
NBER: List[Tuple[str, str, str, str]] = [
    ("1980-01", "1980-07", "1980-06-03", "1981-07-08"),
    ("1981-07", "1982-11", "1982-01-06", "1983-07-08"),
    ("1990-07", "1991-03", "1991-04-25", "1992-12-22"),
    ("2001-03", "2001-11", "2001-11-26", "2003-07-17"),
    ("2007-12", "2009-06", "2008-12-01", "2010-09-20"),
    ("2020-02", "2020-04", "2020-06-08", "2021-07-19"),
]
HORIZON = 12  # the next 12 months
LAG = 12  # months before a month with no recession declared counts as "no recession"
SPREAD = "T10Y3M"
RECESSION = "USREC"
CANDIDATES = ("NFCI", "BAA10Y")
ALARM = 0.30  # an estimate at or above this is read as a warning
CLIP = 0.001  # log loss reads estimates between 0.1% and 99.9%
BLOCK = 24  # months in a bootstrap block, so overlapping outcomes are resampled together
DRAWS = 2000
SEED = 7
HAC_LAGS = 12  # Newey-West lags for the estimate's range: outcomes overlap by 11 months

Row = Tuple[str, date, float, date, Optional[date]]  # code, observed, value, known from, known to


def month(d: date) -> int:
    return d.year * 12 + d.month - 1


def parse_month(text: str) -> int:
    year, mon = text.split("-")
    return int(year) * 12 + int(mon) - 1


def month_end(m: int) -> date:
    year, mon = divmod(m + 1, 12)
    return date(year, mon + 1, 1) - timedelta(days=1)


def label(m: int) -> str:
    return f"{m // 12}-{m % 12 + 1:02d}"


# -- what was known when ------------------------------------------------------------------


class Vintages:
    """One series' rows, each value with the days it was known."""

    def __init__(self, rows: Sequence[Row]):
        self.observed = np.array([month(r[1]) for r in rows], dtype=np.int64)
        self.day = np.array([r[1].toordinal() for r in rows], dtype=np.int64)
        self.value = np.array([r[2] for r in rows], dtype=float)
        self.known_from = np.array([r[3].toordinal() for r in rows], dtype=np.int64)
        self.known_to = np.array([r[4].toordinal() if r[4] else 10**9 for r in rows], dtype=np.int64)
        self.first_known = int(self.known_from.min()) if rows else 10**9
        # Before the first vintage: each observation as first stored.
        order = np.lexsort((self.known_from, self.day))
        first = np.ones(len(order), dtype=bool)
        first[1:] = self.day[order][1:] != self.day[order][:-1]
        self.earliest = np.zeros(len(rows), dtype=bool)
        self.earliest[order[first]] = True
        self._cache: Dict[int, Dict[int, float]] = {}

    def monthly(self, day: date) -> Dict[int, float]:
        """Each month's average of the values known on ``day``, for months up to ``day``."""
        d = day.toordinal()
        if d in self._cache:
            return self._cache[d]
        if d < self.first_known:
            mask = self.earliest
        else:
            mask = (self.known_from <= d) & (self.known_to >= d)
        mask = mask & (self.day <= d)
        months, values = self.observed[mask], self.value[mask]
        out: Dict[int, float] = {}
        if len(months):
            base = months.min()
            sums = np.bincount(months - base, weights=values)
            counts = np.bincount(months - base)
            out = {int(base + i): float(s / c) for i, (s, c) in enumerate(zip(sums, counts)) if c}
        self._cache[d] = out
        return out

    def before_vintages(self) -> date:
        return date.fromordinal(self.first_known)


def nber_recession_months(day: date) -> set:
    """The recession months known on ``day`` from the NBER's announcements, in USREC's
    convention: after the peak through the trough, or through ``day`` while the trough is not
    yet announced."""
    known = set()
    for peak, trough, peak_called, trough_called in NBER:
        if date.fromisoformat(peak_called) > day:
            continue
        last = parse_month(trough) if date.fromisoformat(trough_called) <= day else month(day)
        known.update(range(parse_month(peak) + 1, last + 1))
    return known


class Recessions:
    """Which months were known to be in recession on a given day."""

    def __init__(self, usrec: Vintages):
        self.usrec = usrec

    def known(self, day: date) -> set:
        if day.toordinal() < self.usrec.first_known:
            return nber_recession_months(day)
        return {m for m, v in self.usrec.monthly(day).items() if v >= 0.5}

    def final(self, today: date) -> set:
        return self.known(today)


# -- labels, the model and the scores -----------------------------------------------------


def labels(recession: set, now: int, months: Sequence[int]) -> Dict[int, int]:
    """For each month, 1 if a recession month known now falls in its next 12, 0 if all 12 are at
    least LAG months before ``now`` and none is a recession; otherwise left out."""
    out = {}
    for s in months:
        window = range(s + 1, s + HORIZON + 1)
        if any(m in recession and m <= now for m in window):
            out[s] = 1
        elif s + HORIZON <= now - LAG:
            out[s] = 0
    return out


def _cdf(z):
    return stats.norm.cdf(z)


@dataclass
class Probit:
    beta: np.ndarray
    cov: Optional[np.ndarray] = None

    def predict(self, x: np.ndarray) -> np.ndarray:
        return _cdf(x @ self.beta)


def fit_probit(X: np.ndarray, y: np.ndarray, hac: bool = False) -> Probit:
    """Maximum likelihood; with ``hac``, a Newey-West covariance for the overlapping outcomes."""

    def nll(b):
        z = X @ b
        return -np.sum(y * stats.norm.logcdf(z) + (1 - y) * stats.norm.logsf(z))

    def grad(b):
        z = X @ b
        pdf = stats.norm.pdf(z)
        lam = np.where(y == 1, pdf / np.clip(_cdf(z), 1e-300, None), -pdf / np.clip(1 - _cdf(z), 1e-300, None))
        return -(X * lam[:, None]).sum(axis=0)

    start = np.zeros(X.shape[1])
    start[0] = stats.norm.ppf(np.clip(y.mean(), 0.01, 0.99))
    result = optimize.minimize(nll, start, jac=grad, method="BFGS")
    beta = result.x
    if not hac:
        return Probit(beta)
    z = X @ beta
    pdf, cdf = stats.norm.pdf(z), np.clip(_cdf(z), 1e-12, 1 - 1e-12)
    scores = X * ((y - cdf) * pdf / (cdf * (1 - cdf)))[:, None]
    info = (X * (pdf**2 / (cdf * (1 - cdf)))[:, None]).T @ X  # the expected information
    meat = scores.T @ scores
    for lag in range(1, HAC_LAGS + 1):
        w = 1 - lag / (HAC_LAGS + 1)
        gamma = scores[lag:].T @ scores[:-lag]
        meat += w * (gamma + gamma.T)
    bread = np.linalg.inv(info)
    return Probit(beta, bread @ meat @ bread)


def brier(p: np.ndarray, y: np.ndarray) -> float:
    return float(np.mean((p - y) ** 2))


def log_loss(p: np.ndarray, y: np.ndarray) -> float:
    p = np.clip(p, CLIP, 1 - CLIP)
    return float(-np.mean(y * np.log(p) + (1 - y) * np.log(1 - p)))


# -- the test, month by month -------------------------------------------------------------


@dataclass
class Data:
    inputs: Dict[str, Vintages]
    recessions: Recessions
    today: date


@dataclass
class Path:
    """One model's estimates, each made at the end of its month from what was known then."""

    inputs: Tuple[str, ...]
    estimate: Dict[int, float] = field(default_factory=dict)
    baseline: Dict[int, float] = field(default_factory=dict)


def features(data: Data, inputs: Sequence[str], day: date) -> Dict[int, List[float]]:
    columns = [data.inputs[c].monthly(day) for c in inputs]
    months = set(columns[0])
    for col in columns[1:]:
        months &= set(col)
    return {m: [col[m] for col in columns] for m in sorted(months)}


def training(data: Data, inputs: Sequence[str], now: int, leave_out: Callable[[int], bool] = lambda s: False):
    day = month_end(now)
    known = features(data, inputs, day)
    ys = labels(data.recessions.known(day), now, [m for m in known if m < now])
    rows = [s for s in ys if not leave_out(s)]
    X = np.array([[1.0] + known[s] for s in rows])
    y = np.array([ys[s] for s in rows], dtype=float)
    return known, X, y


def walk(data: Data, inputs: Sequence[str], start: int, end: int, leave_out=lambda s: False, min_positive: int = 6) -> Path:
    """Estimates for each month from ``start`` to ``end``, each fitted on what was known then.
    A month whose fit has fewer than ``min_positive`` recession outcomes gets none."""
    path = Path(tuple(inputs))
    for now in range(start, end + 1):
        known, X, y = training(data, inputs, now, leave_out)
        if now not in known or len(y) == 0 or y.sum() < min_positive or y.sum() == len(y):
            continue
        model = fit_probit(X, y)
        path.estimate[now] = float(model.predict(np.array([1.0] + known[now])))
        path.baseline[now] = float(y.mean())
    return path


def outcomes(data: Data, months: Sequence[int]) -> Dict[int, int]:
    """What happened, as known today, for the months whose next 12 are settled."""
    now = month(data.today)
    return labels(data.recessions.final(data.today), now, months)


# -- the report's parts -------------------------------------------------------------------


@dataclass
class Scores:
    months: int
    brier: float
    brier_base: float
    log_loss: float
    log_loss_base: float
    skill: Tuple[float, float, float]  # Brier skill score, and its 90% range
    log_gain: Tuple[float, float, float]  # log loss of the baseline less the model's, and its range


def _blocks(n: int, rng) -> np.ndarray:
    starts = rng.integers(0, max(n - BLOCK, 0) + 1, size=math.ceil(n / BLOCK))
    return np.concatenate([np.arange(s, min(s + BLOCK, n)) for s in starts])[:n]


def score(p: np.ndarray, base: np.ndarray, y: np.ndarray) -> Scores:
    rng = np.random.default_rng(SEED)
    skills, gains = [], []
    for _ in range(DRAWS):
        i = _blocks(len(y), rng)
        bb = brier(base[i], y[i])
        skills.append(1 - brier(p[i], y[i]) / bb if bb > 0 else 0.0)
        gains.append(log_loss(base[i], y[i]) - log_loss(p[i], y[i]))
    b, bb = brier(p, y), brier(base, y)
    ll, llb = log_loss(p, y), log_loss(base, y)
    lo, hi = np.percentile(skills, [5, 95])
    glo, ghi = np.percentile(gains, [5, 95])
    return Scores(len(y), b, bb, ll, llb, (1 - b / bb, float(lo), float(hi)), (llb - ll, float(glo), float(ghi)))


def compare(p1: np.ndarray, p2: np.ndarray, y: np.ndarray) -> Tuple[float, float, float]:
    """Log loss of the first less the second's (above 0: the second is better), and its 90% range."""
    rng = np.random.default_rng(SEED)
    diffs = []
    for _ in range(DRAWS):
        i = _blocks(len(y), rng)
        diffs.append(log_loss(p1[i], y[i]) - log_loss(p2[i], y[i]))
    lo, hi = np.percentile(diffs, [5, 95])
    return log_loss(p1, y) - log_loss(p2, y), float(lo), float(hi)


def runs(months: Sequence[int], flags: Sequence[bool]) -> List[Tuple[int, int]]:
    """Consecutive months where the flag holds, as (first, last)."""
    out, start, prev = [], None, None
    for m, f in zip(months, flags):
        if f and start is not None and prev == m - 1:
            prev = m
            continue
        if start is not None:
            out.append((start, prev))
            start = None
        if f:
            start, prev = m, m
    if start is not None:
        out.append((start, prev))
    return out


def alarms(path: Path, happened: Dict[int, int]) -> List[Tuple[int, int, float, str]]:
    """Each run of estimates at or above ALARM: (first, last, highest, what followed)."""
    months = sorted(path.estimate)
    out = []
    for first, last in runs(months, [path.estimate[m] >= ALARM for m in months]):
        span = range(first, last + 1)
        peak = max(path.estimate[m] for m in span)
        known = [happened[m] for m in span if m in happened]
        if any(known):
            what = "a recession followed"
        elif len(known) == len(span):
            what = "false alarm"
        elif known:
            what = "false alarm so far; later months not yet known"
        else:
            what = "not yet known"
        out.append((first, last, peak, what))
    return out


def before_each_recession(path: Path) -> List[Tuple[str, List[Optional[float]], float]]:
    """For each recession, the estimate 12, 6, 3 and 1 month(s) before its first month, and the
    highest in those 12 months."""
    out = []
    for peak, *_ in NBER:
        first = parse_month(peak) + 1
        shown = [path.estimate.get(first - k) for k in (12, 6, 3, 1)]
        window = [path.estimate[m] for m in range(first - 12, first) if m in path.estimate]
        if window:
            out.append((label(first), shown, max(window)))
    return out


BINS = [(0.0, 0.1), (0.1, 0.2), (0.2, 0.4), (0.4, 0.6), (0.6, 1.0001)]


def calibration(p: np.ndarray, y: np.ndarray, months: np.ndarray):
    """For each band of estimates: months, the average estimate, how often a recession followed,
    and in how many separate runs of months the band was reached."""
    out = []
    for lo, hi in BINS:
        i = (p >= lo) & (p < hi)
        n = int(i.sum())
        spells = len(runs(list(months[i]), [True] * n)) if n else 0
        out.append((lo, min(hi, 1.0), n, float(p[i].mean()) if n else None, float(y[i].mean()) if n else None, spells))
    return out


def today_estimate(data: Data, inputs: Sequence[str], leave_out=lambda s: False):
    """The latest month's estimate and its 90% range, from a fit on everything known today."""
    now = month(data.today)
    known, X, y = training(data, inputs, now, leave_out)
    latest = max(known)
    model = fit_probit(X, y, hac=True)
    x = np.array([1.0] + known[latest])
    z = float(x @ model.beta)
    sd = float(math.sqrt(x @ model.cov @ x))
    return latest, known[latest], float(_cdf(z)), float(_cdf(z - 1.645 * sd)), float(_cdf(z + 1.645 * sd)), model.beta


# -- reading the data and the report ------------------------------------------------------


def read(db, codes: Sequence[str]) -> Dict[str, List[Row]]:
    """Every stored value of the series, with the days each was known, from ``md.macro_value``."""
    from sqlalchemy import text

    rows: Dict[str, List[Row]] = {c: [] for c in codes}
    result = db.execute(
        text(
            "select code, observed, value, known_from, known_to from md.macro_value "
            "where code = any(:codes) order by code, observed, known_from"
        ),
        {"codes": list(codes)},
    )
    for code, observed, value, known_from, known_to in result:
        rows[code].append((code, observed, float(value), known_from, known_to))
    return rows


def _pct(p: Optional[float]) -> str:
    return "–" if p is None else f"{100 * p:.0f}%"


def _evaluate(data: Data, inputs, start, end, leave_out):
    path = walk(data, inputs, start, end, leave_out)
    happened = outcomes(data, sorted(path.estimate))
    ms = np.array([m for m in sorted(path.estimate) if m in happened and not leave_out(m)])
    p = np.array([path.estimate[m] for m in ms])
    base = np.array([path.baseline[m] for m in ms])
    y = np.array([happened[m] for m in ms], dtype=float)
    return path, happened, ms, p, base, y


def in_2020(m: int) -> bool:
    """A month whose next 12 hold the 2020 recession (March and April 2020)."""
    return parse_month("2019-03") <= m <= parse_month("2020-03")


def report(data: Data, start: str = "1985-01", compare_from: str = "1992-01") -> str:
    today = month(data.today)
    lines = [f"# Recession in the next 12 months: a test (data as stored on {data.today.isoformat()})", ""]
    lines.append("Assumptions:")
    for code, v in data.inputs.items():
        if code == RECESSION:
            continue
        lines.append(
            f"- {code}: vintages from {v.before_vintages().isoformat()}; before that, each value as first stored."
        )
    lines.append(
        f"- {RECESSION}: vintages from {data.recessions.usrec.before_vintages().isoformat()}; before that, "
        "what was known is rebuilt from the NBER's announcement dates."
    )
    lines.append(f"- A month counts as 'no recession' only {LAG} months after; log loss reads estimates between 0.1% and 99.9%.")
    lines.append("")

    end = today
    for title, leave_out in (("All months", lambda s: False), ("Without 2020", in_2020)):
        path, happened, ms, p, base, y = _evaluate(data, (SPREAD,), parse_month(start), end, leave_out)
        s = score(p, base, y)
        lines += [f"## {SPREAD} alone, {title.lower()} ({label(ms[0])} to {label(ms[-1])}, {s.months} months)", ""]
        lines.append("| | Model | Average rate known then |")
        lines.append("|---|---:|---:|")
        lines.append(f"| Brier score | {s.brier:.3f} | {s.brier_base:.3f} |")
        lines.append(f"| Log loss | {s.log_loss:.3f} | {s.log_loss_base:.3f} |")
        lines.append("")
        lines.append(f"Brier skill: {s.skill[0]:+.2f} (90% range {s.skill[1]:+.2f} to {s.skill[2]:+.2f}). "
                     f"Log loss gain: {s.log_gain[0]:+.3f} ({s.log_gain[1]:+.3f} to {s.log_gain[2]:+.3f}).")
        lines.append("")
        if title == "All months":
            lines += ["### Before each recession", "", "| Recession began | 12 months before | 6 | 3 | 1 | Highest in the 12 |", "|---|---:|---:|---:|---:|---:|"]
            for began, shown, top in before_each_recession(path):
                lines.append(f"| {began} | " + " | ".join(_pct(v) for v in shown) + f" | {_pct(top)} |")
            lines.append("")
            missed = [b for b, _, top in before_each_recession(path) if top < ALARM]
            lines.append(f"Missed (never {_pct(ALARM)} or more in the 12 months before): {', '.join(missed) or 'none'}.")
            lines.append("")
            lines += [f"### Every run of estimates at {_pct(ALARM)} or more", "", "| From | To | Highest | What followed |", "|---|---|---:|---|"]
            for first, last, top, what in alarms(path, happened):
                lines.append(f"| {label(first)} | {label(last)} | {_pct(top)} | {what} |")
            lines.append("")
            lines += ["### Does a stated chance come true that often?", "", "| Estimate | Months | Average estimate | Recession followed | Separate spells |", "|---|---:|---:|---:|---:|"]
            for lo, hi, n, mean, rate, spells in calibration(p, y, ms):
                lines.append(f"| {_pct(lo)} to {_pct(hi)} | {n} | {_pct(mean)} | {_pct(rate)} | {spells} |")
            lines.append("")

    lines += [f"## One more input at a time, against {SPREAD} alone ({compare_from} on)", "",
              "Log loss of the spread alone less the model with the input: above 0, the input helps.", "",
              "| Input | All months | 90% range | Without 2020 | 90% range | Kept |", "|---|---:|---|---:|---|---|"]
    for extra in CANDIDATES:
        results = []
        for leave_out in (lambda s: False, in_2020):
            a = walk(data, (SPREAD,), parse_month(compare_from), end, leave_out)
            b = walk(data, (SPREAD, extra), parse_month(compare_from), end, leave_out)
            happened = outcomes(data, sorted(set(a.estimate) & set(b.estimate)))
            ms = [m for m in sorted(happened) if m in a.estimate and m in b.estimate and not leave_out(m)]
            y = np.array([happened[m] for m in ms], dtype=float)
            results.append(compare(np.array([a.estimate[m] for m in ms]), np.array([b.estimate[m] for m in ms]), y))
        kept = all(r[1] > 0 for r in results)
        lines.append(
            f"| {extra} | {results[0][0]:+.3f} | {results[0][1]:+.3f} to {results[0][2]:+.3f} | "
            f"{results[1][0]:+.3f} | {results[1][1]:+.3f} to {results[1][2]:+.3f} | {'yes' if kept else 'no'} |"
        )
    lines.append("")

    lines += ["## Today", ""]
    for title, leave_out in (("Fitted on every month", lambda s: False), ("Fitted without 2020", in_2020)):
        latest, x, p, lo, hi, beta = today_estimate(data, (SPREAD,), leave_out)
        lines.append(
            f"- {title}: {label(latest)}, {SPREAD} averaged {x[0]:.2f} points: {_pct(p)} "
            f"(90% range {_pct(lo)} to {_pct(hi)}; probit {beta[0]:+.2f} {beta[1]:+.2f} × spread)."
        )
    lines.append("")
    return "\n".join(lines)


def load(db, today: date) -> Data:
    rows = read(db, (SPREAD, RECESSION) + CANDIDATES)
    inputs = {code: Vintages(rows[code]) for code in (SPREAD,) + CANDIDATES if rows[code]}
    return Data(inputs, Recessions(Vintages(rows[RECESSION])), today)


def main(argv: Optional[Sequence[str]] = None) -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", help="a database address (default: the engine's own login)")
    args = parser.parse_args(argv)
    from saa import clock, db

    with db.session(args.url) as session:
        data = load(session, clock.today())
    print(report(data))


if __name__ == "__main__":
    main()
