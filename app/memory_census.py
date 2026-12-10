"""What the server's memory is made of, for finding what to cut.

The server lives near its 2 GB limit and the memory guard sheds caches
every minute or two, but which part holds the base 1.2 GB was unknown.
This counts Python objects by type (with their shallow sizes), and names
every large container hanging off the app's long-lived objects ("bods_collector._trip_labels:
80000"). Counts and sizes only: no content leaves the server.

It walks every object, which takes a second or two of one CPU, so it runs
rarely (every 15 minutes) and off the event loop.
"""
from __future__ import annotations

import gc
import sys
import time
import types
from collections import Counter, deque

BIG_CONTAINER = 2000
TOP_TYPES = 15
TOP_CONTAINERS = 25


def _containers(roots: dict) -> list[list]:
    """[name, length] for large dicts, lists, sets and deques on the given objects (one level down too)."""
    out = []
    seen: set[int] = set()

    def visit(name: str, value, depth: int) -> None:
        if id(value) in seen or depth > 2:
            return
        seen.add(id(value))
        if isinstance(value, (dict, list, set, frozenset, deque, tuple)):
            try:
                size = len(value)
            except TypeError:
                return
            if size >= BIG_CONTAINER:
                out.append([name, size])
            return
        attributes = getattr(value, "__dict__", None)
        if isinstance(attributes, dict):
            for key, inner in list(attributes.items()):
                visit(f"{name}.{key}", inner, depth + 1)

    for name, value in roots.items():
        if name.startswith("__") or isinstance(value, type) or callable(value) and not hasattr(value, "__dict__"):
            continue
        visit(name, value, 0)
    out.sort(key=lambda row: -row[1])
    return out[:TOP_CONTAINERS]


_NOT_DATA = (type, types.ModuleType, types.FunctionType, types.BuiltinFunctionType,
             types.MethodType, types.CodeType, types.FrameType)


def _deep_bytes(value, seen: set[int], deadline: float, max_objects: int) -> tuple[int, bool]:
    """Bytes reachable from value and not already counted (shared data goes to whoever is measured first).

    Only containers and shared values are remembered: an unshared string or
    number can only be reached once, so remembering it would just cost memory.
    """
    total = 0
    stack = [value]
    while stack:
        if time.perf_counter() > deadline or len(seen) > max_objects:
            return total, False
        obj = stack.pop()
        key = id(obj)
        if key in seen or isinstance(obj, _NOT_DATA):
            continue
        if gc.is_tracked(obj) or sys.getrefcount(obj) > 3:
            seen.add(key)
        try:
            total += sys.getsizeof(obj)
        except TypeError:
            pass
        stack.extend(gc.get_referents(obj))
    return total, True


def _mb(size: int) -> float:
    return round(size / 1048576, 1)


SAMPLE_ROWS = 400


def _by_field(container, deadline: float) -> list[list]:
    """For a collection of objects (Vehicle rows...): estimated MB per attribute, from a sample."""
    if not isinstance(container, (dict, list, set, frozenset, deque, tuple)):
        attributes = getattr(container, "__dict__", None)
        if not isinstance(attributes, dict):
            return []
        seen: set[int] = set()
        sizes = [[name, _mb(_deep_bytes(inner, seen, deadline, 10**7)[0])] for name, inner in list(attributes.items())]
        return sorted((row for row in sizes if row[1] >= 0.25), key=lambda row: -row[1])[:10]
    rows = list(container.values()) if isinstance(container, dict) else list(container)
    if not rows:
        return []
    step = max(1, len(rows) // SAMPLE_ROWS)
    sample = rows[::step][:SAMPLE_ROWS]
    if not isinstance(getattr(sample[0], "__dict__", None), dict):
        return []
    sizes: Counter = Counter()
    seen: set[int] = set()
    for row in sample:
        attributes = row.__dict__
        sizes["(the row itself)"] += sys.getsizeof(row) + sys.getsizeof(attributes)
        extra = getattr(row, "__pydantic_fields_set__", None)
        if extra is not None:
            sizes["(pydantic fields_set)"] += _deep_bytes(extra, seen, deadline, 10**7)[0]
        for name, inner in list(attributes.items()):
            sizes[name] += _deep_bytes(inner, seen, deadline, 10**7)[0]
        if time.perf_counter() > deadline:
            break
    scale = len(rows) / len(sample)
    return [[name, _mb(size * scale)] for name, size in sizes.most_common(10) if size * scale >= 262144]


def _length(value) -> int:
    try:
        return len(value) if isinstance(value, (dict, list, set, frozenset, deque, tuple)) else 0
    except TypeError:
        return 0


def deep_sizes(roots: dict, seconds: float = 20.0, max_objects: int = 2_500_000, top: int = 25) -> dict:
    """Size of everything each long-lived part of the app holds: [where, MB], biggest first.

    Walks each object's attributes and everything they reach, counting every
    object once. Heavier than census(), so it runs rarely, and stops at the
    time or object limit (marked "complete": false) rather than hold a CPU or
    grow the process: remembering what it has counted costs ~50 bytes an object.
    Big containers are measured first, so a stopped walk still names them.
    """
    started = time.perf_counter()
    deadline = started + seconds
    seen: set[int] = {id(roots)}
    parts: list[tuple[str, object]] = []
    for name, value in roots.items():
        if name.startswith("__") or isinstance(value, _NOT_DATA):
            continue
        attributes = getattr(value, "__dict__", None)
        if isinstance(attributes, dict) and not isinstance(value, (dict, list, set, tuple)):
            seen.add(id(value)); seen.add(id(attributes))
            parts.extend((f"{name}.{key}", inner) for key, inner in list(attributes.items()))
        else:
            parts.append((name, value))
    parts.sort(key=lambda part: -_length(part[1]))
    rows = []
    complete = True
    for where, value in parts:
        size, finished = _deep_bytes(value, seen, deadline, max_objects)
        if size >= 524288:
            rows.append([where, _mb(size)])
        if not finished:
            complete = False
            break
    rows.sort(key=lambda row: -row[1])
    walked = len(seen)
    seen.clear()
    inside = {}
    by_name = dict(parts)
    for where, _ in rows[:4]:
        try:
            fields = _by_field(by_name[where], time.perf_counter() + 3)
        except Exception:
            fields = []
        if fields:
            inside[where] = fields
    return {
        "at": time.strftime("%H:%M:%S"),
        "parts": rows[:top],
        "total_mb": round(sum(mb for _, mb in rows), 1),
        "complete": complete,
        "objects_walked": walked,
        "inside": inside,                    # {where: [[attribute, estimated MB], ...]}
        "seconds": round(time.perf_counter() - started, 2),
    }


def _process() -> dict:
    from .memory import process_breakdown
    try:
        return process_breakdown()
    except Exception as exc:          # diagnostics never break the census
        return {"error": f"{type(exc).__name__}: {exc}"}


def census(roots: dict) -> dict:
    started = time.perf_counter()
    counts: Counter = Counter()
    sizes: Counter = Counter()
    objects = gc.get_objects()
    for obj in objects:
        kind = type(obj).__name__
        counts[kind] += 1
        try:
            sizes[kind] += sys.getsizeof(obj)
        except TypeError:
            pass
    total = len(objects)
    del objects
    top = [[kind, counts[kind], round(sizes[kind] / 1048576, 1)] for kind, _ in sizes.most_common(TOP_TYPES)]
    resident = None
    try:
        for line in open("/proc/self/status", encoding="ascii"):
            if line.startswith("VmRSS:"):
                resident = round(int(line.split()[1]) / 1024, 1)
    except (OSError, ValueError):
        pass
    return {
        "at": time.strftime("%H:%M:%S"),
        "resident_mb": resident,
        # Small-object blocks Python holds (strings and numbers included, which
        # the type counts below cannot see): set against resident_mb, says how
        # much of the process is Python data and how much is native (SQLite, C libraries, fragmentation).
        "python_blocks": sys.getallocatedblocks(),
        "objects": total,
        "by_type": top,                      # [type, count, shallow MB]
        "containers": _containers(roots),     # [where, entries]
        "process": _process(),                # resident memory by kind: Python, malloc, SQLite, files
        "seconds": round(time.perf_counter() - started, 2),
    }
