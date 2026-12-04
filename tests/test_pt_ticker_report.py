"""Unit tests for scripts/pt_ticker_report.py (no network, no DB)."""
import sys
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import pt_ticker_report as tr  # noqa: E402


def _px(values, start="2025-01-01"):
    return pd.Series(values, index=pd.bdate_range(start, periods=len(values)), dtype=float)


def test_prev_close_is_strictly_before_call_date():
    px = _px([10, 11, 12])  # Jan 1, 2, 3
    assert tr.prev_close(px, pd.Timestamp("2025-01-03")) == 11
    assert tr.prev_close(px, pd.Timestamp("2025-01-01")) is None


def test_cross_check_statuses():
    ver = pd.DataFrame({"date": pd.to_datetime(["2026-03-05", "2026-03-05", "2026-06-01"]),
                        "broker": ["Bernstein", "UBS", "Citi"], "pt": [525.0, 475.0, 500.0]})
    yfc = pd.DataFrame({"date": pd.to_datetime(["2026-03-09", "2026-03-06"]),
                        "broker": ["Bernstein", "UBS"], "pt": [525.0, 490.0]})
    xc = tr.cross_check(ver, yfc)
    assert list(xc["status"]) == ["match", "different PT", "not in yfinance"]
    assert xc.loc[0, "lag_days"] == 4


def _bench(n):
    return {s: _px(np.linspace(100, 110, n)) for s in tr.BENCHES.values()}


def test_score_touch_needs_full_window_and_drops_implausible():
    n = 400  # ~1.5 calendar years of business days
    px = _px(np.linspace(100, 160, n))
    calls = pd.DataFrame({
        "date": [px.index[5], px.index[-30], px.index[5]],
        "broker": ["A", "B", "C"], "rating": ["Buy"] * 3,
        "pt": [120.0, 1000.0, 400.0], "prior_pt": [np.nan] * 3, "layer": ["yfinance"] * 3,
    })
    tr.DROPPED.clear()
    sc = tr.score(calls, px, _bench(n))
    # Call C implies +296% → dropped as a data error; call B implies ~+540% → dropped too.
    assert len(tr.DROPPED) == 2 and list(sc["broker"]) == ["A"]
    a = sc.iloc[0]
    assert a["touched_12m"] == 1.0 and a["window_complete"]
    assert a["days_to_touch"] > 0 and a["ret_12m"] > 0


def test_score_recent_call_has_no_touch_stat():
    n = 120
    px = _px(np.linspace(100, 130, n))
    calls = pd.DataFrame({"date": [px.index[10]], "broker": ["A"], "rating": ["Buy"], "pt": [120.0],
                          "prior_pt": [np.nan], "layer": ["PDF-verified"]})
    sc = tr.score(calls, px, _bench(n))
    r = sc.iloc[0]
    assert np.isnan(r["touched_12m"]) and not r["window_complete"]
    assert r["days_to_touch"] is not None  # still shown in the call table
    assert np.isnan(r["ret_12m"]) and not np.isnan(r["ret_3m"])
