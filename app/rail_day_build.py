"""Build one day of the train planner's timetable in a process of its own.

    python -m app.rail_day_build schedule.sqlite DAYS_FOLDER 2026-12-31

The finished day is saved in the folder, where RailPlanner reads it.
"""
from __future__ import annotations

import os
import sys
from datetime import date
from pathlib import Path


def main(timetable: str, folder: str, day: str) -> None:
    from .rail_planner import RailPlanner
    from .schedule_store import ScheduleStore
    try:
        os.nice(5)             # live pages first, but someone may be waiting for this day
    except (AttributeError, OSError):
        pass
    planner = RailPlanner(ScheduleStore(Path(timetable)), cache_dir=Path(folder))
    planner.save_built(date.fromisoformat(day))


if __name__ == "__main__":
    main(*sys.argv[1:4])
