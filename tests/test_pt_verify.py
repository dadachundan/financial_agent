"""Unit tests for scripts/pt_verify.py and the generic bits of pt_ticker_report (no network, no DB)."""
import sys
from pathlib import Path

import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pt_ticker_report as tr  # noqa: E402
import pt_verify as pv  # noqa: E402


def test_find_pt_matches_printed_forms():
    assert pv.find_pt("12m Price Target: $75.00 Price: $77.84", 75)
    assert pv.find_pt("TEM UNPF $35.00 Exhibit 1", 35)
    assert pv.find_pt("目标价 1,250 美元", 1250)
    assert pv.find_pt("raise our PT to US$1250 from", 1250)
    assert pv.find_pt("price target of $16.5", 16.5)


def test_find_pt_rejects_bare_or_partial_numbers():
    assert pv.find_pt("revenue grew 75% to 175 million", 75) is None
    assert pv.find_pt("target $375", 75) is None
    assert pv.find_pt("target $75.50", 75) is None


def test_numbers_in_skips_dates_years_and_single_digits():
    s = "On 2026-09-21 Goldman set $75 vs $77.84; ~$7,500 from $3,200 by 2028, top 5 customers ~59%."
    assert pv.numbers_in(s) == ["75", "77.84", "7,500", "3,200", "59"]


def test_number_in_text_handles_commas_and_trailing_zeros():
    txt = "rate of ~$7500 (up from 3,200); guide 16 bn"
    assert pv.number_in_text("7,500", txt)
    assert pv.number_in_text("3200", txt)
    assert pv.number_in_text("16.0", txt)
    assert not pv.number_in_text("75", txt)


def test_split_note():
    assert tr.split_note(pd.Series(dtype=float)) == ""
    s = pd.Series([10.0], index=pd.to_datetime(["2024-07-15"]))
    assert tr.split_note(s) == " (pre-July-2024 targets divided by 10 for the 10-for-1 split)"


def test_set_sector_updates_benchmarks():
    old = dict(tr.SECTOR)
    try:
        tr.set_sector("XLV", "Health Care Select Sector SPDR ETF")
        assert tr.BENCHES["sector"] == "XLV" and tr.SECTOR["short"] == "XLV"
        tr.set_sector("^XBI", "SPDR S&P Biotech ETF")
        assert tr.SECTOR["short"] == "XBI"
    finally:
        tr.set_sector(old["sym"], old["label"], old["short"])


def test_framing_md_renders_cited_cells():
    fr = {"title": "How X's framing changed", "summary": "s",
          "columns": ["Before", "After"],
          "rows": [{"concern": "Power", "cells": [
              {"stance": "absent", "text": "Not in the notes.", "sources": []},
              {"stance": "concern", "text": "Cited for the cut.",
               "sources": [{"label": "GS, 2026-11-18", "pdf_url": "http://h/zsxq/pdf/1/a.pdf"}]}]}]}
    md = "\n".join(tr.framing_md(fr))
    assert "### How X's framing changed" in md
    assert "| Concern | Before | After |" in md
    assert "**stated concern:** Cited for the cut. (Broker note: [GS, 2026-11-18](http://h/zsxq/pdf/1/a.pdf))" in md
    assert tr.framing_md(None) == []


def test_item_kind_labels_each_source_type():
    from pt_context import item_kind
    assert item_kind({"file_id": "1"}) == "pdf"
    assert item_kind({"url": "https://finance.yahoo.com/quote/TEM/analysis/"}) == "yahoo"
    assert item_kind({"url": "https://finance.yahoo.com/news/some-story.html"}) == "news"
    assert item_kind({"url": "https://www.sec.gov/Archives/edgar/data/1/x.htm"}) == "filing"
    assert item_kind({"url": "https://www.fool.com/x/", "kind": "call"}) == "call"


def test_holder_rows_estimate_the_change_and_its_price():
    import pandas as pd
    from pt_holders import holder_rows, mark_duplicates, insider_rows, insider_summary
    px = pd.Series([10.0, 20.0, 30.0], index=pd.to_datetime(["2026-07-15", "2026-08-15", "2026-09-15"]))
    df = pd.DataFrame({"Date Reported": pd.to_datetime(["2026-09-30", "2026-09-30", "2026-09-30"]),
                       "Holder": ["A", "B", "C"], "pctHeld": [0.05, 0.02, 0.02],
                       "Shares": [110, 90, 90], "Value": [1, 1, 1], "pctChange": [0.10, -0.10, -0.10]})
    rows = mark_duplicates(holder_rows(df, px))
    assert rows[0]["shares_change"] == 10 and rows[0]["est_price"] == 20.0   # quarter average close
    assert rows[1]["shares_change"] == -10
    assert rows[2]["dup_of"] == "B" and rows[0]["dup_of"] is None
    ins = pd.DataFrame({"Shares": [100, 50, 1000], "Value": [6000, 0, 0], "URL": "",
                        "Text": ["Sale at price 55.00 - 65.00 per share.", "Purchase at price 40.00 per share.",
                                 "Stock Award(Grant) at price 0.00 per share."],
                        "Insider": ["DOE JANE", "ROE RICH", "DOE JANE"], "Position": ["CEO", "Director", "CEO"],
                        "Transaction": "", "Start Date": pd.to_datetime(["2026-11-20", "2026-10-01", "2026-11-02"]),
                        "Ownership": ["I", "D", "D"]})
    r = insider_rows(ins, pd.Timestamp("2026-01-01"))
    assert [x["side"] for x in r] == ["sell", "buy"]                     # award dropped, newest first
    assert r[0]["avg_price"] == 60.0 and r[0]["price_hi"] == 65.0 and r[1]["avg_price"] == 40.0
    s = insider_summary(r)
    assert s["sell"]["shares"] == 100 and s["buy"]["n"] == 1 and s["sellers"][0]["insider"] == "Doe Jane"
