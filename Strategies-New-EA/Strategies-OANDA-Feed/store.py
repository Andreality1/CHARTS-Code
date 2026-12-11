"""Closed-bar store on disk (SQLite, standard library).

Keeps closed candles for every timeframe so a restart does not lose the week.
Rows are unique per (tf, time), so re-loading history never duplicates bars.
"""
import sqlite3
import threading

from candles import Bar


class CandleStore:
    def __init__(self, path):
        self.path = path
        self.lock = threading.Lock()
        self.db = sqlite3.connect(path, check_same_thread=False)
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS bars ("
            " tf TEXT NOT NULL, time INTEGER NOT NULL,"
            " open REAL, high REAL, low REAL, close REAL, ticks INTEGER,"
            " PRIMARY KEY (tf, time))"
        )
        self.db.commit()

    def save(self, tf, bar):
        self.save_many(tf, [bar])

    def save_many(self, tf, bars):
        rows = [(tf, b.time, b.open, b.high, b.low, b.close, b.ticks) for b in bars]
        with self.lock:
            self.db.executemany(
                "INSERT OR REPLACE INTO bars (tf, time, open, high, low, close, ticks)"
                " VALUES (?,?,?,?,?,?,?)", rows)
            self.db.commit()

    def load(self, tf, since):
        """Closed bars for tf with time >= since, oldest first."""
        with self.lock:
            cur = self.db.execute(
                "SELECT time, open, high, low, close, ticks FROM bars"
                " WHERE tf = ? AND time >= ? ORDER BY time", (tf, since))
            return [Bar(t, o, h, l, c, n) for t, o, h, l, c, n in cur.fetchall()]

    def prune(self, tf, before):
        with self.lock:
            self.db.execute("DELETE FROM bars WHERE tf = ? AND time < ?", (tf, before))
            self.db.commit()

    def count(self, tf):
        with self.lock:
            return self.db.execute("SELECT COUNT(*) FROM bars WHERE tf = ?", (tf,)).fetchone()[0]
