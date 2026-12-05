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


def _deep_mb(value, seen: set[int], deadline: float, max_objects: int) -> tuple[float, bool]:
    """Bytes reachable from value and not already counted (shared data goes to whoever is measured first)."""
    total = 0
    stack = [value]
    while stack:
        if time.perf_counter() > deadline or len(seen) > max_objects:
            return round(total / 1048576, 1), False
        obj = stack.pop()
        key = id(obj)
        if key in seen or isinstance(obj, _NOT_DATA):
            continue
        seen.add(key)
        try:
            total += sys.getsizeof(obj)
        except TypeError:
            pass
        stack.extend(gc.get_referents(obj))
    return round(total / 1048576, 1), True


def _length(value) -> int:
    try:
        return len(value) if isinstance(value, (dict, list, set, frozenset, deque, tuple)) else 0
    except TypeError:
        return 0


def deep_sizes(roots: dict, seconds: float = 20.0, max_objects: int = 1_000_000, top: int = 25) -> dict:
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
        mb, finished = _deep_mb(value, seen, deadline, max_objects)
        if mb >= 0.5:
            rows.append([where, mb])
        if not finished:
            complete = False
            break
    rows.sort(key=lambda row: -row[1])
    return {
        "at": time.strftime("%H:%M:%S"),
        "parts": rows[:top],
        "total_mb": round(sum(mb for _, mb in rows), 1),
        "complete": complete,
        "objects_walked": len(seen),
        "seconds": round(time.perf_counter() - started, 2),
    }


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
        "seconds": round(time.perf_counter() - started, 2),
    }
