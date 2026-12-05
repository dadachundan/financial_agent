"""Local volatility dashboard; render saved snapshots or an explicit demo."""
import argparse
from pathlib import Path

import pandas as pd
from flask import Flask, render_template
from volatility_tracker import DEFAULT_TICKERS, GROUPS, read_history

ROOT = Path(__file__).resolve().parent


def create_app(csv_path=ROOT / 'volatility_history.csv', demo=False):
    app = Flask(__name__)

    @app.get('/')
    def index():
        error = None
        rows = []
        if demo:
            for i, symbol in enumerate(DEFAULT_TICKERS):
                spot = 100 + i * 17
                hv = .16 + (i % 8) * .065
                iv = hv * (1.1 + (i % 3) * .12)
                pct = 30 + (i * 7) % 65
                move = iv * (30 / 365) ** .5
                rows.append(dict(ticker=symbol, date='Illustrative', spot=spot,
                    hv20=hv, iv30=iv, iv_hv_ratio=iv/hv, iv_percentile=pct,
                    iv_history_n=100, move30_pct=move, move30_usd=spot*move,
                    iv7=iv*(1.15-i%3*.1), iv90=iv*1.08,
                    iv7_iv30=1.15-i%3*.1, median_iv30=iv/.95,
                    iv_median_ratio=.95, iv_change_daily=(i%5-2)*.3,
                    iv_change_weekly=(i%7-2)*1.2))
        else:
            try:
                history = read_history(Path(csv_path))
                if not history.empty:
                    history = history.sort_values('date').drop_duplicates('ticker', keep='last')
                    rows = history.astype(object).where(pd.notna(history), None).to_dict('records')
            except (ValueError, OSError) as exc:
                error = f'Cannot read snapshot history: {exc}'
        for row in rows:
            row['group'] = next((g for g, symbols in GROUPS.items() if row['ticker'] in symbols), 'Other')
        return render_template('volatility_monitor.html', rows=rows, demo=demo, error=error)

    return app


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--csv', type=Path, default=ROOT / 'volatility_history.csv')
    parser.add_argument('--demo', action='store_true')
    parser.add_argument('--export', type=Path, help='Write a standalone HTML page and exit')
    parser.add_argument('--port', type=int, default=5002)
    args = parser.parse_args()
    app = create_app(args.csv, args.demo)
    if args.export:
        with app.test_client() as client:
            args.export.write_bytes(client.get('/').data)
        print(args.export.resolve())
    else:
        app.run(host='127.0.0.1', port=args.port, debug=False)
