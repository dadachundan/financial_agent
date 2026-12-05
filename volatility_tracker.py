#!/usr/bin/env python3
"""Daily US equity/ETF volatility tracker. All stored volatilities are decimals.

Run after the NYSE regular close, ideally 16:30 ET. Preview never writes.
Yahoo option quotes/IVs are indicative and may be delayed or stale.
"""
from __future__ import annotations

import argparse
import time
from datetime import date, datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import numpy as np
import pandas as pd

NY = ZoneInfo('America/New_York')
GROUPS = {'Broad market': ['SPY', 'QQQ', 'IWM'], 'Semiconductors': ['SMH', 'SOXX'],
          'Technology': ['XLK'], 'Financials': ['XLF'], 'Healthcare': ['XLV'],
          'Biotechnology': ['XBI'], 'Consumer discretionary': ['XLY'],
          'Energy': ['XLE'], 'Gold': ['GLD'], 'Treasury bonds': ['TLT'],
          'AI and platforms': ['MSFT', 'META', 'GOOGL', 'AMZN', 'TEM', 'TSLA', 'PLTR', 'ORCL'],
          'Chip stocks': ['NVDA', 'MU', 'AVGO', 'AMD', 'INTC', 'QCOM', 'ARM', 'TSM', 'ASML', 'AMAT', 'LRCX', 'KLAC', 'MRVL', 'ADI', 'TXN', 'NXPI', 'ON'],
          'Optical and networking': ['COHR', 'LITE', 'CIEN', 'ANET', 'CSCO'],
          'Software': ['CRM', 'ADBE', 'NOW', 'SNOW', 'DDOG', 'CRWD', 'PANW', 'NET', 'ZS', 'MDB']}
DEFAULT_TICKERS = [symbol for group in GROUPS.values() for symbol in group]
TARGET_DAYS = 30
MIN_PERCENTILE_OBS = 60
FIELDS = ['date', 'ticker', 'snapshot_utc', 'spot', 'hv20', 'iv30',
          'iv_hv_ratio', 'iv_percentile', 'iv_history_n', 'move30_pct',
          'move30_usd', 'expiry_near', 'expiry_far', 'iv_near', 'iv_far']

BASE_FIELDS = FIELDS.copy()
FIELDS += ['iv7', 'iv90', 'iv7_iv30', 'median_iv30', 'iv_median_ratio',
           'iv_change_daily', 'iv_change_weekly']

FIELDS += ['iv14', 'iv60', 'iv180']

def hv20(adjusted_close: pd.Series) -> float:
    """Sample standard deviation of 20 log returns, annualized on 252 sessions."""
    close = pd.to_numeric(adjusted_close, errors='coerce').tail(21)
    if len(close) != 21 or not np.isfinite(close).all() or (close <= 0).any():
        raise ValueError('Need 21 valid consecutive adjusted closes')
    return float(np.log(close).diff().dropna().std(ddof=1) * np.sqrt(252))


def atm_iv(calls: pd.DataFrame, puts: pd.DataFrame, spot: float) -> float:
    """Approximate spot-ATM IV by interpolating nearby strikes in log-moneyness.

    Median call/put IV at each strike; require valid two-sided quotes, relative
    spread <= 50%, IV > 1% and <= 500%, and strike within 10% of spot.
    No extrapolation: require strikes bracketing spot (or an exact ATM strike).
    """
    cols = ['strike', 'bid', 'ask', 'impliedVolatility']
    df = pd.concat([calls[cols], puts[cols]], ignore_index=True)
    df = df.apply(pd.to_numeric, errors='coerce').replace([np.inf, -np.inf], np.nan).dropna()
    mid = (df.bid + df.ask) / 2
    valid = ((df.bid > 0) & (df.ask >= df.bid) &
             ((df.ask - df.bid) / mid <= 0.50) &
             (df.impliedVolatility > 0.01) & (df.impliedVolatility <= 5.0) &
             (abs(df.strike / spot - 1) <= 0.10))
    iv = df.loc[valid].groupby('strike').impliedVolatility.median().sort_index()
    if iv.empty or iv.index.min() > spot or iv.index.max() < spot:
        raise ValueError('No valid ATM strike bracket after quote filters')
    x = np.log(iv.index.to_numpy(dtype=float) / spot)
    return float(np.interp(0.0, x, iv.to_numpy()))


def interpolate_iv(d1: int, iv1: float, d2: int, iv2: float, target: int = 30) -> float:
    """Interpolate total variance (IV squared times calendar maturity)."""
    if not (0 < d1 <= target <= d2 and iv1 > 0 and iv2 > 0):
        raise ValueError('Invalid IV maturity bracket')
    if d1 == d2:
        return iv1
    weight = (target - d1) / (d2 - d1)
    return float(np.sqrt(((1-weight)*d1*iv1**2 + weight*d2*iv2**2) / target))


def constant_maturity_iv(ticker, spot: float, session: date, target: int = 30, cache=None) -> tuple:
    """Use nearest valid expiries bracketing the target maturity; no extrapolation."""
    dates = [(date.fromisoformat(e) - session, e) for e in ticker.options]
    candidates = [(delta.days, e) for delta, e in dates if 1 <= delta.days <= max(60, target + 60)]
    near = sorted((x for x in candidates if x[0] <= target), reverse=True)
    far = sorted(x for x in candidates if x[0] >= target)
    cache = {} if cache is None else cache
    errors = []

    def first_valid(candidates):
        for days, exp in candidates:
            if exp not in cache:
                try:
                    for attempt in range(3):
                        try:
                            chain = ticker.option_chain(exp)
                            break
                        except Exception as exc:
                            if attempt == 2 or not any(word in str(exc).lower() for word in ('429', 'rate limit', 'too many')):
                                raise
                            time.sleep(2 ** (attempt + 1))
                    cache[exp] = atm_iv(chain.calls, chain.puts, spot)
                except Exception as exc:
                    cache[exp] = None
                    errors.append(f'{exp}: {exc}')
            if cache[exp] is not None:
                return days, exp, cache[exp]
        return None

    a, b = first_valid(near), first_valid(far)
    if a is None or b is None:
        detail = '; '.join(errors[:3])
        raise ValueError(f'No valid expiries bracketing {target} days. ' + detail)
    d1, e1, iv1 = a
    d2, e2, iv2 = b
    return interpolate_iv(d1, iv1, d2, iv2, target), e1, e2, iv1, iv2


def percentile(current: float, history: pd.DataFrame, ticker: str, session: date) -> tuple:
    """Strictly-below percentile of prior observations, no lookahead or today."""
    if history.empty:
        return np.nan, 0
    dates = pd.to_datetime(history['date'], errors='coerce').dt.date
    mask = ((history['ticker'] == ticker) & (dates < session) &
            (dates >= session - timedelta(days=365)))
    subset = history.loc[mask].sort_values('date').drop_duplicates('date', keep='last').tail(252)
    values = pd.to_numeric(subset['iv30'], errors='coerce').dropna()
    values = values[np.isfinite(values) & (values > 0)]
    n = len(values)
    return (float((values < current).mean() * 100) if n >= MIN_PERCENTILE_OBS else np.nan), n


def latest_completed_session(now: datetime):
    """Use actual exchange calendar, including holidays and early closes."""
    import pandas_market_calendars as mcal
    schedule = mcal.get_calendar('NYSE').schedule(
        start_date=now.date()-timedelta(days=15), end_date=now.date())
    completed = schedule[schedule.market_close <= pd.Timestamp(now)]
    if completed.empty:
        raise RuntimeError('No completed session in the last 15 days')
    return completed.index[-1].date(), completed.market_close.iloc[-1].to_pydatetime()


def collect(symbol: str, session: date, history: pd.DataFrame) -> dict:
    import yfinance as yf
    ticker = yf.Ticker(symbol)
    prices = ticker.history(period='3mo', interval='1d', auto_adjust=False, actions=False)
    if prices.empty:
        raise ValueError('No price history returned')
    dates = prices.index.tz_convert(NY).date if prices.index.tz is not None else prices.index.date
    prices = prices.loc[dates <= session]
    if prices.empty or prices.index[-1].date() != session:
        raise ValueError('Latest daily close unavailable for requested session')
    spot = float(prices['Close'].iloc[-1])
    if not np.isfinite(spot) or spot <= 0:
        raise ValueError('Invalid spot price')
    hv = hv20(prices['Adj Close'])
    chain_cache = {}
    iv, e1, e2, iv1, iv2 = constant_maturity_iv(ticker, spot, session, cache=chain_cache)
    pct, n = percentile(iv, history, symbol, session)
    move = iv * np.sqrt(TARGET_DAYS/365)
    extra = historical_metrics(iv, history, symbol, session)
    for horizon in (7, 14, 60, 90, 180):
        try:
            extra[f'iv{horizon}'] = constant_maturity_iv(ticker, spot, session, horizon, cache=chain_cache)[0]
        except ValueError:
            extra[f'iv{horizon}'] = np.nan
    extra['iv7_iv30'] = extra['iv7'] / iv
    return dict(**extra, date=session.isoformat(), ticker=symbol,
                snapshot_utc=datetime.now(ZoneInfo('UTC')).isoformat(timespec='seconds'),
                spot=spot, hv20=hv, iv30=iv, iv_hv_ratio=iv/hv if hv > 0 else np.nan,
                iv_percentile=pct, iv_history_n=n, move30_pct=move, move30_usd=spot*move,
                expiry_near=e1, expiry_far=e2, iv_near=iv1, iv_far=iv2)


def historical_metrics(current, history, symbol, session):
    """Changes use exact previous NYSE session and five sessions ago, in pp."""
    import pandas_market_calendars as mcal
    result = dict.fromkeys(['median_iv30', 'iv_median_ratio',
                           'iv_change_daily', 'iv_change_weekly'], np.nan)
    if history.empty:
        return result
    subset = history[history.ticker == symbol].copy()
    subset['date'] = pd.to_datetime(subset.date, errors='coerce').dt.date
    subset['iv30'] = pd.to_numeric(subset.iv30, errors='coerce')
    subset = subset[(subset.date < session) &
                    (subset.date >= session - timedelta(days=365)) &
                    np.isfinite(subset.iv30) & (subset.iv30 > 0)]
    subset = subset.sort_values('date').drop_duplicates('date', keep='last').tail(252)
    if len(subset) >= MIN_PERCENTILE_OBS:
        median = float(subset.iv30.median())
        result.update(median_iv30=median, iv_median_ratio=current / median)
    schedule = mcal.get_calendar('NYSE').schedule(
        start_date=session-timedelta(days=20), end_date=session-timedelta(days=1))
    values = subset.set_index('date').iv30
    for offset, field in [(1, 'iv_change_daily'), (5, 'iv_change_weekly')]:
        if len(schedule) >= offset:
            previous = values.get(schedule.index[-offset].date())
            if previous is not None:
                result[field] = (current - previous) * 100
    return result


def read_history(path: Path) -> pd.DataFrame:
    if not path.exists():
        return pd.DataFrame(columns=FIELDS)
    history = pd.read_csv(path, dtype={'date': str, 'ticker': str})
    if not set(BASE_FIELDS).issubset(history.columns):
        raise ValueError(f'{path} has an incompatible schema')
    return history.reindex(columns=FIELDS)


def save_history(path: Path, history: pd.DataFrame, current: pd.DataFrame):
    combined = pd.concat([history, current], ignore_index=True) if not history.empty else current.copy()
    combined = combined.drop_duplicates(['date', 'ticker'], keep='last').sort_values(['date', 'ticker'])
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + '.tmp')
    combined.to_csv(temp, index=False)
    temp.replace(path)
    return combined


def print_summary(current: pd.DataFrame):
    table = current.set_index('ticker')[['spot','hv20','iv30','iv_hv_ratio','iv_percentile','iv_history_n','move30_pct']].copy()
    for col in ['hv20','iv30','move30_pct']:
        table[col] = table[col].map(lambda x: f'{x:.1%}')
    table['spot'] = table['spot'].map(lambda x: f'${x:.2f}')
    table['iv_hv_ratio'] = table['iv_hv_ratio'].map(lambda x: f'{x:.2f}x' if pd.notna(x) else 'N/A')
    table['iv_percentile'] = table['iv_percentile'].map(lambda x: f'{x:.1f}%' if pd.notna(x) else 'N/A')
    print(table.to_string())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('tickers', nargs='*', default=DEFAULT_TICKERS)
    parser.add_argument('--csv', type=Path, default=Path('volatility_history.csv'))
    parser.add_argument('--sqlite', type=Path, help='Optional SQLite snapshot mirror')
    parser.add_argument('--preview', action='store_true', help='Fetch indicative values; do not save history')
    args = parser.parse_args()
    now = datetime.now(NY)
    session, close = latest_completed_session(now)
    elapsed = (now - close).total_seconds() / 60
    # Only persist same-session observations in a consistent post-close window.
    if not args.preview and (session != now.date() or not 20 <= elapsed <= 180):
        parser.exit(0, 'No collection: run 20–180 minutes after the NYSE close on a trading day, or use --preview.\n')
    if args.preview:
        print('PREVIEW ONLY: latest completed close used; current option quotes may not align with it. Not saved.')
    history = read_history(args.csv)
    rows = []
    failed = []
    for symbol in dict.fromkeys(t.upper().strip() for t in args.tickers if t.strip()):
        try:
            rows.append(collect(symbol, session, history))
        except Exception as exc:
            failed.append(symbol)
            print(f'{symbol}: skipped ({exc})')
    if not rows:
        parser.exit(1, 'No valid observations. Check data availability or try again during the collection window.\n')
    current = pd.DataFrame(rows, columns=FIELDS)
    print(f'\nUS market session: {session}\n')
    print_summary(current)
    if not args.preview:
        save_history(args.csv, history, current)
        if args.sqlite:
            from volatility_storage import store_snapshots
            store_snapshots(args.sqlite, current)
        print(f'\nSaved {len(current)} observations to {args.csv.resolve()}')
    if failed:
        print('Failed tickers: ' + ', '.join(failed))
        return 1
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
