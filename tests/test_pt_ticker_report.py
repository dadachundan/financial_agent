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


def test_merge_calls_swaps_matched_yahoo_row_for_pdf_row():
    ver = pd.DataFrame({"date": pd.to_datetime(["2026-03-05", "2026-03-05", "2026-06-01"]),
                        "broker": ["Bernstein", "UBS", "Citi"], "pt": [525.0, 475.0, 500.0],
                        "layer": "PDF-verified"})
    yfc = pd.DataFrame({"date": pd.to_datetime(["2026-03-09", "2026-03-06", "2026-01-02"]),
                        "broker": ["Bernstein", "UBS", "Bernstein"], "pt": [525.0, 490.0, 520.0],
                        "prior_pt": [500.0, np.nan, np.nan], "layer": "yfinance"})
    m = tr.merge_calls(yfc, ver)
    assert len(m) == 5  # Bernstein 525 counted once, as the PDF row
    b = m[(m["broker"] == "Bernstein") & (m["pt"] == 525.0)]
    assert list(b["layer"]) == ["PDF-verified"]
    assert b["prior_pt"].iloc[0] == 500.0  # Yahoo's prior target carried over
    assert (m["layer"] == "yfinance").sum() == 2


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


def test_period_label_halves_and_quarters():
    d = ["2025-06-30", "2025-07-01", "2026-11-18"]
    assert list(tr.period_label(d, "H")) == ["2025 H1", "2025 H2", "2026 H2"]
    assert list(tr.period_label(d, "Q")) == ["2025 Q2", "2025 Q3", "2026 Q4"]


def _sc(rows):
    cols = ["date", "broker", "pt", "prior_pt", "implied", "ret_12m", "touched_12m", "vs_pt_today"]
    return pd.DataFrame(rows, columns=cols)


def test_cohort_table_uses_only_complete_windows():
    px = _px(np.linspace(100, 200, 400), start="2025-01-01")
    sc = _sc([["2025-02-03", "A", 120, None, 0.2, 0.5, 1.0, 0.1],
              ["2025-03-03", "B", 130, None, 0.3, np.nan, np.nan, -0.1],
              ["2025-08-01", "C", 150, None, 0.1, np.nan, np.nan, -0.2]])
    coh = tr.cohort_table(sc, px, pd.Timestamp("2025-01-01"))
    assert [c["period"] for c in coh] == ["2025 H1", "2025 H2"]
    h1 = coh[0]
    assert h1["calls"] == 2 and h1["n_12m"] == 1 and h1["ret_12m"] == 0.5 and h1["touched_12m"] == 1.0
    assert np.isnan(coh[1]["ret_12m"]) and coh[1]["stock_move"] > 0


def test_revisions_and_since_peak_count_raises_and_cuts():
    vals = np.r_[np.linspace(100, 150, 150), np.linspace(150, 90, 100)]
    px = _px(vals, start="2026-01-01")
    peak = px.idxmax()
    after = (peak + pd.Timedelta(days=10)).date().isoformat()
    sc = _sc([["2026-02-02", "A", 160, 150, 0, np.nan, np.nan, 0],   # raise, before peak
              [after, "B", 170, 160, 0, np.nan, np.nan, 0],          # raise after peak
              [after, "C", 120, 150, 0, np.nan, np.nan, 0],          # cut after peak
              [after, "D", 150, 150.2, 0, np.nan, np.nan, 0],        # within ±0.5% → held
              [after, "E", 150, None, 0, np.nan, np.nan, 0]])        # no prior → ignored
    rev = tr.revisions(sc, px, pd.Timestamp("2026-01-01"))
    assert sum(r["raises"] for r in rev) == 2 and sum(r["cuts"] for r in rev) == 1
    assert any(r["largest_cut"] == "C $150→$120" for r in rev)
    pk = tr.since_peak(sc, px)
    assert (pk["raises"], pk["cuts"], pk["unchanged"]) == (1, 1, 1) and pk["drawdown"] < 0


def test_broker_colors_pdf_brokers_first_then_busiest():
    sc = pd.DataFrame({"broker": ["X"] * 5 + ["Y"] * 3 + ["A"] * 1 + ["Z"] * 2})
    ver = pd.DataFrame({"broker": ["A"]})
    c = tr.broker_colors(sc, ver, n=3)
    assert list(c) == ["A", "X", "Y"] and len(set(c.values())) == 3


def test_follow_stats_splits_by_prior_move():
    vals = np.r_[np.linspace(100, 200, 200), np.linspace(200, 120, 200)]
    px = _px(vals, start="2024-01-01")
    up_day, down_day = px.index[150], px.index[350]
    sc = _sc([[up_day.date().isoformat(), "A", 220, 200, 0, np.nan, np.nan, 0],    # raise after a rise
              [up_day.date().isoformat(), "B", 230, 200, 0, np.nan, np.nan, 0],    # raise after a rise
              [down_day.date().isoformat(), "C", 150, 200, 0, np.nan, np.nan, 0],  # cut after a fall
              [down_day.date().isoformat(), "D", 210, 200, 0, np.nan, np.nan, 0]]) # raise after a fall
    f = tr.follow_stats(sc, px)
    up, dn = f["rows"]
    assert up["calls"] == 2 and up["raise"] == 1.0
    assert dn["calls"] == 2 and dn["cut"] == 0.5 and dn["raise"] == 0.5
    assert f["n"] == 4


def test_above_price_stats_by_rating_and_below_outcomes():
    sc = pd.DataFrame({"date": ["2020-01-02", "2020-02-03", "2020-03-02", "2026-11-02"],
                       "broker": list("ABCD"), "rating": ["Buy", "Buy", "Neutral", "Neutral"],
                       "pt": [120, 130, 90, 80], "p0": [100, 100, 100, 100],
                       "implied": [0.2, 0.3, -0.1, -0.2], "ret_12m": [0.1, 0.2, 0.15, np.nan],
                       "vs_pt_today": [0, 0, 0, 0.1]})
    a = tr.above_price_stats(sc)
    assert a["above"] == 0.5 and a["n_below"] == 2 and a["below_neutral"] == 2
    assert a["below_done"] == 1 and a["below_done_rose"] == 1.0
    assert [r["calls"] for r in a["rows"]] == [2, 2, 0]  # no unrecognised ratings → no extra row
    assert len(a["below_open"]) == 1 and a["below_open"][0]["broker"] == "D"


def test_within_period_ic_ignores_the_common_trend():
    # Two quarters; in each, a big uptrend lifts every call, but within the quarter more upside
    # always means more return -> same-quarter IC = +1 even though raw levels differ wildly.
    rows = []
    for q, base in (("2025-01-15", 0.5), ("2025-04-15", -0.3)):
        for i, imp in enumerate([0.05, 0.10, 0.20, 0.30]):
            rows.append({"date": q, "implied": imp, "ret_12m": base + i * 0.05})
    s = pd.DataFrame(rows)
    r = tr.within_period_ic(s)
    assert r["wq_n"] == 2 and r["wq_pos"] == 1.0 and abs(r["wq_ic_12m"] - 1.0) < 1e-9
    assert tr.within_period_ic(s.iloc[:3])["wq_n"] == 0  # fewer than 4 calls in the quarter
