"""Index one region's bus timetable in a process of its own.

    python -m app.bus_build REGION DOWNLOADED.zip BUILDING.sqlite

Millions of rows go through Python for this. In the web server's own process
that took turns with every page and live feed for up to half an hour a region,
and left its memory spread about the server's. Here it runs on whatever time
the server leaves, and all its memory goes back when it ends.

Each line printed is a progress message for the server's status panel.
"""
from __future__ import annotations

import os
import subprocess
import sys
from collections import deque
from pathlib import Path


class _Printed:
    def set_source(self, status) -> None:
        print(status.message, flush=True)


def index_apart(region: str, zip_path: Path, tmp_db: Path, say) -> str:
    """Run the build and wait for it, passing its progress to ``say``. Its last message."""
    with subprocess.Popen([sys.executable, "-m", "app.bus_build", region, str(zip_path), str(tmp_db)],
                          cwd=Path(__file__).resolve().parent.parent, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        last: deque[str] = deque(maxlen=1)
        try:
            for line in child.stdout:
                if line.strip():
                    last.append(line.strip())
                    if line.startswith("BODS timetable"):
                        say(line.strip())
        except BaseException:
            child.kill()
            raise
    if child.returncode:
        raise RuntimeError(f"build ended with {child.returncode}: {''.join(last)}"[:200])
    return "".join(last)


def main(region: str, zip_path: str, tmp_db: str) -> None:
    from .bus_timetable import BusTimetableService
    try:
        os.nice(15)
    except (AttributeError, OSError):
        pass
    # The service keeps its regions in a folder of its own inside the data folder.
    BusTimetableService(Path(tmp_db).parent.parent, _Printed(), background=False)._index_zip(region, Path(zip_path), Path(tmp_db))


if __name__ == "__main__":
    main(*sys.argv[1:4])
