#!/usr/bin/env python3
"""Price targets vs actual price moves for ONE stock.

Two layers of analyst calls:

1. **PDF-verified** calls (``--verified`` JSON): every PT string-matched in
   the broker's own PDF from the zsxq library. Schema per row::

     {"date": "2026-03-05", "broker": "Bernstein", "rating": "Outperform",
      "pt": 525, "prior_pt": 475, "ccy": "USD", "file_id": 1844…,
      "pdf_name": "…pdf", "pdf_url": "http://…/zsxq/pdf/<id>/<name>"}

2. **yfinance history** (``Ticker.upgrades_downgrades``): free, broker-level
   PT changes back to ~2012 for US large caps. Not split-adjusted at the
   source — this script divides every PT set before a split by the split
   ratio. Incomplete (misses some notes, sometimes posts days late), so the
   report states how often it agrees with the PDF layer.

Each call is scored with the same rules as ``scripts/pt_accuracy.py``:
P0 = last close strictly BEFORE the call date (notes come out pre-market),
then the close 91 / 182 / 365 calendar days later, the excess return vs
S&P 500 and the PHLX Semiconductor index, whether the price touched the PT
within 365 days (and how many days it took), and whether the stock was on
pace. Also a time view: the median of the latest PT per broker (calls in
the trailing 180 days) vs the price, and vs the price one year later.

Outputs into ``--out-dir`` (default reports/pt_accuracy/):
  <Slug>_PT_vs_Price_<asof>.md, <Slug>_pt_calls_scored_<asof>.csv,
  charts/<slug>_*.png

Usage:
  /opt/anaconda3/bin/python3 scripts/pt_ticker_report.py AVGO \\
      --name Broadcom --slug Broadcom_NASDAQ_AVGO \\
      --verified reports/pt_accuracy/Broadcom_NASDAQ_AVGO_verified_pt_calls.json
"""
from __future__ import annotations

import argparse
import json
import math
import re
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import pt_accuracy as pa  # noqa: E402

HORIZONS = {"3m": 91, "6m": 182, "12m": 365}
# Sector benchmark for excess returns: semis default (AVGO); pass --sector-bench / --sector-label
# for other industries (e.g. ^XBI or XLV for healthcare names).
SECTOR = {"sym": "^SOX", "label": "PHLX Semiconductor index", "short": "SOX"}
BENCHES = {"S&P 500": "^GSPC", "sector": SECTOR["sym"]}


def set_sector(sym: str, label: str, short: str | None = None) -> None:
    SECTOR.update(sym=sym, label=label, short=short or sym.lstrip("^"))
    BENCHES["sector"] = sym
# yfinance firm name → name used in the PDF layer / stock_price_target.db
FIRM_ALIASES = {"JP Morgan": "J.P. Morgan", "Citigroup": "Citi", "B of A Securities": "BofA",
                "BofA Securities": "BofA", "Bank of America": "BofA"}


# ---------------------------------------------------------------------------
# Data
# ---------------------------------------------------------------------------

def load_prices(ticker: str, start: str, end: str):
    import yfinance as yf
    syms = [ticker, *BENCHES.values()]
    df = yf.download(syms, start=start, end=end, auto_adjust=False, actions=True,
                     progress=False, group_by="column")
    out = {}
    for s in syms:
        c = df["Close"][s].dropna()
        c.index = c.index.tz_localize(None)
        out[s] = c
    spl = yf.Ticker(ticker).splits
    spl.index = spl.index.tz_localize(None)
    return out, spl[spl > 0]


def load_yf_calls(ticker: str, splits: pd.Series) -> pd.DataFrame:
    import yfinance as yf
    d = yf.Ticker(ticker).upgrades_downgrades.reset_index()
    d = d[d["currentPriceTarget"].fillna(0) > 0].copy()
    d["date"] = pd.to_datetime(d["GradeDate"]).dt.tz_localize(None).dt.normalize()
    d["broker"] = d["Firm"].replace(FIRM_ALIASES)
    d["split_factor"] = d["date"].map(lambda x: pa.split_factor_after(splits, x))
    d["pt"] = d["currentPriceTarget"] / d["split_factor"]
    d["prior_pt"] = (d["priorPriceTarget"].where(d["priorPriceTarget"] > 0) / d["split_factor"])
    d["rating"] = d["ToGrade"]
    d["layer"] = "yfinance"
    return d[["date", "broker", "rating", "pt", "prior_pt", "split_factor", "layer"]]


def load_verified(path: Path) -> pd.DataFrame:
    v = pd.DataFrame(json.loads(path.read_text()))
    v["date"] = pd.to_datetime(v["date"])
    v["layer"] = "PDF-verified"
    v["split_factor"] = 1.0
    return v


def cross_check(ver: pd.DataFrame, yfc: pd.DataFrame, window: int = 21) -> pd.DataFrame:
    """For each PDF call: did yfinance record the same broker+PT within ±window days?"""
    rows = []
    for r in ver.itertuples():
        cand = yfc[(yfc["broker"] == r.broker) & ((yfc["date"] - r.date).abs().dt.days <= window)]
        same = cand[(cand["pt"] - r.pt).abs() < 0.51]
        status = ("match" if len(same) else "different PT" if len(cand) else "not in yfinance")
        lag = int((same["date"].iloc[0] - r.date).days) if len(same) else None
        rows.append({"date": r.date.date().isoformat(), "broker": r.broker, "pdf_pt": r.pt,
                     "yf_pt": (", ".join(f"{x:g}" for x in cand["pt"])) or "–",
                     "status": status, "lag_days": lag})
    return pd.DataFrame(rows)


def merge_calls(yfc: pd.DataFrame, ver: pd.DataFrame, window: int = 21) -> pd.DataFrame:
    """Scored universe: every call once. A PDF call that yfinance also carries (same broker,
    PT within $0.51, ±window days) replaces that yfinance row, so it is still counted once
    but is drawn as a PDF diamond that links to its note."""
    drop, ver = set(), ver.copy()
    if "prior_pt" not in ver:
        ver["prior_pt"] = np.nan
    for i, r in ver.iterrows():
        same = yfc[(yfc["broker"] == r["broker"]) & ((yfc["date"] - r["date"]).abs().dt.days <= window)
                   & ((yfc["pt"] - r["pt"]).abs() < 0.51) & ~yfc.index.isin(drop)]
        if len(same):
            j = (same["date"] - r["date"]).abs().idxmin()
            drop.add(j)
            # keep Yahoo's prior target when the PDF row has none, so raise/cut counts don't change
            if pd.isna(r["prior_pt"]) and "prior_pt" in yfc and pd.notna(yfc.at[j, "prior_pt"]):
                ver.at[i, "prior_pt"] = yfc.at[j, "prior_pt"]
    return pd.concat([yfc.drop(index=list(drop)), ver], ignore_index=True).sort_values("date")


# ---------------------------------------------------------------------------
# Scoring
# ---------------------------------------------------------------------------

def prev_close(px: pd.Series, d: pd.Timestamp):
    sub = px.loc[: d - pd.Timedelta(days=1)]
    return None if sub.empty or (d - sub.index[-1]).days > 7 else float(sub.iloc[-1])


DROPPED: list[dict] = []


def score(calls: pd.DataFrame, px: pd.Series, benches: dict) -> pd.DataFrame:
    last = px.index.max()
    out = []
    for r in calls.itertuples():
        p0 = prev_close(px, r.date)
        if p0 is None:
            continue
        u = r.pt / p0 - 1
        if not (pa.UPSIDE_BOUNDS[0] < u < pa.UPSIDE_BOUNDS[1]):
            # e.g. a pre-split PT that yfinance posted after the split date
            DROPPED.append({"date": r.date.date().isoformat(), "broker": r.broker, "pt": r.pt,
                            "p0": p0, "implied": u, "layer": r.layer})
            continue
        row = {"date": r.date.date().isoformat(), "broker": r.broker, "rating": r.rating,
               "pt": round(r.pt, 2), "prior_pt": None if pd.isna(r.prior_pt) else round(r.prior_pt, 2),
               "layer": r.layer, "p0": round(p0, 2), "implied": u,
               "file_id": getattr(r, "file_id", None), "pdf_url": getattr(r, "pdf_url", None)}
        win = px.loc[(px.index >= r.date) & (px.index <= r.date + pd.Timedelta(days=365))]
        hit = win[win >= r.pt] if u >= 0 else win[win <= r.pt]
        full = last >= r.date + pd.Timedelta(days=365)
        # Stats use only calls whose full 12-month window has elapsed (no early-touch bias).
        row["touched_12m"] = float(bool(len(hit))) if full else np.nan
        row["days_to_touch"] = int((hit.index[0] - r.date).days) if len(hit) else None
        row["window_complete"] = full
        for h, days in HORIZONS.items():
            dh = r.date + pd.Timedelta(days=days)
            if last < dh:
                row[f"ret_{h}"] = row[f"xs_sec_{h}"] = row[f"xs_spx_{h}"] = np.nan
                continue
            ph = pa.close_on_or_before(px, dh)
            ret = ph / p0 - 1
            row[f"ret_{h}"] = ret
            for lbl, key in (("sector", "sec"), ("S&P 500", "spx")):
                b = benches[BENCHES[lbl]]
                b0, bh = prev_close(b, r.date), pa.close_on_or_before(b, dh)
                row[f"xs_{key}_{h}"] = ret - (bh / b0 - 1) if b0 and bh else np.nan
            if h == "12m":
                row["price_12m"] = round(ph, 2)
                row["pt_error_12m"] = ph / r.pt - 1
        row["vs_pt_today"] = float(px.iloc[-1]) / r.pt - 1
        out.append(row)
    return pd.DataFrame(out)


def summarize(s: pd.DataFrame, label: str) -> dict:
    d = {"group": label, "calls": len(s), "median_implied": s["implied"].median()}
    for h in HORIZONS:
        k = s[f"ret_{h}"].notna()
        d[f"n_{h}"] = int(k.sum())
        d[f"ret_{h}"] = s.loc[k, f"ret_{h}"].median()
        d[f"xs_sec_{h}"] = s.loc[k, f"xs_sec_{h}"].median()
        d[f"dir_{h}"] = (np.sign(s.loc[k, f"ret_{h}"]) == np.sign(s.loc[k, "implied"])).mean() if k.any() else np.nan
        d[f"pace_{h}"] = (s.loc[k, f"ret_{h}"] >= s.loc[k, "implied"] * HORIZONS[h] / 365).mean() if k.any() else np.nan
    t = s["touched_12m"].dropna()
    d["touched_12m"] = t.astype(float).mean() if len(t) else np.nan
    d["n_touch"] = len(t)
    d["ic_12m"] = pa.spearman(s["implied"], s["ret_12m"])
    # Trend-removed views: vs the sector index, and calls compared only with calls from the same quarter.
    d["ic_xs_12m"] = pa.spearman(s["implied"], s["xs_sec_12m"])
    k12 = s["ret_12m"].notna()
    d["pos_12m"] = (s.loc[k12, "ret_12m"] > 0).mean() if k12.any() else np.nan
    d["beat_12m"] = (s.loc[k12, "ret_12m"] >= s.loc[k12, "implied"]).mean() if k12.any() else np.nan
    d["beat_sec_12m"] = (s.loc[k12, "xs_sec_12m"] > 0).mean() if k12.any() else np.nan
    d.update(within_period_ic(s))
    d["median_pt_error_12m"] = s["pt_error_12m"].median() if "pt_error_12m" in s else np.nan
    return d


def within_period_ic(s: pd.DataFrame, ycol: str = "ret_12m", min_n: int = 4) -> dict:
    """Rank correlation of implied upside vs 12m return among calls made in the SAME quarter.

    Every call in a quarter faced the same market, so a steady uptrend (or crash) cancels out:
    this asks only "did the brokers with more upside beat the brokers with less, at the same time?".
    Returns the median over quarters with >= min_n completed calls, the share of those quarters
    where it was positive, and how many quarters qualified.
    """
    k = s[s[ycol].notna()]
    ics = []
    for _, g in k.groupby(pd.to_datetime(k["date"]).dt.to_period("Q")):
        if len(g) >= min_n:
            v = pa.spearman(g["implied"], g[ycol]) if len(g) >= 5 else float(g["implied"].rank().corr(g[ycol].rank()))
            if not math.isnan(v):
                ics.append(v)
    a = np.array(ics)
    return {"wq_ic_12m": float(np.median(a)) if len(a) else np.nan,
            "wq_pos": float((a > 0).mean()) if len(a) else np.nan, "wq_n": len(a)}


def period_label(dates, freq: str) -> pd.Series:
    """'2025 H2' for freq='H', '2026 Q3' for freq='Q'."""
    d = pd.Series(pd.to_datetime(dates))
    if freq == "H":
        return d.dt.year.astype(str) + " H" + np.where(d.dt.month <= 6, "1", "2")
    return d.dt.year.astype(str) + " Q" + d.dt.quarter.astype(str)


def period_moves(px: pd.Series, freq: str) -> dict:
    """Stock price change within each period: last close of the period vs last close of the prior one."""
    last = px.groupby(period_label(px.index, freq).values).last()
    first = px.groupby(period_label(px.index, freq).values).first()
    base = last.shift(1).fillna(first)
    return (last / base - 1).to_dict()


def cohort_table(sc: pd.DataFrame, px: pd.Series, since: pd.Timestamp) -> list[dict]:
    """Half-year cohorts: what the targets implied vs what happened, and where the stock is now."""
    s = sc[pd.to_datetime(sc["date"]) >= since].copy()
    s["period"] = period_label(s["date"], "H").values
    move = period_moves(px, "H")
    rows = []
    for p, g in s.groupby("period"):
        full = g[g["ret_12m"].notna()]
        rows.append({"period": p, "calls": len(g), "stock_move": move.get(p, np.nan),
                     "median_implied": g["implied"].median(), "n_12m": len(full),
                     "ret_12m": full["ret_12m"].median() if len(full) else np.nan,
                     "touched_12m": full["touched_12m"].mean() if len(full) else np.nan,
                     "vs_pt_today": g["vs_pt_today"].median()})
    return rows


def revisions(sc: pd.DataFrame, px: pd.Series, since: pd.Timestamp, tol: float = 0.005) -> list[dict]:
    """Per quarter: how many calls raised / cut / kept the broker's prior target, next to the stock's move."""
    s = sc[(pd.to_datetime(sc["date"]) >= since) & sc["prior_pt"].notna()].copy()
    s["chg"] = s["pt"] / s["prior_pt"] - 1
    s["period"] = period_label(s["date"], "Q").values
    move = period_moves(px, "Q")
    rows = []
    for p, g in s.groupby("period"):
        up, dn = g[g["chg"] > tol], g[g["chg"] < -tol]
        big = dn.loc[dn["chg"].idxmin()] if len(dn) else None
        rows.append({"period": p, "raises": len(up), "cuts": len(dn), "unchanged": len(g) - len(up) - len(dn),
                     "median_raise": up["chg"].median() if len(up) else np.nan,
                     "median_cut": dn["chg"].median() if len(dn) else np.nan,
                     "stock_move": move.get(p, np.nan),
                     "largest_cut": (f"{big['broker']} ${big['prior_pt']:g}→${big['pt']:g}"
                                     if big is not None else "")})
    return rows


def since_peak(sc: pd.DataFrame, px: pd.Series, lookback_days: int = 365, tol: float = 0.005) -> dict:
    """Target raises vs cuts since the stock's high of the last `lookback_days`."""
    w = px.loc[px.index.max() - pd.Timedelta(days=lookback_days):]
    peak_d = w.idxmax()
    s = sc[(pd.to_datetime(sc["date"]) > peak_d) & sc["prior_pt"].notna()]
    chg = s["pt"] / s["prior_pt"] - 1
    return {"peak_date": peak_d.date().isoformat(), "peak": float(w.max()),
            "drawdown": float(px.iloc[-1] / w.max() - 1),
            "raises": int((chg > tol).sum()), "cuts": int((chg < -tol).sum()),
            "unchanged": int(((chg >= -tol) & (chg <= tol)).sum())}


def _ret_between(px: pd.Series, t: pd.Timestamp, a: int, b: int) -> float:
    """Close on/before t+b vs close on/before t+a (days)."""
    p0, p1 = px.loc[: t + pd.Timedelta(days=a)], px.loc[: t + pd.Timedelta(days=b)]
    return float(p1.iloc[-1] / p0.iloc[-1] - 1) if len(p0) and len(p1) else np.nan


def follow_stats(sc: pd.DataFrame, px: pd.Series, tol: float = 0.005) -> dict:
    """Do target changes follow the stock's past move, and do they predict its next move?"""
    s = sc[sc["prior_pt"].notna()].copy()
    s["chg"] = s["pt"] / s["prior_pt"] - 1
    d = pd.to_datetime(s["date"])
    last = px.index.max()
    s["before60"] = [_ret_between(px, t, -60, -1) for t in d]
    s["after90"] = [_ret_between(px, t, -1, 90) if t + pd.Timedelta(days=90) <= last else np.nan for t in d]
    s["dir"] = np.select([s["chg"] > tol, s["chg"] < -tol], ["raise", "cut"], "held")
    rows = []
    for lbl, m in (("Stock up over the prior 60 days", s["before60"] >= 0),
                   ("Stock down over the prior 60 days", s["before60"] < 0)):
        g = s[m]
        rows.append({"group": lbl, "calls": len(g),
                     "raise": (g["dir"] == "raise").mean(), "cut": (g["dir"] == "cut").mean(),
                     "held": (g["dir"] == "held").mean(),
                     "median_raise": g.loc[g["dir"] == "raise", "chg"].median(),
                     "median_cut": g.loc[g["dir"] == "cut", "chg"].median()})
    k = s["after90"].notna()
    # Quarter level: share of raises vs cuts against the same and the next quarter's stock move.
    rev = pd.DataFrame(revisions(sc, px, pd.Timestamp(d.min().year, 1, 1), tol))
    rev = rev[(rev["raises"] + rev["cuts"]) >= 3].copy()
    rev["net"] = (rev["raises"] - rev["cuts"]) / (rev["raises"] + rev["cuts"])
    moves = period_moves(px, "Q")
    nxt = lambda p: moves.get(f"{(pd.Period(p.replace(' ', ''), 'Q') + 1).year} "
                              f"Q{(pd.Period(p.replace(' ', ''), 'Q') + 1).quarter}", np.nan)
    rev["next_move"] = [nxt(p) for p in rev["period"]]
    kq = rev["next_move"].notna()
    return {"n": len(s), "since": d.min().date().isoformat(),
            "ic_before60": pa.spearman(s["chg"], s["before60"]),
            "ic_after90": pa.spearman(s.loc[k, "chg"], s.loc[k, "after90"]), "n_after90": int(k.sum()),
            "n_quarters": len(rev), "ic_q_same": pa.spearman(rev["net"], rev["stock_move"]),
            "ic_q_next": pa.spearman(rev.loc[kq, "net"], rev.loc[kq, "next_move"]), "rows": rows}


RATING_LABELS = {"Bull": "Buy / Outperform / Overweight", "Neutral": "Hold / Neutral / Equal-weight",
                 "Bear": "Sell / Underweight"}


def above_price_stats(sc: pd.DataFrame) -> dict:
    """How often the target sits above the close before the call, by rating, and what happened
    after the rare targets set below the price."""
    b = sc["rating"].map(lambda r: pa.rating_bucket(r) if isinstance(r, str) else None).fillna("Unknown")
    rows = []
    for key, lbl in RATING_LABELS.items():
        g = sc[b == key]
        rows.append({"group": lbl, "calls": len(g), "share": len(g) / len(sc) if len(sc) else np.nan,
                     "above": (g["implied"] > 0).mean() if len(g) else np.nan,
                     "median_implied": g["implied"].median() if len(g) else np.nan})
    if (b == "Unknown").any():
        g = sc[b == "Unknown"]
        rows.append({"group": "Unrecognised rating", "calls": len(g), "share": len(g) / len(sc),
                     "above": (g["implied"] > 0).mean(), "median_implied": g["implied"].median()})
    below = sc[sc["implied"] < 0].copy()
    below["bucket"] = b[below.index]
    done = below[below["ret_12m"].notna()]
    q = sc["implied"].quantile([0.25, 0.5, 0.75])
    return {"n": len(sc), "above": float((sc["implied"] > 0).mean()), "n_below": len(below),
            "below_neutral": int((below["bucket"] == "Neutral").sum()),
            "below_done": len(done), "below_done_rose": float((done["ret_12m"] > 0).mean()) if len(done) else np.nan,
            "below_done_median": float(done["ret_12m"].median()) if len(done) else np.nan,
            "below_open": below[below["ret_12m"].isna()][["date", "broker", "rating", "pt", "p0", "vs_pt_today"]]
                          .to_dict("records"),
            "q25": float(q.loc[0.25]), "q50": float(q.loc[0.5]), "q75": float(q.loc[0.75]), "rows": rows}


def consensus_series(calls: pd.DataFrame, px: pd.Series, lookback: int = 180) -> pd.DataFrame:
    """Monthly: median of each broker's latest PT issued in the trailing window."""
    months = pd.date_range(calls["date"].min() + pd.Timedelta(days=lookback), px.index.max(), freq="ME")
    rows = []
    for m in months:
        w = calls[(calls["date"] <= m) & (calls["date"] > m - pd.Timedelta(days=lookback))]
        if w["broker"].nunique() < 3:
            continue
        latest = w.sort_values("date").groupby("broker")["pt"].last()
        p = pa.close_on_or_before(px, m, 10)
        fut = m + pd.Timedelta(days=365)
        p12 = pa.close_on_or_before(px, fut, 10) if px.index.max() >= fut else np.nan
        rows.append({"month": m, "consensus_pt": latest.median(), "brokers": len(latest),
                     "price": p, "price_12m_later": p12})
    return pd.DataFrame(rows)


# ---------------------------------------------------------------------------
# Charts
# ---------------------------------------------------------------------------

def _plt():
    import matplotlib
    matplotlib.use("Agg")
    import matplotlib.pyplot as plt
    return plt


def footer(fig, text):
    import textwrap
    fig.text(0.01, 0.01, "\n".join(textwrap.wrap(text, int(fig.get_figwidth() * 19))),
             fontsize=7, color="#555", va="bottom")


# Broker colours avoid the blue (consensus) and green (price 12 months later) used by the lines.
BROKER_PALETTE = ["#f97316", "#dc2626", "#a855f7", "#06b6d4", "#eab308", "#ec4899", "#84cc16",
                  "#a16207", "#6366f1"]
OTHER_BROKER_COLOR = "#9ca3af"


def broker_colors(sc: pd.DataFrame, ver: pd.DataFrame, n: int = len(BROKER_PALETTE)) -> dict:
    """One colour per broker: every PDF-verified broker first, then the busiest Yahoo brokers.
    Brokers beyond the palette are grouped as 'Other brokers' (grey)."""
    counts = sc["broker"].value_counts()
    pdf = sorted(set(ver["broker"]), key=lambda b: (-counts.get(b, 0), b))
    rest = [b for b in counts.index if b not in pdf]
    return {b: BROKER_PALETTE[i] for i, b in enumerate((pdf + rest)[:n])}


def chart_history(px, sc, cons, ticker, name, src, out, colors=None):
    plt = _plt()
    from matplotlib.lines import Line2D
    colors = colors or {}
    # x-axis starts where price, calls AND the consensus line all exist (intersection).
    # Intentional exception: it runs to today although the "price 12 months later" line
    # necessarily stops a year earlier — the latest targets are the point of the chart.
    first = max(px.index.min(), pd.Timestamp(sc["date"].min()), cons["month"].min())
    pxw = px.loc[first:]
    sc = sc[pd.to_datetime(sc["date"]) >= first]
    fig, ax = plt.subplots(figsize=(12, 5.6))
    ax.plot(pxw.index, pxw.values, color="#111827", lw=1.2, label=f"{ticker} close (split-adjusted)")
    # Colour = broker (grey = other brokers); shape = source (circle Yahoo, diamond broker PDF).
    col = sc["broker"].map(colors).fillna(OTHER_BROKER_COLOR)
    for layer, mk, size, alpha, z in (("yfinance", "o", 10, 0.65, 2), ("PDF-verified", "D", 26, 0.95, 3)):
        m = sc["layer"] == layer
        ax.scatter(pd.to_datetime(sc.loc[m, "date"]), sc.loc[m, "pt"], s=size, marker=mk, c=col[m],
                   alpha=alpha, edgecolor="white" if mk == "D" else "none", lw=0.5, zorder=z)
    ax.plot(cons["month"], cons["consensus_pt"], color="#2563eb", lw=1.6,
            label="Consensus PT (median of each broker's latest, trailing 180d)")
    shifted = cons.dropna(subset=["price_12m_later"])
    ax.plot(shifted["month"], shifted["price_12m_later"], color="#059669", lw=1.2, ls="--",
            label="Actual price 12 months later (plotted at the PT date)")
    ax.set_yscale("log")
    ax.set_xlim(first, px.index.max())
    ax.set_ylabel("US$ (log scale)")
    keys = [Line2D([], [], ls="", marker="o", ms=4, color="#6b7280", label="Broker PT, Yahoo history"),
            Line2D([], [], ls="", marker="D", ms=5, color="#6b7280", label="Broker PT, verified in broker PDF")]
    h, _ = ax.get_legend_handles_labels()
    leg = ax.legend(handles=h + keys, fontsize=8, loc="upper left")
    ax.add_artist(leg)
    bro = [Line2D([], [], ls="", marker="o", ms=5, color=c, label=b) for b, c in colors.items()]
    bro.append(Line2D([], [], ls="", marker="o", ms=5, color=OTHER_BROKER_COLOR, label="Other brokers"))
    ax.legend(handles=bro, fontsize=7, loc="lower right", ncol=2, title="Broker", title_fontsize=7)
    ax.set_title(f"{name} ({ticker}): analyst price targets vs the actual share price", fontsize=12)
    ax.grid(alpha=0.25)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    footer(fig, src)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def chart_scatter(sc, ticker, src, out):
    plt = _plt()
    s = sc.dropna(subset=["ret_12m"])
    fig, ax = plt.subplots(figsize=(7.5, 6.2))
    yrs = pd.to_datetime(s["date"]).dt.year
    sct = ax.scatter(s["implied"] * 100, s["ret_12m"] * 100, c=yrs, cmap="viridis", s=14, alpha=0.75)
    lim = [min(-60, s["implied"].min() * 100), max(s["ret_12m"].max(), s["implied"].max()) * 100 + 10]
    ax.plot(lim, lim, color="#d97706", ls="--", lw=1, label="Return = implied upside (perfect PT)")
    ax.axhline(0, color="#333", lw=0.5)
    ax.axvline(0, color="#333", lw=0.5)
    ax.set_xlabel("Implied upside to PT at call date (%)")
    ax.set_ylabel("Actual 12-month price return (%)")
    ax.legend(fontsize=8, loc="upper left")
    fig.colorbar(sct, ax=ax, label="Year of call")
    ax.set_title(f"{ticker}: implied upside vs what happened ({len(s)} calls with 12m history)", fontsize=11)
    fig.tight_layout(rect=(0, 0.07, 1, 1))
    footer(fig, src)
    fig.savefig(out, dpi=150)
    plt.close(fig)


def chart_verified(px, v, ticker, src, out, colors=None):
    plt = _plt()
    colors = colors or {}
    start = pd.Timestamp(v["date"].min()) - pd.Timedelta(days=20)
    pxw = px.loc[start:]
    fig, ax = plt.subplots(figsize=(12, 5.4))
    ax.plot(pxw.index, pxw.values, color="#111827", lw=1.3, label=f"{ticker} close")
    pal = ["#2563eb", "#d97706", "#059669", "#dc2626", "#7c3aed", "#0891b2", "#db2777"]
    for i, (b, g) in enumerate(v.sort_values("date").groupby("broker", sort=False)):
        d = pd.to_datetime(g["date"])
        c = colors.get(b, pal[i % len(pal)])
        ax.step(list(d) + [px.index.max()], list(g["pt"]) + [g["pt"].iloc[-1]], where="post",
                color=c, lw=1.4, label=f"{b} (latest ${g['pt'].iloc[-1]:g})")
        ax.scatter(d, g["pt"], color=c, s=22, marker="D", zorder=3)
    ax.set_xlim(start, px.index.max())
    ax.set_ylabel("US$")
    ax.grid(alpha=0.25)
    ax.legend(fontsize=8, loc="upper left", ncol=2)
    ax.set_title(f"{ticker}: PDF-verified broker targets vs price", fontsize=12)
    fig.tight_layout(rect=(0, 0.06, 1, 1))
    footer(fig, src)
    fig.savefig(out, dpi=150)
    plt.close(fig)


# ---------------------------------------------------------------------------
# Report
# ---------------------------------------------------------------------------

def pct(v, signed=True):
    if v is None or (isinstance(v, float) and math.isnan(v)):
        return "–"
    return f"{v*100:+.1f}%" if signed else f"{v*100:.0f}%"


def _src_link(it: dict) -> str:
    """Citation link, prefixed with the source kind (broker note / company filing / earnings call / news / Yahoo)."""
    from pt_context import KINDS, item_kind
    return f"{KINDS[item_kind(it)]}: [{it['label']}]({it.get('pdf_url') or it.get('url')})"


def tag_kinds(ev: dict | None) -> dict | None:
    """Fill ``kind`` on every cited item so the HTML can label it (explicit ``kind`` wins)."""
    from pt_context import item_kind
    if not ev:
        return ev
    items = [it for e in ev.get("events", []) for it in e.get("items", [])]
    items += (ev.get("before_peak") or {}).get("items", [])
    items += [x for r in (ev.get("framing") or {}).get("rows", []) for c in r.get("cells", []) for x in c.get("sources", [])]
    for it in items:
        it["kind"] = item_kind(it)
    return ev


def kinds_used(ev: dict) -> list[str]:
    from pt_context import KINDS
    seen = {it["kind"] for e in ev["events"] for it in e["items"]} | {it["kind"] for it in (ev.get("before_peak") or {}).get("items", [])}
    return [KINDS[k] for k in KINDS if k in seen]


def events_md(ev: dict | None) -> list[str]:
    """Curated 'why the stock moved' timeline: each item cites the broker PDF it came from."""
    if not ev:
        return []
    pk = ev.get("peak") or {}
    out = [f"## {ev['title']}\n"]
    if pk:
        out.append(f"High: ${pk['price']:,.2f} on {pk['date']}. Each point below paraphrases the cited source "
                   f"({', '.join(kinds_used(ev)).lower()}); the numbers appear in that source.\n")
    if ev.get("note"):
        out.append(f"*{ev['note']}*\n")
    for e in ev["events"]:
        head = f"**{e['date']} — {e['title']}**" + (f" ({e['price_note']})" if e.get("price_note") else "")
        out.append(head + "\n")
        out += [f"- {it['text']} ({_src_link(it)})" for it in e["items"]]
        out.append("")
    bp = ev.get("before_peak")
    if bp:
        out += [f"### {bp.get('title', 'Were these risks visible before the high?')}\n", bp["summary"] + "\n",
                *[f"- {it['text']} ({_src_link(it)})" for it in bp["items"]], ""]
    out += framing_md(ev.get("framing"))
    return out


STANCE_LABEL = {"absent": "not mentioned", "risk list": "standard risk list", "positive": "framed as a plus",
                "neutral": "mentioned, neutral", "concern": "stated concern"}


def framing_md(fr: dict | None) -> list[str]:
    """Optional 'how a broker's framing changed' table: concerns × periods, each cell cited."""
    if not fr:
        return []
    cols = fr["columns"]
    out = [f"### {fr.get('title', 'How the framing changed')}\n", fr.get("summary", "") + "\n",
           "| Concern | " + " | ".join(cols) + " |", "|---|" + "---|" * len(cols)]
    for row in fr["rows"]:
        cells = []
        for c in row["cells"]:
            src = " ".join(f"({_src_link(x)})" for x in c.get("sources", []))
            st = STANCE_LABEL.get(c.get("stance"), c.get("stance") or "")
            cells.append(((f"**{st}:** " if st else "") + c["text"] + (" " + src if src else "")).replace("|", "/"))
        out.append(f"| {row['concern']} | " + " | ".join(cells) + " |")
    return out + [""]


def behaviour_md(fol: dict, abv: dict, tk: str, cons_gap: float) -> list[str]:
    """'How the targets behave' section: do they follow the price, and how far above it do they sit."""
    up, dn = fol["rows"]
    out = ["## How the targets behave\n",
           "### Do targets follow the price?\n",
           f"Across {fol['n']} calls since {fol['since']} where the broker's previous target is known, the size "
           f"of the target change has a rank correlation of **{fol['ic_before60']:+.2f}** with {tk}'s move over "
           f"the 60 days before the call, and **{fol['ic_after90']:+.2f}** with its move over the 90 days after "
           f"(n={fol['n_after90']}). By quarter ({fol['n_quarters']} quarters with ≥3 raises or cuts), the share "
           f"of raises vs cuts correlates {fol['ic_q_same']:+.2f} with the same quarter's stock move and "
           f"{fol['ic_q_next']:+.2f} with the next quarter's. A positive number for the past and a number near "
           f"zero for the future means target changes record the move that already happened rather than "
           f"forecast the next one.\n",
           "| Before the call | Calls | Raised | Cut | Held | Median raise | Median cut |\n"
           "|---|---:|---:|---:|---:|---:|---:|",
           *[f"| {r['group']} | {r['calls']} | {pct(r['raise'], False)} | {pct(r['cut'], False)} | "
             f"{pct(r['held'], False)} | {pct(r['median_raise'])} | {pct(r['median_cut'])} |" for r in (up, dn)],
           "",
           f"After the stock had fallen, brokers still raised in {pct(dn['raise'], False)} of calls and cut in "
           f"{pct(dn['cut'], False)}; the median cut ({pct(dn['median_cut'])}) was smaller than the median raise "
           f"after a rise ({pct(up['median_raise'])}).\n",
           "### Why the target is almost always above the price\n",
           f"{pct(abv['above'], False)} of {abv['n']} calls set a target above the close before the note. Half of "
           f"all calls implied between {pct(abv['q25'])} and {pct(abv['q75'])} (median {pct(abv['q50'])}); "
           f"today's consensus implies {pct(cons_gap)}.\n",
           "| Rating | Calls | Share of calls | Target above price | Median implied upside |\n"
           "|---|---:|---:|---:|---:|",
           *[f"| {r['group']} | {r['calls']} | {pct(r['share'], False)} | {pct(r['above'], False)} | "
             f"{pct(r['median_implied'])} |" for r in abv["rows"]],
           "",
           f"Only {abv['n_below']} targets sat below the price, {abv['below_neutral']} of them with a "
           f"Hold-type rating."
           + (f" Of the {abv['below_done']} with a full year of history, the stock rose after "
              f"{pct(abv['below_done_rose'], False)} (median 12-month return {pct(abv['below_done_median'])})."
              if abv["below_done"] else "")
           + ("" if not abv["below_open"] else " Still within their year: " + "; ".join(
               f"{r['broker']} {r['rating']} ${r['pt']:g} on {r['date']} (close ${r['p0']:,.2f}; "
               f"today {pct(r['vs_pt_today'])} vs that target)" for r in abv["below_open"]) + ".")
           + " A 12-month target is an expected price, so a Buy target sits above the price by construction; "
             "with few or no Sell ratings, targets below the price are rare. Read the implied upside against "
             "its usual range above rather than on its own.\n"]
    return out


def split_note(splits: pd.Series) -> str:
    """' (pre-July-2024 targets divided by 10 for the 10-for-1 split)' or '' when the stock never split."""
    if not len(splits):
        return ""
    parts = [f"pre-{d:%B-%Y} targets divided by {r:g} for the {r:g}-for-1 split" for d, r in splits.items()]
    return " (" + "; ".join(parts) + ")"


def trend_md(o: dict, tk: str) -> list[str]:
    """How much of the hit rate is just the stock's trend? Raw vs sector-adjusted vs same-quarter."""
    sec = SECTOR["short"]
    wq = ("–" if math.isnan(o["wq_ic_12m"]) else
          f"{o['wq_ic_12m']:+.2f}, positive in {pct(o['wq_pos'], False)} of {o['wq_n']} quarters")
    return ["### Taking out the trend\n",
            ("In a long rally almost every Buy looks right, so the raw picture above mostly shows the trend. "
             if o["pos_12m"] >= 0.7 else
             "In a long slide almost every Buy looks wrong, so the raw picture above mostly shows the trend. "
             if o["pos_12m"] <= 0.3 else
             "The stock went both ways, so the raw picture is a fairer test, but it still mixes skill with the market. ")
            + f"Of the {o['n_12m']} calls with a full year of history, {pct(o['pos_12m'], False)} were followed by a "
            f"rise and {pct(o['beat_12m'], False)} beat the upside their target implied.\n",
            "| View | What it asks | Result |\n|---|---|---|",
            f"| Raw | Did bigger implied upside mean a bigger 12-month return? | rank correlation {o['ic_12m']:+.2f} |",
            f"| Minus {sec} | Same, after subtracting the {SECTOR['label']} | rank correlation {o['ic_xs_12m']:+.2f}; "
            f"{pct(o['beat_sec_12m'], False)} of calls beat {sec} |",
            f"| Same quarter | Among calls made in the same quarter, did more upside beat less? | median {wq} |",
            "",
            "The same-quarter view is the cleanest test of skill: every call in a quarter faced the same market, "
            f"so {tk}'s trend cancels out. The interactive version switches both charts to the trend-removed view.\n"]


def summary_table(rows: list[dict], label: str) -> str:
    h = (f"| {label} | Calls | Median implied upside | Median 3m / 6m / 12m return | "
         f"Median 12m vs {SECTOR['short']} | Right direction at 12m | On pace at 12m | Touched PT within 12m | "
         "IC 12m | Same-quarter IC (quarters) |\n|---|---:|---:|---|---:|---:|---:|---:|---:|---:|\n")
    lines = []
    for r in rows:
        ic = "–" if math.isnan(r["ic_12m"]) else f"{r['ic_12m']:+.2f}"
        lines.append(f"| {r['group']} | {r['calls']} | {pct(r['median_implied'])} | "
                     f"{pct(r['ret_3m'])} / {pct(r['ret_6m'])} / {pct(r['ret_12m'])} (n={r['n_12m']}) | "
                     f"{pct(r['xs_sec_12m'])} | {pct(r['dir_12m'], False)} | {pct(r['pace_12m'], False)} | "
                     f"{pct(r['touched_12m'], False)} (n={r['n_touch']}) | {ic} | "
                     + ("–" if math.isnan(r["wq_ic_12m"]) else f"{r['wq_ic_12m']:+.2f} ({r['wq_n']})") + " |")
    return h + "\n".join(lines) + "\n"


def yahoo_gaps(yfc: pd.DataFrame, ver: pd.DataFrame, min_q: int = 2) -> list[dict]:
    """Runs of >= min_q quarters with no Yahoo analyst call between the first and last one.

    Yahoo's upgrades_downgrades feed has holes (META: nothing from 2024 Q4 to 2026 Q1); calls
    in a hole come only from the broker PDFs, so cohort stats there rest on a few notes.
    """
    if yfc.empty:
        return []
    q = pd.to_datetime(yfc["date"]).dt.to_period("Q")
    have = set(q)
    vq = pd.to_datetime(ver["date"]).dt.to_period("Q") if len(ver) else pd.Series(dtype="period[Q-DEC]")
    out, run = [], []
    for per in pd.period_range(q.min(), q.max(), freq="Q"):
        if per in have:
            if len(run) >= min_q:
                out.append({"start": str(run[0]), "end": str(run[-1]), "quarters": len(run),
                            "pdf_calls": int(vq.isin(run).sum())})
            run = []
        else:
            run.append(per)
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("ticker")
    ap.add_argument("--name", required=True)
    ap.add_argument("--slug", required=True, help="e.g. Broadcom_NASDAQ_AVGO (English name first)")
    ap.add_argument("--verified", type=Path, required=True)
    ap.add_argument("--events", type=Path, default=None,
                    help="Optional curated JSON of dated events with broker-PDF citations "
                         "('why the stock moved'); rendered as a timeline section")
    ap.add_argument("--sector-bench", default="^SOX",
                    help="Yahoo symbol of the industry benchmark for excess returns (default ^SOX; "
                         "e.g. ^XBI / XLV for healthcare, XLK for software)")
    ap.add_argument("--sector-label", default=None, help="Readable name, e.g. 'SPDR S&P Biotech ETF'")
    ap.add_argument("--no-holders", action="store_true",
                    help="Skip the 'who owns it' section (13F holders, funds, Form 4 insider trades from Yahoo)")
    ap.add_argument("--asof", default=date.today().isoformat())
    ap.add_argument("--out-dir", type=Path, default=ROOT / "reports" / "pt_accuracy")
    a = ap.parse_args()
    set_sector(a.sector_bench, a.sector_label or ("PHLX Semiconductor index" if a.sector_bench == "^SOX" else a.sector_bench))
    asof = a.asof
    tk, slug = a.ticker.upper(), a.slug
    (a.out_dir / "charts").mkdir(parents=True, exist_ok=True)

    ver = load_verified(a.verified)
    events = tag_kinds(json.loads(a.events.read_text())) if a.events else None
    prices, splits = load_prices(tk, "2011-06-01", (pd.Timestamp(asof) + pd.Timedelta(days=1)).date().isoformat())
    px = prices[tk]
    from pt_holders import holders_md, load_holders
    try:
        hold = None if a.no_holders else load_holders(tk, px)
    except Exception as exc:  # Yahoo holder tables are optional; never block the report
        print(f"holders: skipped ({exc})")
        hold = None
    yfc = load_yf_calls(tk, splits)
    xc = cross_check(ver, yfc)
    gaps = yahoo_gaps(yfc, ver)

    calls = merge_calls(yfc, ver)
    sc = score(calls, px, prices)
    sc_ver = score(ver, px, prices)
    sc.to_csv(a.out_dir / f"{slug}_pt_calls_scored_{asof}.csv", index=False)

    cons = consensus_series(calls, px)
    first_call, last_px = calls["date"].min().date(), px.index.max().date()
    src = (f"Source: broker PTs from Yahoo Finance analyst history (yfinance upgrades_downgrades, "
           f"pre-split PTs ÷ split ratio) + broker PDFs in the zsxq library "
           f"({ver['date'].min().date()}–{ver['date'].max().date()}); prices: Yahoo Finance, "
           f"{first_call}–{last_px}")
    c1 = a.out_dir / "charts" / f"{slug}_pt_history_{asof}.png"
    c2 = a.out_dir / "charts" / f"{slug}_implied_vs_realized_{asof}.png"
    c3 = a.out_dir / "charts" / f"{slug}_verified_pts_{asof}.png"
    bcol = broker_colors(sc, ver)
    chart_history(px, sc, cons, tk, a.name, src, c1, bcol)
    chart_scatter(sc, tk, src, c2)
    v0 = (ver["date"].min() - pd.Timedelta(days=20)).date()
    src_ver = (f"Source: broker PDFs in the zsxq library, PT string-matched on the cover/valuation page "
               f"({ver['date'].min().date()}–{ver['date'].max().date()}); prices: Yahoo Finance, {v0}–{last_px}")
    chart_verified(px, sc_ver, tk, src_ver, c3, bcol)

    # ----- tables
    sc["year"] = pd.to_datetime(sc["date"]).dt.year
    overall = [summarize(sc, "All calls"), summarize(sc_ver, "PDF-verified only")]
    by_year = [summarize(g, str(y)) for y, g in sc.groupby("year")]
    bro = [summarize(g, b) for b, g in sc.groupby("broker") if g["ret_12m"].notna().sum() >= 8]
    bro.sort(key=lambda r: -(r["dir_12m"] if not math.isnan(r["dir_12m"]) else -1))
    t_asof = pd.Timestamp(asof)
    coh = cohort_table(sc, px, pd.Timestamp(t_asof.year - 4, 1 if t_asof.month <= 6 else 7, 1))
    q0 = (t_asof - pd.DateOffset(months=21)).to_period("Q").start_time
    rev = revisions(sc, px, q0)
    pk = since_peak(sc, px)
    last_full = next((c for c in reversed(coh) if c["n_12m"] >= 0.5 * c["calls"]), None)
    fol = follow_stats(sc, px)
    abv = above_price_stats(sc)

    last = float(px.iloc[-1])
    latest = cons.iloc[-1]
    done = cons.dropna(subset=["price_12m_later"])
    beat = (done["price_12m_later"] >= done["consensus_pt"]).mean()
    o = overall[0]
    yahoo_hist = f"https://finance.yahoo.com/quote/{tk}/history/"
    yahoo_an = f"https://finance.yahoo.com/quote/{tk}/analysis/"
    nmatch = (xc["status"] == "match").sum()

    full = sc[sc["ret_12m"].notna()]
    o12 = summarize(full, "12m-complete")
    verdict = ("Targets were too conservative" if o12["ret_12m"] > o12["median_implied"]
               else "Targets were too optimistic")
    recent = sc_ver.copy()
    above_now = (recent["vs_pt_today"] < 0).mean()
    dr, ic = o12["dir_12m"], o12["ic_12m"]
    dir_head = ("Direction mostly right, size off." if dr >= 0.5 else "Direction more often wrong than right.")
    ic_note = ("" if math.isnan(ic) else
               " — bigger upsides did come with bigger returns" if ic >= 0.3 else
               " — bigger upsides did not mean bigger returns" if ic < 0.1 else " — a weak link")
    ver_head = ("Recent PDF-verified targets are still above the price." if above_now >= 0.75 else
                "The stock is already past most recent PDF-verified targets." if above_now <= 0.25 else
                "Recent PDF-verified targets are split around the price.")
    md = [f"# {a.name} ({tk}) — Analyst Price Targets vs Actual Price Moves ({asof})\n",
          f"*Generated by `scripts/pt_ticker_report.py` · prices through {last_px} · "
          f"{len(sc)} scored calls from {first_call} · {len(ver)} recent calls re-checked in broker PDFs · "
          f"interactive version: [`{slug}_PT_vs_Price_{asof}.html`]({slug}_PT_vs_Price_{asof}.html).*\n",
          "## Bottom line\n",
          f"- **{verdict} over the long run.** For the {o12['calls']} calls with a full year of history, "
          f"the median target sat {pct(o12['median_implied'])} above the prior close, while the median "
          f"actual 12-month return was {pct(o12['ret_12m'])} (prices: [Yahoo Finance]({yahoo_hist}); "
          f"targets: [Yahoo analyst history]({yahoo_an})).",
          f"- **{dir_head}** After 12 months the stock had moved the way the target "
          f"implied in {pct(o12['dir_12m'], False)} of those calls and had touched the target within the "
          f"year in {pct(o12['touched_12m'], False)}; the rank correlation between implied upside and the "
          f"12-month return was {o12['ic_12m']:+.2f}{ic_note}.",
          f"- **{ver_head}** The {len(recent)} PDF-verified calls from "
          f"{recent['date'].min()} to {recent['date'].max()} implied a median {pct(recent['implied'].median())} "
          f"upside; today {tk} is below "
          f"{'every one' if above_now == 1 else pct(above_now, False)} of those targets, with the price a median "
          f"{pct(recent['vs_pt_today'].median())} vs target (each call links to its broker PDF below).",
          *([f"- **Last cohort with a full year of history ({last_full['period']}):** median implied "
             f"{pct(last_full['median_implied'])} vs median actual 12-month return {pct(last_full['ret_12m'])}; "
             f"{pct(last_full['touched_12m'], False)} of those calls reached the target within the year "
             f"(n={last_full['n_12m']})."] if last_full else []),
          f"- **Revisions since the 12-month high:** {tk} peaked at ${pk['peak']:,.2f} on {pk['peak_date']} "
          f"and is {pct(pk['drawdown'])} since; over that stretch brokers raised targets {pk['raises']} times, "
          f"cut {pk['cuts']} times and held {pk['unchanged']} times (quarterly table below).",
          f"- **Targets {'follow' if fol['ic_before60'] >= 0.2 else 'barely track'} the price and sit above it.** "
          f"Target changes line up with the stock's prior 60-day move (rank correlation "
          f"{fol['ic_before60']:+.2f}) but not its next 90 days ({fol['ic_after90']:+.2f}); "
          f"{pct(abv['above'], False)} of {abv['n']} calls set the target above the prior close, with a "
          f"typical gap of {pct(abv['q50'])} (section below).",
          f"- **Consensus vs one year later:** in {pct(beat, False)} of {len(done)} month-ends the price "
          f"12 months later was at or above the then-consensus target (median of each broker's latest target "
          f"over the prior 180 days).",
          *([f"- **Gap in Yahoo's analyst history:** " + "; ".join(
               f"no Yahoo calls from {g['start']} to {g['end']} ({g['quarters']} quarters"
               f"{', ' + str(g['pdf_calls']) + ' broker-PDF calls fill part of it' if g['pdf_calls'] else ''})"
               for g in gaps) + ". Cohorts and years inside a gap rest on the PDF calls alone, so read them "
               "as a small sample."] if gaps else []),
          f"- **Today:** {tk} closed at ${last:,.2f} on {last_px}; consensus target ${latest.consensus_pt:,.0f} "
          f"across {int(latest.brokers)} brokers → {pct(latest.consensus_pt / last - 1)} implied upside.\n",
          "## Targets vs price over time\n", f"![PT history](charts/{c1.name})\n",
          "Each dot is one broker target, coloured by broker (grey = brokers outside the "
          f"{len(bcol)} named in the legend). Circles come from the yfinance history{split_note(splits)}; "
          "diamonds are targets re-read in the broker's "
          "PDF. The blue line is the "
          "consensus target; the dashed green line is where the stock actually was 12 months after each "
          "point on the blue line — when green sits below blue, the targets were too high.\n",
          "## Recent cohorts and target revisions\n",
          "### Calls by half-year\n",
          "*Stock move* is the share price change over that half-year. The 12-month columns use only calls "
          "whose full year has passed; *today vs PT* is today's close against the median call's target "
          "(negative = the stock is below the target).\n",
          "| Half-year | Calls | Stock move | Median implied upside | Median 12m return (n) | "
          "Reached PT within 12m | Today vs PT |\n|---|---:|---:|---:|---:|---:|---:|",
          *[f"| {c['period']} | {c['calls']} | {pct(c['stock_move'])} | {pct(c['median_implied'])} | "
            f"{pct(c['ret_12m'])} (n={c['n_12m']}) | {pct(c['touched_12m'], False)} | {pct(c['vs_pt_today'])} |"
            for c in coh],
          "\n### Target raises vs cuts by quarter\n",
          "Only calls where the broker's prior target is known; a change under ±0.5% counts as unchanged.\n",
          "| Quarter | Stock move | Raises | Cuts | Unchanged | Median raise | Median cut | Largest cut |\n"
          "|---|---:|---:|---:|---:|---:|---:|---|",
          *[f"| {r['period']} | {pct(r['stock_move'])} | {r['raises']} | {r['cuts']} | {r['unchanged']} | "
            f"{pct(r['median_raise'])} | {pct(r['median_cut'])} | {r['largest_cut'] or '–'} |" for r in rev],
          "",
          *behaviour_md(fol, abv, tk, latest.consensus_pt / last - 1),
          "## Did bigger upsides deliver bigger returns?\n", f"![Implied vs realized](charts/{c2.name})\n",
          "Points above the dashed line beat their target within 12 months; points below fell short.\n",
          *trend_md(o12, tk),
          "## Scorecard\n", summary_table(overall, "Universe"),
          "### By year of the call\n", summary_table(by_year, "Year"),
          "### By broker (≥8 calls with 12-month history; sorted by direction hit rate)\n",
          summary_table(bro, "Broker"),
          "## Recent calls verified in broker PDFs\n", f"![Verified PTs](charts/{c3.name})\n",
          "| Date | Broker | Rating | PT | Prior | Close before call | Implied | 3m | 6m | 12m | "
          "Touched PT (days) | Price vs PT today |\n|---|---|---|---:|---:|---:|---:|---:|---:|---:|---|---:|"]
    for r in sc_ver.itertuples():
        touched = r.days_to_touch is not None and not pd.isna(r.days_to_touch)
        t = (f"yes ({int(r.days_to_touch)}d)" if touched else "no" if r.window_complete else "not yet")
        prior = "–" if r.prior_pt is None or pd.isna(r.prior_pt) else f"${r.prior_pt:g}"
        md.append(f"| [{r.date}]({r.pdf_url}) | {r.broker} | {r.rating} | ${r.pt:g} | {prior} | "
                  f"${r.p0:,.2f} | {pct(r.implied)} | {pct(r.ret_3m)} | {pct(r.ret_6m)} | {pct(r.ret_12m)} | "
                  f"{t} | {pct(r.vs_pt_today)} |")
    md += ["\nEach date links to the broker PDF in the local library; the target and prior target "
           "were string-matched on the PDF's first pages (cover box, \"price target\" or \"target price\" "
           "sentence; OCR for image-only PDFs).\n",
           *events_md(events),
           *holders_md(hold, tk),
           "## How reliable is the free yfinance history?\n",
           f"Of the {len(xc)} PDF-verified calls, yfinance carries the same broker and target within ±21 days "
           f"for {nmatch} ({nmatch / len(xc):.0%}); "
           f"{(xc['status'] == 'different PT').sum()} show a different target and "
           f"{(xc['status'] == 'not in yfinance').sum()} are missing. Matched calls are counted once and drawn as PDF diamonds; PDF calls that "
           f"yfinance lacks are added, so nothing verified is dropped.\n",
           "| Date | Broker | PDF PT | yfinance PT(s) ±21d | Status | yfinance lag (days) |\n"
           "|---|---|---:|---|---|---:|"]
    for r in xc.itertuples():
        md.append(f"| {r.date} | {r.broker} | ${r.pdf_pt:g} | {r.yf_pt} | {r.status} | "
                  f"{'' if r.lag_days is None or pd.isna(r.lag_days) else int(r.lag_days)} |")
    md += ["\n## Method & caveats\n",
           "- **Close before the call** is the base price (most notes publish pre-market). Returns are price "
           f"only; targets are price targets. Excess return subtracts the {SECTOR['label']} ({SECTOR['sym']}) "
           "over the same window.\n",
           "- **Touched PT** = any daily close at or above the target (at or below for targets under the "
           "price) within 365 days. **On pace** = return ≥ implied upside × days/365.\n",
           "- **Overlapping calls.** Brokers reiterate the same target many times; each reiteration is a "
           "separate row, so busy periods weigh more. Results are for one stock over one stretch of "
           "history — not a general verdict on analyst skill.\n",
           "- **yfinance gaps.** The free history misses some notes and posts others days late (see table "
           "above); the oldest years are sparse.\n",
           f"- **Dropped as data errors:** {len(DROPPED)} call(s) whose implied upside fell outside "
           f"{pa.UPSIDE_BOUNDS[0]:+.0%} to {pa.UPSIDE_BOUNDS[1]:+.0%} — "
           + ("; ".join(f"{d['broker']} {d['date']} PT ${d['pt']:,.0f} vs close ${d['p0']:,.2f} "
                        f"({d['layer']})" for d in DROPPED) or "none")
           + (". Typically a pre-split target that yfinance posted after the split date.\n" if len(splits) else ".\n"),
           "- The dashed \"price 12 months later\" line stops a year before today by construction.\n",
           f"- Per-call data: [`{slug}_pt_calls_scored_{asof}.csv`]({slug}_pt_calls_scored_{asof}.csv) · "
           f"verified calls: [`{a.verified.name}`]({a.verified.name}).\n"]
    path = a.out_dir / f"{slug}_PT_vs_Price_{asof}.md"
    path.write_text("\n".join(md), encoding="utf-8")

    from pt_report_html import build_html
    kpi = {"n_calls": len(sc), "first_call": str(first_call), "last_price": last,
           "last_date": str(last_px), "cons_pt": float(latest.consensus_pt), "cons_n": int(latest.brokers),
           "recent_gap": float(recent["vs_pt_today"].median())}
    html_path = path.with_suffix(".html")
    html_path.write_text(build_html(
        ticker=tk, name=a.name, asof=asof, px=px, sc=sc, sc_ver=sc_ver, cons=cons, overall12=o12,
        by_year=by_year, brokers=bro, xc=xc, dropped=DROPPED, src_all=src, src_ver=src_ver, kpi=kpi,
        cohorts=coh, revisions=rev, peak=pk, colors=bcol, follow=fol, above=abv, events=events, holders=hold,
        cons_gap=float(latest.consensus_pt / last - 1), sector=SECTOR),
        encoding="utf-8")
    print(f"HTML: {html_path}")
    pd.set_option("display.width", 220)
    print(pd.DataFrame(overall).round(3).to_string())
    print(pd.DataFrame(by_year)[["group", "calls", "median_implied", "ret_12m", "dir_12m", "touched_12m", "ic_12m"]].round(3).to_string())
    print(xc["status"].value_counts().to_string())
    print(f"Report: {path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
