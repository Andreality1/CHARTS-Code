"""A program's own table of the last ticks, kept in step with the live feed.

    table = TickTable()
    result = table.sync(feed)          # feed is a LiveFeed; call this in a loop

sync() reads the newest ticks from the feed and compares them with the table:
  - the same ticks, with the same values, in the same order -> nothing is changed
  - anything different -> the table is replaced with the feed's ticks
result.new_ticks lists the ticks that were not in the table before, oldest first.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable

from live_feed import Tick


@dataclass(frozen=True)
class SyncResult:
    updated: bool            # True only when the table really changed
    new_ticks: list[Tick]    # ticks that were not in the table before, oldest first
    missed: int              # ticks that came and went between two syncs (the feed keeps only the newest ones)
    restarted: bool          # the publisher restarted, so its tick numbers went back


class TickTable:
    """The table one program keeps. Give it the feed's ticks; it reports whether anything changed."""

    def __init__(self) -> None:
        self.rows: list[Tick] = []    # oldest first
        self.last_seq = 0             # seq of the newest tick in the table
        self.checks = 0               # how many times the feed was compared
        self.updates = 0              # how many of those comparisons found a difference

    def sync(self, feed) -> SyncResult:
        """Read the feed's tick table and compare it with this table."""
        return self.apply(feed.read_ticks().rows)

    def apply(self, window: Iterable[Tick]) -> SyncResult:
        """Compare the feed's window with the table. Update the table only if they differ."""
        self.checks += 1
        window = list(window)
        if window == self.rows:
            return SyncResult(updated=False, new_ticks=[], missed=0, restarted=False)

        if window:
            restarted = window[-1].seq < self.last_seq
        else:
            restarted = bool(self.rows)
        if restarted:
            new_ticks, missed = window, 0
        else:
            new_ticks = [t for t in window if t.seq > self.last_seq]
            missed = 0
            if new_ticks and self.last_seq:
                missed = max(0, new_ticks[0].seq - self.last_seq - 1)

        self.rows = window
        self.last_seq = window[-1].seq if window else 0
        self.updates += 1
        return SyncResult(updated=True, new_ticks=new_ticks, missed=missed, restarted=restarted)
