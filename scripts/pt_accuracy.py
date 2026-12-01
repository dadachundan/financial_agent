#!/usr/bin/env python3
"""Score how accurate sell-side price targets were at 3 and 6 months.

Reads the calls in ``db/stock_price_target.db`` (read-only, via db_paths),
pulls daily prices for every ticker plus a local benchmark index from
yfinance, and measures each call against what the stock actually did.

Per call and horizon (91 / 182 calendar days after the report date):

* implied upside   u = PT / P0 - 1          (P0 = close on/before report date)
* realized return  r = P_h / P0 - 1          (P_h = close on/before report + h)
* excess return    r - benchmark return over the same window
* direction hit    sign(r) == sign(u)        (only calls with |u| >= 5%)
* touched target   close reached PT at any point inside the window
* on pace          r >= u * h/12  (the stock covered at least the pro-rata
                   share of the 12-month target path)

Aggregates: overall, by broker, by rating bucket, by market, plus the
information coefficient (Spearman rank correlation of implied upside vs
realized / excess return) — the cleanest "do higher targets predict higher
returns" number.

Cleaning (every exclusion is counted in the report):
* no numeric PT (still used for the rating-only test), unknown rating
* duplicate call: same ticker + broker + PT within 14 days (keep earliest)
* target currency != listing currency
* our P0 disagrees with the stored report-date price by > 25% (wrong ticker
  or share class)
* implausible implied upside (< -70% or > +200%) → almost always a unit /
  currency / share-class error in the extraction
* report date in the future, or horizon not yet elapsed

Prices: yfinance ``Close`` with auto_adjust=False is split-adjusted but not
dividend-adjusted. Targets set before a later split are divided by the split
factor so PT and price stay in the same units.

Outputs (default ``reports/pt_accuracy/``):
  PT_Accuracy_3m_6m_<asof>.md, pt_accuracy_calls_<asof>.csv, charts/*.png

Usage:
  /opt/anaconda3/bin/python3 scripts/pt_accuracy.py [--asof YYYY-MM-DD]
      [--out-dir reports/pt_accuracy] [--refresh-prices]
"""
from __future__ import annotations

import argparse
import math
import pickle
import sqlite3
import sys
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from db_paths import db_path  # noqa: E402

HORIZONS = {"3m": 91, "6m": 182}
DIRECTION_MIN_UPSIDE = 0.05
UPSIDE_BOUNDS = (-0.70, 2.00)
P0_TOLERANCE = 0.25
DUP_WINDOW_DAYS = 14
MIN_BROKER_N = 30
CACHE_DIR = Path.home() / ".cache" / "finagent" / "pt_accuracy"

BULL = {"buy", "overweight", "outperform", "top pick", "conviction buy",
        "strong buy", "accumulate", "add"}
NEUTRAL = {"neutral", "hold", "equal-weight", "equal weight", "market-perform",
           "market perform", "in-line", "in line", "sector perform", "peer perform"}
BEAR = {"sell", "underweight", "underperform", "reduce", "strong sell"}

# Ticker suffix → (market label, benchmark index symbol on Yahoo Finance)
MARKETS = {
    "US": ("US", "^GSPC"), "HK": ("Hong Kong", "^HSI"),
    # Yahoo's CSI 300 index (000300.SS) returns almost no history; the
    # Huatai-PB CSI 300 ETF tracks it and has a full daily series.
    "SS": ("China A", "510300.SS"), "SZ": ("China A", "510300.SS"),
    "T": ("Japan", "^N225"), "TW": ("Taiwan", "^TWII"), "TWO": ("Taiwan", "^TWII"),
    "KS": ("Korea", "^KS11"), "KQ": ("Korea", "^KS11"),
    "DE": ("Europe", "^STOXX50E"), "PA": ("Europe", "^STOXX50E"),
    "AS": ("Europe", "^STOXX50E"), "MI": ("Europe", "^STOXX50E"),
    "SW": ("Europe", "^STOXX50E"), "ST": ("Europe", "^STOXX50E"),
    "CO": ("Europe", "^STOXX50E"), "MC": ("Europe", "^STOXX50E"),
    "HE": ("Europe", "^STOXX50E"), "OL": ("Europe", "^STOXX50E"),
    "BR": ("Europe", "^STOXX50E"), "LS": ("Europe", "^STOXX50E"),
    "VI": ("Europe", "^STOXX50E"), "IR": ("Europe", "^STOXX50E"),
    "SI": ("Singapore", "^STI"),
    "L": ("UK", "^FTSE"), "AX": ("Australia", "^AXJO"),
    "NS": ("India", "^NSEI"), "BO": ("India", "^NSEI"),
    "JK": ("Indonesia", "^JKSE"), "TO": ("Canada", "^GSPTSE"),
}

SOURCE_NOTE = ("Source: sell-side PT calls from zsxq broker PDFs (db/stock_price_target.db) · "
               "prices & benchmarks (S&P 500, HSI, CSI 300 ETF 510300.SS, Nikkei, TAIEX, KOSPI, "
               "Euro Stoxx 50 …): Yahoo Finance via yfinance")


# ---------------------------------------------------------------------------
# Pure helpers (unit-tested in tests/test_pt_accuracy.py)
# ---------------------------------------------------------------------------

def rating_bucket(rating: str | None) -> str | None:
    """Map a free-text broker rating to Bull / Neutral / Bear (None if unknown)."""
    if not rating:
        return None
    r = rating.strip().lower()
    r = r.split("(")[0].split("/")[0].strip()
    if r in BULL:
        return "Bull"
    if r in NEUTRAL:
        return "Neutral"
    if r in BEAR:
        return "Bear"
    return None


def market_of(ticker: str) -> tuple[str, str | None]:
    """Return (market label, benchmark symbol) from a Yahoo ticker suffix."""
    sfx = ticker.rsplit(".", 1)[1].upper() if "." in ticker else "US"
    return MARKETS.get(sfx, ("Other", None))


def split_factor_after(splits: pd.Series, d: pd.Timestamp) -> float:
    """Cumulative split ratio for splits strictly after date ``d``."""
    if splits is None or splits.empty:
        return 1.0
    s = splits[(splits.index > d) & (splits > 0)]
    return float(np.prod(s.values)) if len(s) else 1.0


def close_on_or_before(px: pd.Series, d: pd.Timestamp, max_gap_days: int = 7):
    """Last close on or before ``d`` within ``max_gap_days``; None otherwise."""
    sub = px.loc[:d].dropna()
    if sub.empty or (d - sub.index[-1]).days > max_gap_days:
        return None
    return float(sub.iloc[-1])


def dedupe_calls(df: pd.DataFrame, window_days: int = DUP_WINDOW_DAYS) -> pd.DataFrame:
    """Drop repeats of the same ticker+broker+PT within ``window_days`` (keep earliest)."""
    df = df.sort_values("report_date")
    keep = []
    last_seen: dict[tuple, pd.Timestamp] = {}
    for idx, row in df.iterrows():
        key = (row.company_ticker, row.research_institute,
               None if pd.isna(row.price_target) else round(float(row.price_target), 4),
               row.rating_bucket)
        prev = last_seen.get(key)
        if prev is not None and (row.report_date - prev).days <= window_days:
            continue
        last_seen[key] = row.report_date
        keep.append(idx)
    return df.loc[keep]


def score_call(px: pd.Series, bench: pd.Series | None, d0: pd.Timestamp,
               days: int, p0: float, pt: float | None) -> dict | None:
    """Metrics for one call at one horizon, or None if horizon not reached."""
    dh = d0 + pd.Timedelta(days=days)
    if px.dropna().index.max() < dh:
        return None
    ph = close_on_or_before(px, dh)
    if ph is None:
        return None
    r = ph / p0 - 1
    out = {"realized": r, "excess": np.nan, "implied": np.nan, "direction_hit": np.nan,
           "touched": np.nan, "on_pace": np.nan, "pt_gap": np.nan}
    if bench is not None and not bench.empty:
        b0, bh = close_on_or_before(bench, d0), close_on_or_before(bench, dh)
        if b0 and bh:
            out["excess"] = r - (bh / b0 - 1)
    if pt is not None and not math.isnan(pt):
        u = pt / p0 - 1
        window = px.loc[(px.index > d0) & (px.index <= dh)].dropna()
        out["implied"] = u
        out["pt_gap"] = ph / pt - 1
        out["touched"] = float((window >= pt).any() if u >= 0 else (window <= pt).any())
        if abs(u) >= DIRECTION_MIN_UPSIDE:
            out["direction_hit"] = float(np.sign(r) == np.sign(u))
        pace = u * days / 365
        out["on_pace"] = float(r >= pace if u >= 0 else r <= pace)
    return out


def spearman(x: pd.Series, y: pd.Series) -> float:
    m = x.notna() & y.notna()
    if m.sum() < 5:
        return float("nan")
    return float(x[m].rank().corr(y[m].rank()))


# ---------------------------------------------------------------------------
# Data loading
# ---------------------------------------------------------------------------

def load_calls() -> pd.DataFrame:
    path = db_path("stock_price_target.db")
    con = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
    df = pd.read_sql_query(
        "SELECT id, company_ticker, company_name, research_institute, rating, "
        "price_target, target_currency, report_date, report_date_price, price_currency "
        "FROM price_targets", con)
    con.close()
    df["research_institute"] = df["research_institute"].replace({"BofA Securities": "BofA"})
    df["report_date"] = pd.to_datetime(df["report_date"], errors="coerce")
    df["rating_bucket"] = df["rating"].map(rating_bucket)
    mk = df["company_ticker"].map(market_of)
    df["market"] = mk.map(lambda t: t[0])
    df["benchmark"] = mk.map(lambda t: t[1])
    return df


def fetch_prices(symbols: list[str], start: str, end: str, refresh: bool):
    """Return {symbol: (close Series, splits Series)}; cached per end date."""
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    cache = CACHE_DIR / f"prices_{start}_{end}.pkl"
    data: dict = {}
    if cache.exists() and not refresh:
        data = pickle.loads(cache.read_bytes())
    missing = [s for s in symbols if s not in data]
    if missing:
        import yfinance as yf
        for i in range(0, len(missing), 150):
            batch = missing[i:i + 150]
            print(f"  yfinance batch {i // 150 + 1}/{math.ceil(len(missing) / 150)} "
                  f"({len(batch)} symbols)", file=sys.stderr)
            df = yf.download(batch, start=start, end=end, auto_adjust=False, actions=True,
                             progress=False, threads=True, group_by="column")
            for s in batch:
                try:
                    close = df["Close"][s] if isinstance(df.columns, pd.MultiIndex) else df["Close"]
                    spl = (df["Stock Splits"][s] if isinstance(df.columns, pd.MultiIndex)
                           else df["Stock Splits"])
                    close = close.dropna()
                    close.index = close.index.tz_localize(None)
                    spl = spl.fillna(0)
                    spl.index = spl.index.tz_localize(None)
                    data[s] = (close, spl[spl > 0])
                except Exception:
                    data[s] = (pd.Series(dtype=float), pd.Series(dtype=float))
        cache.write_bytes(pickle.dumps(data))
    return data


# ---------------------------------------------------------------------------
# Pipeline
# ---------------------------------------------------------------------------

def build(asof: date, refresh: bool):
    raw = load_calls()
    log: list[tuple[str, int]] = [("Calls in stock_price_target.db", len(raw))]

    df = raw[raw["report_date"].notna() & (raw["report_date"] <= pd.Timestamp(asof))]
    log.append(("Dropped: missing or future report date", len(raw) - len(df)))
    n = len(df)
    df = df[df["rating_bucket"].notna() | df["price_target"].notna()]
    log.append(("Dropped: no PT and unrecognised rating", n - len(df)))
    n = len(df)
    df = dedupe_calls(df)
    log.append((f"Dropped: duplicate call (same ticker/broker/PT within {DUP_WINDOW_DAYS}d)",
                n - len(df)))

    start = (df["report_date"].min() - pd.Timedelta(days=15)).date().isoformat()
    end = (asof + timedelta(days=1)).isoformat()
    symbols = sorted(set(df["company_ticker"]) | set(df["benchmark"].dropna()))
    prices = fetch_prices(symbols, start, end, refresh)

    rows = []
    reasons = {"no price history": 0, "currency mismatch": 0, "P0 disagrees with stored price": 0,
               "implausible implied upside": 0}
    for row in df.itertuples():
        close, splits = prices.get(row.company_ticker, (pd.Series(dtype=float), None))
        if close.empty:
            reasons["no price history"] += 1
            continue
        d0 = row.report_date
        p0 = close_on_or_before(close, d0)
        if p0 is None:
            reasons["no price history"] += 1
            continue
        pt = None if pd.isna(row.price_target) else float(row.price_target)
        if pt is not None:
            if (row.target_currency and row.price_currency
                    and row.target_currency != row.price_currency):
                reasons["currency mismatch"] += 1
                pt = None
            else:
                pt = pt / split_factor_after(splits, d0)
        stored = row.report_date_price
        if stored and not pd.isna(stored):
            stored_adj = stored / split_factor_after(splits, d0)
            if abs(p0 / stored_adj - 1) > P0_TOLERANCE:
                reasons["P0 disagrees with stored price"] += 1
                continue
        if pt is not None and not (UPSIDE_BOUNDS[0] < pt / p0 - 1 < UPSIDE_BOUNDS[1]):
            reasons["implausible implied upside"] += 1
            pt = None
        bench = prices.get(row.benchmark, (None, None))[0] if row.benchmark else None
        for h, days in HORIZONS.items():
            m = score_call(close, bench, d0, days, p0, pt)
            if m is None:
                continue
            rows.append({"id": row.id, "ticker": row.company_ticker, "company": row.company_name,
                         "broker": row.research_institute, "rating": row.rating,
                         "rating_bucket": row.rating_bucket, "market": row.market,
                         "report_date": d0.date().isoformat(), "horizon": h, "p0": p0,
                         "pt_adj": pt, **m})
    for k, v in reasons.items():
        log.append((f"Dropped/PT voided: {k}", v))
    res = pd.DataFrame(rows)
    return res, log


def summarize(g: pd.DataFrame) -> dict:
    pt = g[g["implied"].notna()]
    return {
        "calls": len(g),
        "with_pt": len(pt),
        "median_implied": pt["implied"].median(),
        "median_realized": g["realized"].median(),
        "median_excess": g["excess"].median(),
        "direction_hit": pt["direction_hit"].mean(),
        "touched": pt["touched"].mean(),
        "on_pace": pt["on_pace"].mean(),
        "ic_realized": spearman(pt["implied"], pt["realized"]),
        "ic_excess": spearman(pt["implied"], pt["excess"]),
    }


def table(res: pd.DataFrame, by: str | None, min_n: int = 1) -> pd.DataFrame:
    out = []
    for h in HORIZONS:
        sub = res[res["horizon"] == h]
        groups = [("All", sub)] if by is None else list(sub.groupby(by))
        for key, g in groups:
            if len(g) < min_n:
                continue
            out.append({"horizon": h, "group": key, **summarize(g)})
    return pd.DataFrame(out)


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def _footer(fig, asof):
    import textwrap
    width = int(fig.get_figwidth() * 19)  # ~chars that fit at 7pt
    text = "\n".join(textwrap.wrap(f"{SOURCE_NOTE} · prices through {asof}", width))
    fig.text(0.01, 0.01, text, fontsize=7, color="#555", va="bottom")


def chart_calibration(res, out: Path, asof):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    pt = res[res["implied"].notna()].copy()
    fig, axes = plt.subplots(1, 2, figsize=(12, 4.8), sharey=True)
    for ax, (h, days) in zip(axes, HORIZONS.items()):
        s = pt[pt["horizon"] == h].copy()
        s["q"] = pd.qcut(s["implied"], 5, labels=False, duplicates="drop")
        g = s.groupby("q").agg(lo=("implied", "min"), hi=("implied", "max"),
                               implied=("implied", "median"), realized=("realized", "median"),
                               excess=("excess", "median"), n=("implied", "size"))
        x = np.arange(len(g))
        ax.bar(x - 0.2, g["realized"] * 100, 0.4, label="Median realized return", color="#2563eb")
        ax.bar(x + 0.2, g["excess"] * 100, 0.4, label="Median excess vs local index", color="#93c5fd")
        ax.plot(x, g["implied"] * days / 365 * 100, "o--", color="#d97706",
                label=f"Pro-rata implied upside ({days}/365 of PT gap)")
        ax.plot(x, g["implied"] * 100, "s:", color="#9ca3af", label="Full implied upside to PT")
        ax.axhline(0, color="#333", lw=0.6)
        ax.set_xticks(x)
        ax.set_xticklabels([f"{lo*100:.0f}% to {hi*100:.0f}%\n(n={n})"
                            for lo, hi, n in zip(g["lo"], g["hi"], g["n"])], fontsize=8)
        ax.set_title(f"{h} after report", fontsize=11)
        ax.set_xlabel("Implied upside quintile at report date")
    axes[0].set_ylabel("%")
    axes[0].legend(fontsize=8, loc="upper left")
    fig.suptitle("Do bigger price-target upsides lead to bigger returns?", fontsize=13)
    fig.tight_layout(rect=(0, 0.04, 1, 0.95))
    _footer(fig, asof)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def chart_brokers(btab, out: Path, asof):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    piv = btab.pivot(index="group", columns="horizon", values=["ic_excess", "direction_hit", "with_pt"])
    brokers = piv["ic_excess"].dropna(how="all").sort_values("6m" if "6m" in piv["ic_excess"] else "3m",
                                                             na_position="first").index
    fig, axes = plt.subplots(1, 2, figsize=(12, 0.45 * len(brokers) + 2), sharey=True)
    y = np.arange(len(brokers))
    for ax, metric, title, scale in [
            (axes[0], "ic_excess", "Information coefficient\n(rank corr. implied upside vs excess return)", 1),
            (axes[1], "direction_hit", "Direction hit rate\n(stock moved the way the PT implied)", 100)]:
        for off, h, col in [(-0.2, "3m", "#93c5fd"), (0.2, "6m", "#2563eb")]:
            if h in piv[metric]:
                vals = piv[metric][h].reindex(brokers) * scale
                ax.barh(y + off, vals, 0.4, color=col, label=h)
        ax.axvline(0 if metric == "ic_excess" else 50, color="#333", lw=0.6)
        ax.set_title(title, fontsize=10)
    labels = []
    for b in brokers:
        ns = [f"{h}:{int(piv['with_pt'][h].get(b))}" for h in HORIZONS
              if h in piv["with_pt"] and not pd.isna(piv["with_pt"][h].get(b))]
        labels.append(f"{b} ({', '.join(ns)})")
    axes[0].set_yticks(y)
    axes[0].set_yticklabels(labels, fontsize=8)
    axes[1].set_xlabel("%")
    axes[0].legend(fontsize=8)
    fig.suptitle(f"Broker scorecard (brokers with ≥{MIN_BROKER_N} scored PT calls; n per horizon in labels)",
                 fontsize=12)
    fig.tight_layout(rect=(0, 0.05, 1, 0.94))
    _footer(fig, asof)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def chart_ratings(rtab, out: Path, asof):
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    order = ["Bull", "Neutral", "Bear"]
    fig, ax = plt.subplots(figsize=(8, 4.5))
    x = np.arange(len(order))
    for off, h, col in [(-0.2, "3m", "#93c5fd"), (0.2, "6m", "#2563eb")]:
        s = rtab[rtab["horizon"] == h].set_index("group").reindex(order)
        ax.bar(x + off, s["median_excess"] * 100, 0.4, color=col, label=f"{h} median excess")
        ax.plot(x + off, s["median_realized"] * 100, "o", color="#d97706",
                label="Median raw return (dot over each bar)" if h == "3m" else None)
        for xi, v, n in zip(x + off, s["median_excess"] * 100, s["calls"]):
            if not pd.isna(v):
                ax.annotate(f"n={int(n)}", (xi, v), ha="center",
                            va="bottom" if v >= 0 else "top", fontsize=7)
    ax.axhline(0, color="#333", lw=0.6)
    ax.set_xticks(x)
    ax.set_xticklabels(["Bull (Buy/OW/OP)", "Neutral (Hold/EW/MP)", "Bear (Sell/UW/UP)"])
    ax.set_ylabel("%")
    ax.legend(fontsize=8)
    ax.set_title("Return after the report, by rating (excess = vs local index)", fontsize=11)
    fig.tight_layout(rect=(0, 0.09, 1, 1))
    _footer(fig, asof)
    fig.savefig(out, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def pct(v, signed=True):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    return f"{v*100:+.1f}%" if signed else f"{v*100:.0f}%"


def md_table(t: pd.DataFrame, group_label: str) -> str:
    head = (f"| {group_label} | Horizon | Calls | With PT | Median implied upside | Median realized | "
            "Median excess vs index | Direction hit | Touched PT | On pace | IC (realized) | IC (excess) |\n"
            "|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|---:|\n")
    lines = []
    for r in t.itertuples():
        ic = lambda v: "–" if math.isnan(v) else f"{v:+.2f}"  # noqa: E731
        lines.append(f"| {r.group} | {r.horizon} | {r.calls} | {r.with_pt} | {pct(r.median_implied)} | "
                     f"{pct(r.median_realized)} | {pct(r.median_excess)} | "
                     f"{pct(r.direction_hit, False)} | {pct(r.touched, False)} | "
                     f"{pct(r.on_pace, False)} | {ic(r.ic_realized)} | {ic(r.ic_excess)} |")
    return head + "\n".join(lines) + "\n"


def write_report(res, log, asof, out_dir: Path):
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "charts").mkdir(exist_ok=True)
    tag = asof.isoformat()
    res.to_csv(out_dir / f"pt_accuracy_calls_{tag}.csv", index=False)

    overall = table(res, None)
    brokers = table(res, "broker", MIN_BROKER_N)
    ratings = table(res, "rating_bucket")
    markets = table(res, "market", MIN_BROKER_N)
    chart_calibration(res, out_dir / "charts" / f"pt_calibration_{tag}.png", tag)
    chart_brokers(brokers, out_dir / "charts" / f"pt_brokers_{tag}.png", tag)
    chart_ratings(ratings, out_dir / "charts" / f"pt_ratings_{tag}.png", tag)

    o = overall.set_index("horizon")
    r = ratings.set_index(["horizon", "group"])

    def spread(h):
        try:
            return r.loc[(h, "Bull"), "median_excess"] - r.loc[(h, "Bear"), "median_excess"]
        except KeyError:
            return float("nan")

    first, last = res["report_date"].min(), res["report_date"].max()
    pt_app = "http://xs-macbook-air.local:5001/pt"
    yahoo = "https://finance.yahoo.com/quote/%5EGSPC/history/"
    md = [f"# Sell-side Price Target Accuracy — 3 & 6 Month Test ({tag})\n",
          f"*Generated by `scripts/pt_accuracy.py` · prices through {tag} · "
          f"calls dated {first} → {last}.*\n",
          "## What this measures\n",
          f"Every broker call in the [price-target library]({pt_app}) is scored against the "
          f"stock's actual close 91 and 182 calendar days after the report, using split-adjusted "
          f"daily closes from [Yahoo Finance]({yahoo}). Price targets are 12-month calls, so a "
          f"3- or 6-month check cannot say whether a target was \"hit\"; it asks whether the stock "
          f"is **on pace** (covered at least 91/365 or 182/365 of the gap to the target), whether "
          f"it moved in the **direction** the target implied, whether it **touched** the target "
          f"early, and — most importantly — whether **bigger implied upsides were followed by "
          f"bigger returns** (the information coefficient, IC: the rank correlation of implied "
          f"upside with realized or index-relative return; 0 = targets carried no information, "
          f"positive = higher targets preceded higher returns).\n",
          "## Headline\n"]
    for h in HORIZONS:
        if h not in o.index:
            continue
        x = o.loc[h]
        md.append(f"- **{h}** ({int(x.with_pt)} PT calls, {int(x.calls)} incl. rating-only): "
                  f"median implied upside {pct(x.median_implied)} vs median realized "
                  f"{pct(x.median_realized)} (excess vs local index {pct(x.median_excess)}); "
                  f"direction right {pct(x.direction_hit, False)}, on pace "
                  f"{pct(x.on_pace, False)}, touched PT {pct(x.touched, False)}; "
                  f"IC {x.ic_realized:+.2f} raw / {x.ic_excess:+.2f} excess; "
                  f"Bull-minus-Bear median excess {pct(spread(h))}.")
    md.append(f"\nPer-call results: [`pt_accuracy_calls_{tag}.csv`](pt_accuracy_calls_{tag}.csv).\n")
    md += ["## Calibration — do bigger upsides deliver?\n",
           f"![Calibration](charts/pt_calibration_{tag}.png)\n",
           "Bars are what the stocks actually did; the orange line is what they *should* have done "
           "by now if the target path were linear; the grey line is the full 12-month target gap. "
           "Bars rising left-to-right = targets carry information; orange far above the bars = "
           "targets are systematically too high.\n",
           "## Overall\n", md_table(overall, "Universe"),
           "## By rating\n", f"![Ratings](charts/pt_ratings_{tag}.png)\n",
           md_table(ratings, "Rating"),
           f"## By broker (≥{MIN_BROKER_N} calls per horizon)\n",
           f"![Brokers](charts/pt_brokers_{tag}.png)\n", md_table(brokers, "Broker"),
           f"## By market (≥{MIN_BROKER_N} calls)\n", md_table(markets, "Market"),
           "## Data cleaning\n", "| Step | Rows |\n|---|---:|\n"]
    md += [f"| {k} | {v} |" for k, v in log]
    md += ["\n## Caveats\n",
           "- **Short window.** Targets are 12-month calls; 3/6 months is an interim read. The "
           "6-month sample is mostly reports from Mar–May 2026.\n",
           "- **Clustered dates.** Most calls fall in a few spring-2026 months, so a single "
           "market regime (and the 2026 memory/semis rally) drives much of the result. Calls on "
           "the same stock are correlated, so the effective sample is smaller than the row count.\n",
           "- **Library coverage ≠ the broker's full book.** Only calls that reached the zsxq "
           "library are scored, so a broker's ranking reflects the reports collected, not all its "
           "coverage.\n",
           "- **Extraction errors.** Rows with currency mismatches, implausible upsides, or a "
           "report-date price that disagrees with Yahoo by >25% are excluded (see table above); "
           "some mis-tagged rows may still slip through.\n",
           "- **Price return only.** Dividends are excluded on both the stock and index side, "
           "matching how targets are quoted.\n"]
    path = out_dir / f"PT_Accuracy_3m_6m_{tag}.md"
    path.write_text("\n".join(md), encoding="utf-8")
    return path, overall, brokers, ratings


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--asof", default=None, help="Score through this date (default: today)")
    ap.add_argument("--out-dir", default=str(ROOT / "reports" / "pt_accuracy"))
    ap.add_argument("--refresh-prices", action="store_true")
    a = ap.parse_args()
    asof = date.fromisoformat(a.asof) if a.asof else date.today()
    res, log = build(asof, a.refresh_prices)
    if res.empty:
        print("No calls old enough to score.", file=sys.stderr)
        return 1
    path, overall, brokers, ratings = write_report(res, log, asof, Path(a.out_dir))
    pd.set_option("display.width", 200)
    print("\n".join(f"{k}: {v}" for k, v in log))
    print(overall.round(3).to_string())
    print(ratings.round(3).to_string())
    print(brokers.round(3).to_string())
    print(f"\nReport: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
