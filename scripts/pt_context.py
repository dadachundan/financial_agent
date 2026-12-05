#!/usr/bin/env python3
"""Non-PDF context for the PT-vs-price events timeline (any US ticker).

When the broker-PDF layer is thin, the "why it moved" timeline is filled from
three other sources, each labelled by kind in the events JSON:

  ``filing`` — SEC 8-K + Exhibit 99 (earnings release, deal, financing).
  ``call``   — earnings-call transcript (management remarks, analyst Q&A).
  ``news``   — a news write-up of a rating change or an event.
  ``yahoo``  — Yahoo analyst history (rating / target changes, no reasons).
  ``pdf``    — a broker note in the zsxq library (default when file_id is set).

This script only finds and checks; the agent reads the sources and writes the
bullets. Read-only: no DB writes, no LLM calls.

Subcommands::

  moves TICKER [--since D] [--asof D] [--min-move 0.08] [--swing 0.25] [--out moves.json]
        Every daily move ≥ min-move and every swing ≥ swing (high→low or
        low→high), each paired with the 8-Ks filed in the 4 days up to the
        move (items decoded, Exhibit 99 links) and the Yahoo rating/target
        changes from the day before to 5 days after. The checklist of
        moves the timeline should explain, and where to look first.

  filings TICKER [--since D]
        8-Ks with decoded items and Exhibit 99 URLs (earnings = item 2.02).

  fetch URL [--find TEXT ...]
        Fetch a web page (SEC: SEC headers; others: browser UA), print the
        HTTP status and size, and whether each TEXT/number appears in it.
        Use to confirm a transcript / news / filing URL before citing it.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))

BROWSER_UA = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/120 Safari/537.36")
CACHE = Path(tempfile.gettempdir()) / "pt_context_cache"
KINDS = {"pdf": "Broker note", "call": "Earnings call", "filing": "Company filing",
         "news": "News report", "yahoo": "Yahoo analyst history"}

# 8-K item codes → plain English (the ones that explain price moves)
ITEMS_8K = {
    "1.01": "material agreement", "1.02": "agreement terminated", "2.01": "acquisition/disposal completed",
    "2.02": "results (earnings release)", "2.03": "new debt / financing", "2.05": "restructuring costs",
    "2.06": "impairment", "3.02": "unregistered equity sale", "3.03": "change to shareholder rights",
    "4.02": "restatement", "5.02": "director/officer change", "5.07": "shareholder vote",
    "7.01": "Reg FD disclosure", "8.01": "other event", "9.01": "exhibits",
}


def item_kind(it: dict) -> str:
    """Source kind of an events-JSON item (explicit ``kind`` wins)."""
    if it.get("kind"):
        return it["kind"]
    if it.get("file_id") or it.get("pdf_url"):
        return "pdf"
    u = urlparse(it.get("url") or "")
    host = u.netloc
    if "finance.yahoo.com" in host and u.path.startswith("/quote/"):
        return "yahoo"  # the analyst page; Yahoo-hosted news articles are "news"
    if host.endswith("sec.gov"):
        return "filing"
    return "news"


# ── web ──────────────────────────────────────────────────────────────────────
def web_text(url: str, timeout: int = 30) -> tuple[int, str]:
    """(HTTP status, visible text) for a URL; cached in the temp dir. Status 0 = network error."""
    import requests
    from bs4 import BeautifulSoup
    CACHE.mkdir(exist_ok=True)
    f = CACHE / (hashlib.sha1(url.encode()).hexdigest() + ".txt")
    if f.exists():
        return 200, f.read_text()
    if urlparse(url).netloc.endswith("sec.gov"):
        import fetch_financial_report as ff
        headers = ff._SEC_HEADERS
    else:
        headers = {"User-Agent": BROWSER_UA, "Accept-Language": "en-US,en;q=0.9"}
    try:
        r = requests.get(url, headers=headers, timeout=timeout)
    except Exception:
        return 0, ""
    if r.status_code != 200:
        return r.status_code, ""
    soup = BeautifulSoup(r.content, "html.parser")
    for t in soup(["script", "style", "noscript"]):
        t.decompose()
    txt = re.sub(r"\s+", " ", soup.get_text(" "))
    f.write_text(txt)
    return 200, txt


# ── SEC ──────────────────────────────────────────────────────────────────────
def filings_8k(ticker: str, since: str) -> list[dict]:
    import fetch_financial_report as ff
    cik, _ = ff.resolve_cik(ticker)
    r = ff.fetch_all_filings(cik)
    out = []
    for form, d, items, acc in zip(r["form"], r["filingDate"], r["items"], r["accessionNumber"]):
        if form not in ("8-K", "8-K/A") or d < since:
            continue
        codes = [c.strip() for c in (items or "").split(",") if c.strip()]
        idx = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/{acc}-index.html"
        ex = [] if codes == ["5.07"] else ff._get_8k_exhibits(cik, acc)
        base = f"https://www.sec.gov/Archives/edgar/data/{int(cik)}/{acc.replace('-', '')}/"
        out.append({"date": d, "form": form, "items": codes,
                    "what": "; ".join(ITEMS_8K.get(c, c) for c in codes if c != "9.01"),
                    "index_url": idx,
                    "exhibits": [{"type": e["type"], "description": e["description"],
                                  "url": e["href"] if e["href"].startswith("http")
                                  else ("https://www.sec.gov" + e["href"] if e["href"].startswith("/")
                                        else base + e["href"])} for e in ex]})
    return sorted(out, key=lambda x: x["date"])


# ── price ────────────────────────────────────────────────────────────────────
def daily_moves(px: pd.Series, min_move: float) -> list[dict]:
    r = px.pct_change()
    return [{"date": d.strftime("%Y-%m-%d"), "kind": "day", "move": float(v),
             "close_before": float(px.iloc[px.index.get_loc(d) - 1]), "close": float(px.loc[d])}
            for d, v in r[r.abs() >= min_move].items()]


def swings(px: pd.Series, pct: float) -> list[dict]:
    """Zig-zag: alternating highs and lows at least ``pct`` apart, as segments (last one ends today)."""
    pts, mode, hi, lo, ext = [], None, 0, 0, 0
    for i in range(1, len(px)):
        p = px.iloc[i]
        if mode is None:
            hi = i if p > px.iloc[hi] else hi
            lo = i if p < px.iloc[lo] else lo
            if hi > lo and px.iloc[hi] / px.iloc[lo] - 1 >= pct:
                pts.append(("low", lo)); mode, ext = "up", hi
            elif lo > hi and px.iloc[lo] / px.iloc[hi] - 1 <= -pct:
                pts.append(("high", hi)); mode, ext = "down", lo
        elif mode == "up":
            if p > px.iloc[ext]:
                ext = i
            elif p / px.iloc[ext] - 1 <= -pct:
                pts.append(("high", ext)); mode, ext = "down", i
        else:
            if p < px.iloc[ext]:
                ext = i
            elif p / px.iloc[ext] - 1 >= pct:
                pts.append(("low", ext)); mode, ext = "up", i
    if mode:
        pts.append(("high" if mode == "up" else "low", ext))
    if pts and pts[-1][1] != len(px) - 1:
        pts.append(("last", len(px) - 1))
    return [{"date": px.index[i0].strftime("%Y-%m-%d"), "end": px.index[i1].strftime("%Y-%m-%d"),
             "kind": f"{k0} → {k1}", "close_before": float(px.iloc[i0]), "close": float(px.iloc[i1]),
             "move": float(px.iloc[i1] / px.iloc[i0] - 1)} for (k0, i0), (k1, i1) in zip(pts, pts[1:])]


def attach(moves: list[dict], filings: list[dict], yfc: pd.DataFrame) -> list[dict]:
    for m in moves:
        d = pd.Timestamp(m["date"])
        m["filings"] = [f for f in filings if d - pd.Timedelta(days=4) <= pd.Timestamp(f["date"]) <= d]
        w = yfc[(yfc["date"] >= d - pd.Timedelta(days=1)) & (yfc["date"] <= d + pd.Timedelta(days=5))]
        m["yahoo"] = [{"date": r.date.strftime("%Y-%m-%d"), "broker": r.broker, "rating": r.rating,
                       "pt": float(r.pt), "prior_pt": None if pd.isna(r.prior_pt) else float(r.prior_pt)}
                      for r in w.itertuples()]
    return moves


def _fmt(m: dict) -> str:
    span = f"{m['date']} → {m['end']}" if m.get("end") else m["date"]
    s = f"{span}  {m['kind']:<16} {m['move']*100:+6.1f}%  ${m['close_before']:.2f} → ${m['close']:.2f}"
    for f in m.get("filings", []):
        s += f"\n    8-K {f['date']} [{', '.join(f['items'])}] {f['what']}  {f['index_url']}"
        for e in f["exhibits"]:
            s += f"\n        {e['type']}: {e['description'][:60]}  {e['url']}"
    for y in m.get("yahoo", []):
        pr = f"${y['prior_pt']:g} → " if y["prior_pt"] else ""
        s += f"\n    Yahoo {y['date']} {y['broker']}: {y['rating']} {pr}${y['pt']:g}"
    return s


def cmd_moves(a) -> int:
    import yfinance as yf
    from pt_ticker_report import load_yf_calls
    px = yf.Ticker(a.ticker).history(start=a.since, end=a.asof)["Close"]
    px.index = px.index.tz_localize(None)
    spl = yf.Ticker(a.ticker).splits
    spl.index = spl.index.tz_localize(None)
    yfc = load_yf_calls(a.ticker, spl[spl > 0])
    fil = filings_8k(a.ticker, a.since)
    sw = attach(swings(px, a.swing), fil, yfc)
    dm = attach(daily_moves(px, a.min_move), fil, yfc)
    print(f"== Swings ≥ {a.swing:.0%} ==")
    for m in sw:
        print(f"{m['date']} → {m['end']}  {m['kind']:<16} {m['move']*100:+6.1f}%  "
              f"${m['close_before']:.2f} → ${m['close']:.2f}")
    print(f"\n== Daily moves ≥ {a.min_move:.0%} (8-Ks in the 4 days up to the move; Yahoo changes −1…+5 days) ==")
    for m in dm:
        print(_fmt(m))
    unexplained = [m["date"] for m in dm if not m["filings"] and not m["yahoo"]]
    print(f"\n{len(dm)} daily moves; {len(unexplained)} with no 8-K and no Yahoo change nearby "
          f"(search news / sector moves): {', '.join(unexplained) or '—'}")
    if a.out:
        Path(a.out).write_text(json.dumps({"swings": sw, "moves": dm, "filings": fil}, indent=1))
    return 0


def cmd_filings(a) -> int:
    for f in filings_8k(a.ticker, a.since):
        print(f"{f['date']} {f['form']} [{', '.join(f['items'])}] {f['what']}\n    {f['index_url']}")
        for e in f["exhibits"]:
            print(f"    {e['type']}: {e['description'][:70]}  {e['url']}")
    return 0


def cmd_fetch(a) -> int:
    from pt_verify import number_in_text
    st, txt = web_text(a.url)
    print(f"HTTP {st or 'error'}  {len(txt):,} chars  {a.url}")
    for t in a.find or []:
        ok = number_in_text(t, txt) if re.fullmatch(r"[\d,.]+", t) else t.lower() in txt.lower()
        print(f"  {'✓' if ok else '✗'} {t}")
    return 0 if st == 200 else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    m = sub.add_parser("moves"); m.add_argument("ticker")
    m.add_argument("--since", default=(pd.Timestamp.today() - pd.DateOffset(years=2)).strftime("%Y-%m-%d"))
    m.add_argument("--asof", default=None); m.add_argument("--min-move", type=float, default=0.08)
    m.add_argument("--swing", type=float, default=0.25); m.add_argument("--out")
    f = sub.add_parser("filings"); f.add_argument("ticker")
    f.add_argument("--since", default=(pd.Timestamp.today() - pd.DateOffset(years=2)).strftime("%Y-%m-%d"))
    g = sub.add_parser("fetch"); g.add_argument("url"); g.add_argument("--find", nargs="*")
    a = ap.parse_args()
    return {"moves": cmd_moves, "filings": cmd_filings, "fetch": cmd_fetch}[a.cmd](a)


if __name__ == "__main__":
    sys.exit(main())
