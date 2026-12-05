#!/usr/bin/env python3
"""Who owns the stock and who is buying or selling — for the PT-vs-price report (any US ticker).

Three free Yahoo Finance tables (yfinance), all public filings underneath:

* ``institutional_holders`` — top 10 institutions from their latest 13F (quarter-end
  snapshot, filed up to 45 days later): shares, % of shares, and % change in the
  position versus the prior quarter.
* ``mutualfund_holders`` — top funds (N-PORT / monthly holdings for ETFs).
* ``insider_transactions`` — Form 4 trades by officers, directors and 10% owners,
  with the price or price range of each sale or purchase.

13F and fund filings give share counts, never prices, so the price a holder paid
is not knowable. ``est_price`` is an *estimate*: the average close over the
quarter (or month, for monthly fund reports) in which the position changed —
labelled as such everywhere it is shown. Insider prices are real (from the Form 4).

CLI (read-only, no DB, no LLM)::

  pt_holders.py TICKER [--months 12]
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
HOLDERS_URL = "https://finance.yahoo.com/quote/{t}/holders/"
INSIDER_URL = "https://finance.yahoo.com/quote/{t}/insider-transactions/"


def _period_avg(px: pd.Series, end: pd.Timestamp, months: int) -> float | None:
    w = px[(px.index > end - pd.DateOffset(months=months)) & (px.index <= end)]
    return round(float(w.mean()), 2) if len(w) else None


def holder_rows(df: pd.DataFrame | None, px: pd.Series, monthly: bool = False) -> list[dict]:
    """Top holders with the latest change in shares and an estimated price for that change."""
    if df is None or df.empty:
        return []
    last = float(px.iloc[-1])
    out = []
    for r in df.itertuples():
        d = pd.Timestamp(r[1]).tz_localize(None) if pd.Timestamp(r[1]).tzinfo else pd.Timestamp(r[1])
        sh, ch = float(r.Shares), (None if pd.isna(r.pctChange) else float(r.pctChange))
        prev = sh / (1 + ch) if ch is not None and ch > -1 else None
        delta = round(sh - prev) if prev is not None else None
        # monthly ETF reports change over the month; 13F over the quarter
        span = 1 if (monthly and d.day >= 28 and d.month not in (3, 6, 9, 12)) else 3
        out.append({"holder": r.Holder, "date": d.strftime("%Y-%m-%d"), "shares": int(sh),
                    "pct_held": float(r.pctHeld), "pct_change": ch, "shares_change": delta,
                    "est_price": _period_avg(px, d, span) if delta else None, "est_months": span,
                    "value_now": round(sh * last)})
    return out


_PRICE = re.compile(r"price\s+([\d.,]+)(?:\s*-\s*([\d.,]+))?", re.I)


def insider_rows(df: pd.DataFrame | None, since: pd.Timestamp) -> list[dict]:
    """Form 4 sales and purchases since ``since`` (awards, gifts and option exercises dropped)."""
    if df is None or df.empty:
        return []
    out = []
    for r in df.to_dict("records"):
        d = pd.Timestamp(r["Start Date"])
        txt = str(r.get("Text") or "")
        side = "sell" if txt.lower().startswith("sale") else "buy" if txt.lower().startswith("purchase") else None
        if side is None or d < since:
            continue
        m = _PRICE.search(txt)
        lo = float(m.group(1).replace(",", "")) if m else None
        hi = float(m.group(2).replace(",", "")) if m and m.group(2) else lo
        sh = int(r.get("Shares") or 0)
        val = 0.0 if pd.isna(r.get("Value")) else float(r.get("Value") or 0)
        out.append({"date": d.strftime("%Y-%m-%d"), "insider": str(r["Insider"]).title(), "position": r["Position"],
                    "side": side, "shares": sh, "value": val or (sh * (lo + hi) / 2 if lo else 0.0),
                    "price_lo": lo, "price_hi": hi,
                    "avg_price": round(val / sh, 2) if sh and val else (round((lo + hi) / 2, 2) if lo else None),
                    "ownership": "indirect" if r.get("Ownership") == "I" else "direct"})
    return sorted(out, key=lambda x: x["date"], reverse=True)


def insider_summary(rows: list[dict]) -> dict:
    s = {}
    for side in ("sell", "buy"):
        g = [r for r in rows if r["side"] == side]
        sh, val = sum(r["shares"] for r in g), sum(r["value"] for r in g)
        s[side] = {"n": len(g), "shares": sh, "value": val, "avg_price": round(val / sh, 2) if sh and val else None,
                   "people": len({r["insider"] for r in g})}
    by = {}
    for r in rows:
        if r["side"] == "sell":
            b = by.setdefault(r["insider"], {"insider": r["insider"], "position": r["position"], "shares": 0, "value": 0.0, "n": 0, "last": r["date"]})
            b["shares"] += r["shares"]; b["value"] += r["value"]; b["n"] += 1
    s["sellers"] = sorted(by.values(), key=lambda b: -b["value"])
    s["latest"] = rows[0] if rows else None
    return s


def load_holders(ticker: str, px: pd.Series, months: int = 12) -> dict:
    """Everything the report needs; ``px`` is the split-adjusted daily close (tz-naive index)."""
    import yfinance as yf
    t = yf.Ticker(ticker)
    try:
        mh = t.major_holders
        major = {k: float(v) for k, v in mh["Value"].items()} if mh is not None and not mh.empty else {}
    except Exception:
        major = {}
    inst = mark_duplicates(holder_rows(t.institutional_holders, px))
    funds = mark_duplicates(holder_rows(t.mutualfund_holders, px, monthly=True))
    since = px.index[-1] - pd.DateOffset(months=months)
    ins = insider_rows(t.insider_transactions, since)
    return {"major": major, "inst": inst, "funds": funds, "ins": ins, "ins_sum": insider_summary(ins),
            "months": months, "since": since.strftime("%Y-%m-%d"), "last_close": round(float(px.iloc[-1]), 2),
            "holders_url": HOLDERS_URL.format(t=ticker), "insider_url": INSIDER_URL.format(t=ticker)}


# ── markdown ─────────────────────────────────────────────────────────────────
def _m(x: float) -> str:
    return f"${x/1e9:.2f}bn" if abs(x) >= 1e9 else f"${x/1e6:.1f}m" if abs(x) >= 1e5 else f"${x/1e3:.0f}k"


def mark_duplicates(rows: list[dict]) -> list[dict]:
    """Flag rows that repeat another row's exact position (a parent and its subsidiary filing the same 13F)."""
    seen = {}
    for r in rows:
        key = (r["date"], r["shares"], r["pct_change"])
        r["dup_of"] = seen.get(key)
        seen.setdefault(key, r["holder"])
    return rows


def _chg(r: dict) -> str:
    if r["shares_change"] is None:
        return "new or n/a"
    if r["shares_change"] == 0:
        return "unchanged"
    verb = "bought" if r["shares_change"] > 0 else "sold"
    return f"{verb} {abs(r['shares_change']):,} ({r['pct_change']*100:+.1f}%)"


def holders_md(h: dict | None, tk: str) -> list[str]:
    if not h or not (h["inst"] or h["ins"]):
        return []
    mj, out = h["major"], ["## Who owns it — institutions, funds and insiders\n"]
    src = f"[Yahoo Finance holders]({h['holders_url']})"
    if mj:
        out.append(f"Insiders hold {mj.get('insidersPercentHeld', 0)*100:.1f}% of the shares and "
                   f"{int(mj.get('institutionsCount', 0)):,} institutions hold {mj.get('institutionsPercentHeld', 0)*100:.1f}% "
                   f"({mj.get('institutionsFloatPercentHeld', 0)*100:.1f}% of the float) ({src}).\n")
    if h["inst"]:
        d = h["inst"][0]["date"]
        out += [f"**Top institutions (13F as of {d}).** 13F filings give share counts, not prices, so *est. price* is "
                f"the average close over the quarter in which the position changed — an estimate of what that "
                f"quarter's buying or selling cost, not the holder's average cost ({src}).\n",
                "| Holder | Shares | % of shares | Last quarter | Est. price of that change | Value at today's close |",
                "|---|---:|---:|---|---:|---:|"]
        out += [f"| {r['holder']}{' (same position as ' + r['dup_of'] + ')' if r.get('dup_of') else ''} | {r['shares']:,} | {r['pct_held']*100:.2f}% | {_chg(r)} | "
                f"{'$%.2f' % r['est_price'] if r['est_price'] else '–'} | {_m(r['value_now'])} |" for r in h["inst"]]
        uniq = [r for r in h["inst"] if not r.get("dup_of")]
        buy = [r for r in uniq if (r["shares_change"] or 0) > 0]
        sell = [r for r in uniq if (r["shares_change"] or 0) < 0]
        out.append(f"\nOf the top {len(uniq)} distinct positions, {len(buy)} added and {len(sell)} trimmed in the quarter to {d}; "
                   f"net {sum(r['shares_change'] or 0 for r in uniq):+,} shares. Yahoo lists only the top 10, so smaller "
                   f"holders — including most hedge funds — are not shown.\n")
    if h["funds"]:
        out += ["**Top funds** (latest monthly or quarterly holdings report).\n",
                "| Fund | Report date | Shares | % of shares | Last period | Est. price of that change |", "|---|---|---:|---:|---|---:|"]
        out += [f"| {r['holder']} | {r['date']} | {r['shares']:,} | {r['pct_held']*100:.2f}% | {_chg(r)} | "
                f"{'$%.2f' % r['est_price'] if r['est_price'] else '–'} |" for r in h["funds"]]
        out.append("")
    s, isrc = h["ins_sum"], f"[Yahoo Finance insider transactions]({h['insider_url']})"
    if h["ins"]:
        sl, by = s["sell"], s["buy"]
        line = (f"**Insiders, last {h['months']} months (Form 4).** {sl['people']} insiders sold {sl['shares']:,} shares "
                f"for {_m(sl['value'])} in {sl['n']} filings, at an average ${sl['avg_price']:.2f}")
        line += (f"; {by['people']} bought {by['shares']:,} shares for {_m(by['value'])}." if by["n"]
                 else "; no open-market purchases.")
        out.append(line + f" ({isrc})\n")
        if s["sellers"]:
            top = s["sellers"][0]
            out.append(f"Largest seller: {top['insider']} ({top['position']}), {top['shares']:,} shares for "
                       f"{_m(top['value'])} across {top['n']} filings, latest {top['last']}.\n")
        out += ["| Date | Insider | Role | Buy/sell | Shares | Price | Value |", "|---|---|---|---|---:|---:|---:|"]
        for r in h["ins"][:12]:
            pr = (f"${r['price_lo']:.2f}" + (f"–{r['price_hi']:.2f}" if r["price_hi"] and r["price_hi"] != r["price_lo"] else "")
                  if r["price_lo"] else "–")
            out.append(f"| {r['date']} | {r['insider']} | {r['position']} | {r['side']} | {r['shares']:,} | {pr} | {_m(r['value'])} |")
        out.append("")
    return out


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("ticker"); ap.add_argument("--months", type=int, default=12)
    a = ap.parse_args()
    import yfinance as yf
    px = yf.Ticker(a.ticker).history(period="2y")["Close"]
    px.index = px.index.tz_localize(None)
    print("\n".join(holders_md(load_holders(a.ticker, px, a.months), a.ticker)))
    return 0


if __name__ == "__main__":
    sys.exit(main())
