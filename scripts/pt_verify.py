#!/usr/bin/env python3
"""Find, build and check PDF-verified price-target calls for one stock.

Companion to ``scripts/pt_ticker_report.py`` (the ``--verified`` and
``--events`` inputs) and the ``pt-vs-price`` skill. Read-only against
``db/zsxq.db``; it never writes a DB (persist verified PTs with
``scripts/persist_pts.py --replace``; cache OCR with
``.claude/skills/zsxq-analyze/scripts/ocr_pdf.py``).

The agent still does the reading — this script only finds candidates and
proves that what the agent wrote down is literally in the PDF.

Subcommands::

  scan   TERM [TERM ...] [--since YYYY-MM-DD] [--out hits.json]
         Full-text scan of every library PDF (text layer + cached OCR) for
         the terms; prints file_id, date, bank, hit count and any
         price-target snippets near a hit. Slow (minutes): use when
         find_company_reports.py / zsxq_fts.py (titles + summaries only)
         return too little.

  row    FILE_ID --date D --broker B --pt N [--prior-pt N] [--rating R] [--ccy USD]
         Print one verified-calls JSON row with pdf_name + pdf_url filled
         in from zsxq.db.

  check  VERIFIED.json
         For every row: the PDF exists, pdf_url is the canonical
         /zsxq/pdf/<id>/<name> route, and the PT (and prior PT, if given)
         string-matches the PDF text or cached OCR. Exit 1 on any miss.

  check-events EVENTS.json
         For every event bullet (and every cell of the optional "framing"
         table): each number in the text appears in its cited source —
         the zsxq PDF (file_id), the web page (url: 8-K, transcript, news;
         must return HTTP 200), or, for Yahoo-history items, a target /
         prior target in Yahoo's analyst history from 3 days before to 10
         days after the event date. Exit 1 on any miss.

  trace  VERIFIED.json --term LABEL=REGEX [--term ...] [--broker NAME]
         How one broker's notes treated each concern over time: for every
         verified note (one broker, or all), hit count and first snippet per
         term. The evidence for the events file's "framing" table — e.g.
         when did "MediaTek" or "land, power, shell" first appear, and in
         the risk boilerplate or in the argument?
"""
from __future__ import annotations

import argparse
import json
import re
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "scripts"))
import db_paths  # noqa: E402

_TEXT_CACHE: dict[int, str] = {}


def _conn() -> sqlite3.Connection:
    c = sqlite3.connect(f"file:{db_paths.db_path('zsxq.db')}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    return c


def pdf_url(file_id: int, name: str) -> str:
    from zsxq_fts import _pdf_url
    return _pdf_url(file_id, name)


def pdf_meta(file_id: int) -> dict | None:
    with _conn() as c:
        r = c.execute("select file_id, name, local_path, create_time, bank, ocr_text from pdf_files "
                      "where file_id = ?", (int(file_id),)).fetchone()
    return dict(r) if r else None


def pdf_text(file_id: int) -> str:
    """Text layer of every page + any cached OCR (image-only notes)."""
    fid = int(file_id)
    if fid in _TEXT_CACHE:
        return _TEXT_CACHE[fid]
    m = pdf_meta(fid) or {}
    txt = ""
    lp = m.get("local_path")
    if lp and Path(lp).exists():
        import fitz
        with fitz.open(lp) as d:
            txt = "\n".join(p.get_text() for p in d)
    txt += "\n" + (m.get("ocr_text") or "")
    _TEXT_CACHE[fid] = txt
    return txt


def _num_re(x: float) -> str:
    """Regex for a number as brokers print it: 75 / 75.0 / 75.00 / 1,250 / 1250."""
    v = float(x)
    if v.is_integer():
        i = int(v)
        body = f"(?:{i:,}|{i})".replace(",", ",?") + r"(?:\.0+)?"
    else:
        s = f"{v:.2f}".rstrip("0")
        whole, frac = s.split(".")
        body = f"(?:{int(whole):,}|{whole})".replace(",", ",?") + r"\." + frac + "0*"
    return r"(?<![\d.,])" + body + r"(?![\d]|\.\d)"


def find_pt(text: str, pt: float) -> str | None:
    """Return a snippet where `pt` appears as a price (currency sign, PT label or 目标价 nearby)."""
    n = _num_re(pt)
    pats = [r"(?:US\$|\$|USD\s?|HK\$|NT\$|RMB\s?|¥|€|£)\s?" + n,
            n + r"\s?(?:美元|港元|元|USD)",
            r"(?:[Pp]rice [Tt]arget|PT|TP|[Tt]arget [Pp]rice|目标价)[^\d]{0,25}" + n]  # OCR often puts the label and the number on separate lines
    for p in pats:
        m = re.search(p, text)
        if m:
            return text[max(0, m.start() - 60): m.end() + 40].replace("\n", " ")
    return None


def numbers_in(s: str) -> list[str]:
    """Numbers worth checking in a bullet: 16.0, 300, 74.0, 413.21, 1,250 (dates and 1-digit counts skipped)."""
    s = re.sub(r"\b20\d\d-\d\d-\d\d\b", " ", s)
    out = []
    for m in re.finditer(r"(?<![\w.])\d[\d,]*(?:\.\d+)?", s):
        t = m.group(0).rstrip(",")
        if re.fullmatch(r"20\d\d", t) or (len(t) == 1):
            continue
        out.append(t)
    return out


def number_in_text(num: str, text: str) -> bool:
    flat = text.replace(",", "")
    n = num.replace(",", "")
    if re.search(r"(?<![\d.])" + re.escape(n) + r"(?![\d])", flat):
        return True
    if "." in n:  # 16.0 printed as 16
        a, b = n.split(".")
        if set(b) == {"0"} and re.search(r"(?<![\d.])" + re.escape(a) + r"(?![\d.])", flat):
            return True
    return False


# ---------------------------------------------------------------------------
def cmd_row(a) -> int:
    m = pdf_meta(a.file_id)
    if not m:
        print(f"file_id {a.file_id} not in zsxq.db", file=sys.stderr)
        return 1
    row = {"date": a.date, "broker": a.broker, "rating": a.rating, "pt": a.pt, "prior_pt": a.prior_pt,
           "ccy": a.ccy, "file_id": int(a.file_id), "pdf_name": m["name"], "pdf_url": pdf_url(a.file_id, m["name"])}
    print(json.dumps(row, ensure_ascii=False, indent=1))
    return 0


def cmd_check(a) -> int:
    rows = json.loads(Path(a.path).read_text())
    bad = 0
    for r in rows:
        m = pdf_meta(r["file_id"])
        probs = []
        if not m:
            probs.append("file_id not in zsxq.db")
        else:
            if not (m["local_path"] and Path(m["local_path"]).exists()):
                probs.append("PDF missing on disk")
            if r.get("pdf_url") != pdf_url(r["file_id"], m["name"]):
                probs.append("pdf_url is not the canonical /zsxq/pdf/<id>/<name> route")
            txt = pdf_text(r["file_id"])
            if len(txt.strip()) < 200:
                probs.append("no text layer and no cached OCR — run ocr_pdf.py --file-id first")
            if find_pt(txt, r["pt"]) is None:
                probs.append(f"PT {r['pt']} not found in PDF")
            if r.get("prior_pt") not in (None, r["pt"]) and find_pt(txt, r["prior_pt"]) is None:
                probs.append(f"prior PT {r['prior_pt']} not found in PDF")
        ok = not probs
        bad += not ok
        print(f"{'✓' if ok else '✗'} {r['date']} {r['broker']:<18} PT {r['pt']:>8g}"
              + ("" if ok else "  — " + "; ".join(probs)))
    print(f"\n{len(rows) - bad}/{len(rows)} rows verified")
    return 1 if bad else 0


_YF: dict[str, object] = {}


def yahoo_pts(ticker: str, date: str, before: int = 3, after: int = 10) -> set[float]:
    """Split-adjusted target and prior target values in Yahoo's analyst history near ``date``."""
    import pandas as pd
    if ticker not in _YF:
        import yfinance as yf
        from pt_ticker_report import load_yf_calls
        spl = yf.Ticker(ticker).splits
        spl.index = spl.index.tz_localize(None)
        _YF[ticker] = load_yf_calls(ticker, spl[spl > 0])
    d, t = _YF[ticker], pd.Timestamp(date)
    w = d[(d["date"] >= t - pd.Timedelta(days=before)) & (d["date"] <= t + pd.Timedelta(days=after))]
    return {round(float(x), 2) for x in pd.concat([w["pt"], w["prior_pt"]]).dropna()}


def source_text(src: dict) -> tuple[str, str]:
    """(text, problem) for one cited source: zsxq PDF (text + cached OCR) or a web page."""
    if src.get("file_id"):
        return pdf_text(src["file_id"]), ""
    from pt_context import web_text
    st, txt = web_text(src["url"])
    return (txt, "") if st == 200 else ("", f"HTTP {st or 'error'} — dead or blocked, cite another source")


def check_item(text: str, srcs: list[dict], ticker: str, date: str) -> tuple[list[str], str]:
    """Numbers in ``text`` not found in any of ``srcs``; and a problem string if a source can't be read."""
    from pt_context import item_kind
    nums = numbers_in(text)
    if all(item_kind(x) == "yahoo" for x in srcs):
        have = yahoo_pts(ticker, date)
        return [n for n in nums if round(float(n.replace(",", "")), 2) not in have], ""
    txts, probs = [], []
    for x in srcs:
        if item_kind(x) == "yahoo":
            continue
        t, p = source_text(x)
        txts.append(t); probs.append(p)
    blob = "\n".join(txts)
    return [n for n in nums if not number_in_text(n, blob)], "; ".join(p for p in probs if p)


def cmd_check_events(a) -> int:
    from pt_context import KINDS, item_kind
    ev = json.loads(Path(a.path).read_text())
    tk = ev.get("ticker", "")
    rows = [(e["date"], it["text"], [it]) for e in ev.get("events", []) for it in e.get("items", [])]
    peak_d = (ev.get("peak") or {}).get("date", "")
    rows += [(peak_d, it["text"], [it]) for it in (ev.get("before_peak") or {}).get("items", [])]
    fr = ev.get("framing") or {}
    for row in fr.get("rows", []):
        for col, cell in zip(fr.get("columns", []), row.get("cells", [])):
            if not cell.get("sources"):
                print(f"· framing · {row['concern']} · {col}: no source (an 'absent' cell needs a zero-hit trace)")
                continue
            rows.append((f"framing · {row['concern']} · {col}", cell["text"], cell["sources"]))
    bad = 0
    for d, text, srcs in rows:
        miss, prob = check_item(text, srcs, tk, d[:10] if d[:4].isdigit() else peak_d)
        kinds = "/".join(sorted({KINDS[item_kind(x)] for x in srcs}))
        lab = ", ".join(x.get("label", "?") for x in srcs)
        ok = not miss and not prob
        bad += not ok
        print(f"{'✓' if ok else '✗'} {d} [{kinds}] {lab}" + (f"  — not in source: {', '.join(miss)}" if miss else "")
              + (f"  — {prob}" if prob else ""))
    print(f"\n{bad} bullet(s) with a number not found in its source or an unreadable source")
    return 1 if bad else 0


def cmd_trace(a) -> int:
    rows = json.loads(Path(a.path).read_text())
    terms = [t.split("=", 1) if "=" in t else (t, re.escape(t)) for t in a.term]
    seen = set()
    for r in sorted(rows, key=lambda r: r["date"]):
        if (a.broker and r["broker"] != a.broker) or r["file_id"] in seen:
            continue
        seen.add(r["file_id"])
        txt = pdf_text(r["file_id"])
        print(f"\n=== {r['date']}  {r['broker']}  PT {r.get('prior_pt') or '–'} → {r['pt']}  ({len(txt):,} chars)")
        for label, rx in terms:
            ms = list(re.finditer(rx, txt, re.I))
            snip = txt[max(0, ms[0].start() - 140): ms[0].end() + 160].replace("\n", " ") if ms else ""
            print(f"  {label}: {len(ms)}" + (f"  | {snip}" if ms else ""))
    return 0


def cmd_scan(a) -> int:
    import fitz
    pat = re.compile("|".join(re.escape(t) if not t.isupper() else rf"\b{re.escape(t)}\b" for t in a.terms))
    with _conn() as c:
        rows = c.execute("select file_id, name, local_path, create_time, bank, ocr_text from pdf_files "
                         "where local_path is not null and create_time >= ? order by create_time",
                         (a.since,)).fetchall()
    hits = []
    for i, r in enumerate(rows):
        try:
            with fitz.open(r["local_path"]) as d:
                txt = "\n".join(p.get_text() for p in d)
        except Exception:
            txt = ""
        txt += "\n" + (r["ocr_text"] or "")
        ms = list(pat.finditer(txt))
        if ms:
            ctx = [txt[max(0, m.start() - 120): m.end() + 220].replace("\n", " ") for m in ms]
            pts = [c_ for c_ in ctx if re.search(r"[Pp]rice [Tt]arget|\bPT\b|目标价|[Tt]arget", c_)]
            hits.append({"file_id": r["file_id"], "date": r["create_time"][:10], "bank": r["bank"],
                         "name": r["name"], "hits": len(ms), "pt_snippets": pts[:4],
                         "pdf_url": pdf_url(r["file_id"], r["name"])})
        if i % 250 == 0:
            print(f"  scanned {i}/{len(rows)} · {len(hits)} with hits", file=sys.stderr, flush=True)
    hits.sort(key=lambda h: (-h["hits"], h["date"]))
    for h in hits:
        print(f"{h['file_id']}  {h['date']}  {h['bank'] or '-':<16} hits={h['hits']:<3} {h['name'][:90]}")
        for s in h["pt_snippets"][:2]:
            print(f"      … {s[:220]}")
    if a.out:
        Path(a.out).write_text(json.dumps(hits, ensure_ascii=False, indent=1))
    return 0


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = ap.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("scan"); s.add_argument("terms", nargs="+"); s.add_argument("--since", default="2020-01-01")
    s.add_argument("--out")
    r = sub.add_parser("row"); r.add_argument("file_id", type=int); r.add_argument("--date", required=True)
    r.add_argument("--broker", required=True); r.add_argument("--pt", type=float, required=True)
    r.add_argument("--prior-pt", type=float); r.add_argument("--rating"); r.add_argument("--ccy", default="USD")
    c = sub.add_parser("check"); c.add_argument("path")
    e = sub.add_parser("check-events"); e.add_argument("path")
    t = sub.add_parser("trace"); t.add_argument("path"); t.add_argument("--broker")
    t.add_argument("--term", action="append", required=True, help="LABEL=REGEX (case-insensitive), or a plain word")
    a = ap.parse_args()
    return {"scan": cmd_scan, "row": cmd_row, "check": cmd_check, "check-events": cmd_check_events, "trace": cmd_trace}[a.cmd](a)


if __name__ == "__main__":
    raise SystemExit(main())
