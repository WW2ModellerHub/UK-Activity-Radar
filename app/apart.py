"""Heavy builds run in a process of their own.

In the web server's process they took turns with every page and live feed, and
their working memory ended up spread among live data, where it could not be
handed back: a planner day built there kept two to three times its own size.
"""
from __future__ import annotations

import subprocess
import sys
from collections import deque
from pathlib import Path


def run(module: str, *arguments: object, say=None) -> str:
    """Run ``python -m module arguments`` to its end, passing each line it prints to ``say``.
    Its last line; RuntimeError when it fails."""
    with subprocess.Popen([sys.executable, "-m", module, *map(str, arguments)],
                          cwd=Path(__file__).resolve().parent.parent, text=True,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT) as child:
        last: deque[str] = deque(maxlen=1)
        try:
            for line in child.stdout:
                if line.strip():
                    last.append(line.strip())
                    if say is not None:
                        say(line.strip())
        except BaseException:
            child.kill()
            raise
    if child.returncode:
        raise RuntimeError(f"build ended with {child.returncode}: {''.join(last)}"[:200])
    return "".join(last)
