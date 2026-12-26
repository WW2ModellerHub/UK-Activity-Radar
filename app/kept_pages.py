"""Finished pages kept on disk, for pages too heavy to build when asked.

A journey page runs the route planner. The server refuses that when its memory
is high, which on a 2 GB server is most of the day, and the copies held in
memory go at every restart. All 427 journey addresses in the sitemap then
answered "Busy" to search engines. A copy on disk outlives both.
"""
from __future__ import annotations

import hashlib
import os
import time
from pathlib import Path


class KeptPages:
    def __init__(self, folder: Path, max_age_seconds: float):
        self.folder = Path(folder)
        self.max_age_seconds = max_age_seconds

    def _file(self, key: str) -> Path:
        return self.folder / f"{hashlib.sha256(key.encode('utf-8')).hexdigest()[:32]}.html"

    def age(self, key: str) -> float | None:
        """Seconds since the page was kept, or None without a copy young enough to show."""
        try:
            age = max(0.0, time.time() - self._file(key).stat().st_mtime)
        except OSError:
            return None
        return age if age <= self.max_age_seconds else None

    def get(self, key: str) -> str | None:
        if self.age(key) is None:
            return None
        try:
            return self._file(key).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return None

    def put(self, key: str, page: str) -> None:
        """Keep a page. A full or missing disk never stops the page being served."""
        file = self._file(key)
        part = file.with_suffix(f".{os.getpid()}.part")
        try:
            self.folder.mkdir(parents=True, exist_ok=True)
            part.write_text(page, encoding="utf-8")
            os.replace(part, file)
        except OSError:
            try:
                part.unlink(missing_ok=True)
            except OSError:
                pass
