"""Unit tests for scripts/pt_accuracy.py pure helpers (no network, no DB)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pt_accuracy as pa  # noqa: E402


@pytest.mark.parametrize("raw,bucket", [
    ("Buy", "Bull"), ("Overweight", "Bull"), ("Buy / Top Pick (A)", "Bull"),
    ("Outperform (A)", "Bull"), ("Equal-weight", "Neutral"), ("Market-Perform (H)", "Neutral"),
    ("Hold", "Neutral"), ("Underweight", "Bear"), ("Reduce", "Bear"),
    ("Not Rated", None), (None, None),
])
def test_rating_bucket(raw, bucket):
    assert pa.rating_bucket(raw) == bucket


def test_market_of():
    assert pa.market_of("NVDA") == ("US", "^GSPC")
    assert pa.market_of("0700.HK") == ("Hong Kong", "^HSI")
    assert pa.market_of("600519.SS")[0] == "China A"
    assert pa.market_of("XYZ.ZZ") == ("Other", None)


def _series(values, start="2026-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def test_split_factor_after_only_counts_later_splits():
    splits = pd.Series([2.0, 5.0], index=pd.to_datetime(["2026-01-05", "2026-03-01"]))
    assert pa.split_factor_after(splits, pd.Timestamp("2026-01-01")) == 10.0
    assert pa.split_factor_after(splits, pd.Timestamp("2026-02-01")) == 5.0
    assert pa.split_factor_after(splits, pd.Timestamp("2026-04-01")) == 1.0
    assert pa.split_factor_after(pd.Series(dtype=float), pd.Timestamp("2026-01-01")) == 1.0


def test_close_on_or_before_respects_gap():
    px = _series([10, 11, 12])  # Jan 1, 2, 5 (bdays)
    assert pa.close_on_or_before(px, pd.Timestamp("2026-01-04")) == 11
    assert pa.close_on_or_before(px, pd.Timestamp("2026-02-01")) is None  # >7d stale
    assert pa.close_on_or_before(px, pd.Timestamp("2025-12-01")) is None


def test_score_call_bullish_target():
    # 200 business days: price climbs 100 → 140 linearly
    px = _series(np.linspace(100, 140, 200))
    bench = _series(np.linspace(100, 110, 200))
    d0 = px.index[0]
    m = pa.score_call(px, bench, d0, 91, 100.0, 130.0)
    assert m["implied"] == pytest.approx(0.30)
    assert m["realized"] > 0 and m["excess"] < m["realized"]
    assert m["direction_hit"] == 1.0
    assert m["touched"] == 0.0  # 91 cal days ≈ 65 bdays → ~113, below 130
    assert m["on_pace"] == 1.0  # needs 30% * 91/365 ≈ 7.5%


def test_score_call_bearish_target_and_horizon_not_reached():
    px = _series(np.linspace(100, 80, 100))
    d0 = px.index[0]
    m = pa.score_call(px, None, d0, 91, 100.0, 90.0)  # ~87 by day 91
    assert m["direction_hit"] == 1.0 and m["touched"] == 1.0 and np.isnan(m["excess"])
    assert pa.score_call(px, None, d0, 182, 100.0, 85.0) is None  # not enough history


def test_score_call_small_upside_skips_direction():
    px = _series(np.linspace(100, 90, 120))
    m = pa.score_call(px, None, px.index[0], 91, 100.0, 102.0)
    assert np.isnan(m["direction_hit"])


def test_dedupe_calls_keeps_earliest_within_window():
    df = pd.DataFrame({
        "company_ticker": ["A", "A", "A", "A"],
        "research_institute": ["GS", "GS", "GS", "MS"],
        "price_target": [10.0, 10.0, 10.0, 10.0],
        "rating_bucket": ["Bull"] * 4,
        "report_date": pd.to_datetime(["2026-03-01", "2026-03-10", "2026-05-01", "2026-03-02"]),
    })
    out = pa.dedupe_calls(df)
    assert len(out) == 3
    assert pd.Timestamp("2026-03-10") not in set(out["report_date"])


def test_spearman_needs_five_points():
    assert np.isnan(pa.spearman(pd.Series([1, 2]), pd.Series([1, 2])))
    assert pa.spearman(pd.Series(range(6)), pd.Series(range(6))) == pytest.approx(1.0)
