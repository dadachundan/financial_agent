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
    assert "**stated concern:** Cited for the cut. ([GS, 2026-11-18](http://h/zsxq/pdf/1/a.pdf))" in md
    assert tr.framing_md(None) == []
