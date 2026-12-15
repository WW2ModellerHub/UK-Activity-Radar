"""A clock stopped at midday, for tests that put trains "minutes from now"
into today's timetable: run near midnight, "now + 30 minutes" is tomorrow."""
from datetime import datetime, timezone

from app.timeutils import london_tz


class _AnyDatetime(type):
    # The patched module's ``isinstance(x, datetime)`` still accepts every datetime.
    def __instancecheck__(cls, obj):
        return isinstance(obj, datetime)

    def __subclasscheck__(cls, sub):
        return issubclass(sub, datetime)


def pin_noon(monkeypatch, *modules) -> datetime:
    """Stop ``datetime.now`` at today's midday (London) in each module; return it."""
    noon = datetime.now(london_tz()).replace(hour=12, minute=0, second=0, microsecond=0)

    class Clock(datetime, metaclass=_AnyDatetime):
        @classmethod
        def now(cls, tz=None):
            return noon.astimezone(tz) if tz else noon.replace(tzinfo=None)

        @classmethod
        def utcnow(cls):
            return noon.astimezone(timezone.utc).replace(tzinfo=None)

    for module in modules:
        monkeypatch.setattr(module, "datetime", Clock)
    return noon
