"""SQLite snapshot mirror for research queries."""
import sqlite3
import pandas as pd


def store_snapshots(path, frame):
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE IF NOT EXISTS snapshots (session TEXT, ticker TEXT, payload TEXT, PRIMARY KEY(session,ticker))')
        for row in frame.to_dict('records'):
            payload = pd.Series(row).to_json()
            db.execute('INSERT OR REPLACE INTO snapshots VALUES (?,?,?)', (str(row['date']), row['ticker'], payload))
