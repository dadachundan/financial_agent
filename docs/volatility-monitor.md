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

The supplied tracker is preserved unchanged. IV percentiles require 60 valid prior observations; unavailable values appear as “Building history.”
Every row displays its own session date so older observations remain identifiable. Demo data is never written into the history CSV.
Yahoo options quotes may be stale or delayed. Live retrieval has not been verified as part of the dashboard implementation.
