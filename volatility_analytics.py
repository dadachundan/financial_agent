"""Shared analytics for the volatility dashboard; decimal volatility internally."""
import numpy as np
import pandas as pd

MATURITIES = [7, 14, 30, 60, 90, 180]
IV_COLUMNS = [f'iv{day}' for day in MATURITIES]


def forward_curve(values):
    """Annualized forward variance differences; negative variance is unavailable."""
    variance = np.asarray(values, dtype=float) ** 2 * MATURITIES
    forward = np.diff(np.r_[0, variance]) / np.diff([0] + MATURITIES)
    return np.sqrt(np.where(forward >= 0, forward, np.nan))


def comparison(history, session, mode):
    import pandas_market_calendars as mcal
    frame = history.copy()
    frame['date'] = pd.to_datetime(frame.date).dt.normalize()
    frame = frame.sort_values('date').drop_duplicates(['date', 'ticker'], keep='last')
    current = frame[frame.date == pd.Timestamp(session)].set_index('ticker')[IV_COLUMNS]
    if mode == 'Absolute IV':
        return current * 100
    prior = frame[frame.date < pd.Timestamp(session)]
    if mode == 'Daily change':
        schedule = mcal.get_calendar('NYSE').schedule(start_date=pd.Timestamp(session)-pd.Timedelta(days=15), end_date=pd.Timestamp(session)-pd.Timedelta(days=1))
        if schedule.empty:
            return current * np.nan
        previous = prior[prior.date == schedule.index[-1]].set_index('ticker')[IV_COLUMNS]
        return (current - previous.reindex(current.index)) * 100
    prior = prior[prior.date >= pd.Timestamp(session)-pd.Timedelta(days=365)]
    result = current * np.nan
    for ticker in current.index:
        sample = prior[prior.ticker == ticker].tail(252)
        for col in IV_COLUMNS:
            valid = sample[col].dropna()
            valid = valid[np.isfinite(valid) & (valid > 0)]
            if len(valid) >= 60 and pd.notna(current.loc[ticker, col]):
                result.loc[ticker, col] = (valid < current.loc[ticker, col]).mean()*100
    return result


def demo_history(groups):
    """Deterministic synthetic observations, never persisted as market data."""
    import pandas_market_calendars as mcal
    dates = mcal.get_calendar('NYSE').schedule(start_date='2026-07-01', end_date='2026-12-04').index
    rows = []
    for i, ticker in enumerate(t for tickers in groups.values() for t in tickers):
        for j, day in enumerate(dates):
            level = .17 + (i % 11)*.045 + .04*np.sin(j/8+i)
            row = dict(date=day, ticker=ticker, hv20=level*.86)
            row.update({col:level*(1+.12*np.cos(k+i/3+j/20)) for k,col in enumerate(IV_COLUMNS)})
            rows.append(row)
    return pd.DataFrame(rows)
