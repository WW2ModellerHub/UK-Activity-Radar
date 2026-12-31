"""SQLite connections that close when their ``with`` ends.

``sqlite3``'s own ``with`` only commits, and a connection left behind waits
for the garbage collector (it refers to itself), holding its file and up to
2 MB of pages. A few busy seconds left hundreds of them open.
"""
from __future__ import annotations

import sqlite3


class _Connection(sqlite3.Connection):
    def __exit__(self, *problem) -> bool | None:
        try:
            return super().__exit__(*problem)
        finally:
            self.close()


def connect(database, **options) -> sqlite3.Connection:
    """For ``with connect(path) as con:``. A connection kept for the life of the app uses ``sqlite3`` itself."""
    return sqlite3.connect(database, factory=_Connection, **options)
