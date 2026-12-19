"""Breaking news on the TV, checked before it goes out.

A breaking scene (an emergency squawk, a severe flood or weather warning, a
steam train on the move) and a breaking alert in the news bar (a serious rail
incident) go on air only once they have been seen in two live readings at
least ``CONFIRM_SECONDS`` apart. One reading can be a glitch: a transponder
set to 7700 by mistake for a moment, a notice published and pulled. Until it
is confirmed a breaking scene is held back altogether, not shown quietly, and
an alert stays an ordinary line in the news bar. A confirmed scene's card says
how it was checked.
"""
from __future__ import annotations

CONFIRM_SECONDS = 45      # seen again at least this long after first: confirmed
FORGET_SECONDS = 900      # not seen for this long: forgotten, and checked afresh if it comes back


def _gap(seconds: float) -> str:
    seconds = round(seconds)
    if seconds < 90:
        return f"{seconds} seconds"
    return f"{round(seconds / 60)} minutes"


class BreakingWatch:
    """Remembers when each breaking story was first and last seen."""

    def __init__(self, confirm: float = CONFIRM_SECONDS, forget: float = FORGET_SECONDS) -> None:
        self.confirm, self.forget = confirm, forget
        self._seen: dict[str, list] = {}           # key -> [first seen, last seen, readings]

    def _saw(self, key: str, clock: float) -> list:
        entry = self._seen.get(key)
        if entry is None or clock - entry[1] > self.forget:
            entry = self._seen[key] = [clock, clock, 1]
        elif clock > entry[1]:
            entry[1] = clock
            entry[2] += 1
        return entry

    def _confirmed(self, entry: list) -> bool:
        return entry[2] >= 2 and entry[1] - entry[0] >= self.confirm

    def _tidy(self, clock: float) -> None:
        for key in [k for k, e in self._seen.items() if clock - e[1] > self.forget]:
            del self._seen[key]

    def scenes(self, found: list[dict], clock: float) -> list[dict]:
        """The scenes with every unconfirmed breaking one held back, and each
        confirmed one saying how it was checked."""
        out = []
        for scene in found:
            if not scene.get("breaking"):
                out.append(scene)
                continue
            entry = self._saw(f"scene:{scene['key']}", clock)
            if not self._confirmed(entry):
                continue
            checked = f"Checked: seen in {entry[2]} live readings over {_gap(entry[1] - entry[0])}"
            source = scene.get("source") or ""
            out.append({**scene, "checked": checked, "source": f"{source} · {checked}" if source else checked})
        self._tidy(clock)
        return out

    def news(self, items: list[dict], clock: float) -> list[dict]:
        """The news bar with each breaking alert kept an ordinary line until confirmed."""
        out = []
        for item in items:
            if item.get("alert") and not self._confirmed(self._saw(f"news:{item.get('text')}", clock)):
                item = {k: v for k, v in item.items() if k != "alert"}
            out.append(item)
        return out
