# Volatility monitor

Install dependencies with `pip install flask yfinance pandas numpy pandas_market_calendars`.

Open `volatility_preview.html` directly for a self-contained illustrative dashboard and calculator.

Run `python volatility_monitor.py --demo` to serve the demo on http://127.0.0.1:5002.
Run `python volatility_monitor.py` to display the latest saved observation for each ticker.
Use `--csv /path/to/history.csv` to select another history file, or `--export output.html` to export a standalone snapshot.

Collect with `python volatility_tracker.py` or specify symbols, such as `python volatility_tracker.py TEM NVDA QQQ`.
Collection persists only 20–180 minutes after the NYSE close on that trading day, accounting for early closes and holidays.
Use `python volatility_tracker.py TEM --preview` to fetch indicative values outside that window without saving.
The dashboard's reload button rereads saved data; it does not collect data. Collection is manual; no background schedule is installed.

The tracker supports 19 default assets, with 7/30/90-day ATM IV and backwards-compatible loading of the original CSV schema. IV percentiles require 60 valid prior observations; unavailable values appear as “Building history.”
Every row displays its own session date so older observations remain identifiable. Demo data is never written into the history CSV.
Yahoo options quotes may be stale or delayed. Live retrieval has not been verified as part of the dashboard implementation.

Daily and weekly IV changes use the exact previous and fifth previous NYSE sessions, expressed in percentage points. Missing reference sessions remain unavailable. Historical median ratios require 60 prior observations. Missing expiry brackets produce unavailable IV7 or IV90 without discarding valid IV30.

## Interactive risk dashboard

Install `pip install -r requirements-volatility.txt`, then run:

```sh
streamlit run volatility_dashboard.py --server.port 5002 --server.address 127.0.0.1
```

The dashboard starts in clearly labeled synthetic demo mode. Choose Saved CSV to use collected history. Filters control the asset universe and exact snapshot session; missing observations are never carried forward. Six maturities (7, 14, 30, 60, 90 and 180 calendar days) support absolute and normalized curves, heatmaps, historical series, forward variance estimates, and daily-change threshold flags. Percentile heatmaps require 60 prior observations for each asset and maturity.

The default collector universe contains 53 assets. Option-chain results are cached within each ticker collection across maturities, with up to three attempts and exponential backoff for explicit rate-limit errors. Failed maturities remain missing. This is not a persistent market-data cache. Collect once per session; the dashboard never requests Yahoo data. Live retrieval has not been validated.

Use `python volatility_tracker.py --sqlite db/volatility.db` to also mirror successful snapshots to SQLite, keyed by session and ticker. CSV remains the dashboard source. Original CSV schemas load with blank new maturity columns.

Upload an event CSV with `date,event,ticker` columns (ISO dates; `ALL` for macro events). The event timeline uses the same calendar-day origin as forward intervals. No external event feed or predictive signal is configured. Negative forward variance differences are unavailable, never silently clamped to zero.
