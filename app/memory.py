"""Keep the server's memory footprint down on a 2 GB instance.

Two glibc settings matter for a threaded Python server:

* Arenas: by default glibc gives busy threads their own malloc arena (up to
  eight per CPU). With ~40 worker threads each arena keeps its own freed
  pages, so resident memory grows far beyond what Python is actually using.
  Two arenas is the usual setting for threaded Python services.
* Trimming: freed memory at the top of an arena is only returned to the OS on
  some frees. ``malloc_trim(0)`` hands back everything free, so a burst (a
  large page build or a feed refresh) does not leave the process permanently
  bigger.

Both are no-ops off glibc (macOS, Windows, musl), where the calls are absent.
"""
from __future__ import annotations

import ctypes
import ctypes.util

_M_ARENA_MAX = -8
_M_MMAP_THRESHOLD = -3
# Blocks this big or bigger get their own mapping and go straight back to the
# OS when freed. glibc's default starts at 128 KB but climbs (up to 32 MB)
# each time such a block is freed, after which big temporary buffers (query
# results, JSON, page builds) land in the heap and leave it fragmented: the
# live census showed 304 MB freed-but-kept against 240 MB in use. Setting
# the threshold fixes it and stops the climb.
MMAP_THRESHOLD_BYTES = 256 * 1024


def _libc():
    try:
        name = ctypes.util.find_library("c")
        return ctypes.CDLL(name) if name else None
    except OSError:
        return None


_LIBC = _libc()


def limit_malloc_arenas(arenas: int = 2) -> bool:
    """Cap glibc malloc arenas. Call before worker threads start."""
    mallopt = getattr(_LIBC, "mallopt", None)
    if mallopt is None:
        return False
    try:
        return bool(mallopt(_M_ARENA_MAX, int(arenas)))
    except (OSError, ValueError, TypeError):
        return False


def fix_mmap_threshold(size: int = MMAP_THRESHOLD_BYTES) -> bool:
    """Stop glibc moving big allocations into the heap. Call at startup."""
    mallopt = getattr(_LIBC, "mallopt", None)
    if mallopt is None:
        return False
    try:
        return bool(mallopt(_M_MMAP_THRESHOLD, int(size)))
    except (OSError, ValueError, TypeError):
        return False


def trim() -> bool:
    """Return free heap memory to the operating system."""
    malloc_trim = getattr(_LIBC, "malloc_trim", None)
    if malloc_trim is None:
        return False
    try:
        return bool(malloc_trim(0))
    except (OSError, ValueError, TypeError):
        return False


class _MallInfo2(ctypes.Structure):
    _fields_ = [(name, ctypes.c_size_t) for name in (
        "arena", "ordblks", "smblks", "hblks", "hblkhd", "usmblks", "fsmblks", "uordblks", "fordblks", "keepcost")]


def _mb(value: float) -> float:
    return round(value / 1048576, 1)


def _smaps(path: str = "/proc/self/smaps") -> tuple[dict, list]:
    """Totals from smaps_rollup, and the biggest named mappings by resident size."""
    totals: dict[str, float] = {}
    try:
        for line in open(path + "_rollup", encoding="ascii", errors="replace"):
            key, _, rest = line.partition(":")
            parts = rest.split()
            if len(parts) == 2 and parts[1] == "kB":
                totals[key.strip()] = int(parts[0]) / 1024
    except OSError:
        pass
    named: dict[str, float] = {}
    try:
        current = "[anonymous]"
        for line in open(path, encoding="ascii", errors="replace"):
            head = line.split()
            if not head:
                continue
            if "-" in head[0] and ":" not in head[0]:
                current = head[5] if len(head) > 5 else "[anonymous]"
            elif head[0] == "Rss:":
                named[current] = named.get(current, 0.0) + int(head[1]) / 1024
    except (OSError, ValueError, IndexError):
        pass
    top = sorted(named.items(), key=lambda item: -item[1])[:8]
    return totals, [[name.rsplit("/", 1)[-1], round(mb, 1)] for name, mb in top]


def _sqlite_library():
    """The SQLite this process's sqlite3 module uses, when it is a shared library.

    A copy loaded separately would report its own (zero) usage, so only the
    library already mapped into the process is asked.
    """
    try:
        for line in open("/proc/self/maps", encoding="ascii", errors="replace"):
            path = line.split()[-1] if line.split() else ""
            if "libsqlite3" in path and path.startswith("/"):
                return ctypes.CDLL(path)
    except OSError:
        pass
    return None


def process_breakdown() -> dict:
    """Where resident memory sits: Python's own heap, C malloc (SQLite and the
    rest), malloc's freed-but-kept pages, and file mappings. Cheap enough for
    the 15-minute census; the answer to "Python data is 700 MB, so what is
    the other 900?"."""
    import sys
    out: dict = {}
    totals, top = _smaps()
    if totals:
        rss = totals.get("Rss", 0.0)
        anon = totals.get("Anonymous", 0.0)
        out.update(rss_mb=round(rss, 1), anonymous_mb=round(anon, 1), file_backed_mb=round(rss - anon, 1),
                   swap_mb=round(totals.get("Swap", 0.0), 1), biggest_mappings=top)
    mallinfo2 = getattr(_LIBC, "mallinfo2", None)
    if mallinfo2 is not None:
        try:
            mallinfo2.restype = _MallInfo2
            info = mallinfo2()
            out["malloc"] = {
                "in_use_mb": _mb(info.uordblks),            # live C allocations (SQLite caches, Python's big objects)
                "free_kept_mb": _mb(info.fordblks),         # freed, not yet handed back: fragmentation
                "large_mmap_mb": _mb(info.hblkhd),          # big blocks mmapped on their own
                "heap_mb": _mb(info.arena),
            }
        except (OSError, ValueError, TypeError):
            pass
    # Python's small-object allocator takes its arenas straight from mmap,
    # outside malloc: anonymous memory not explained by malloc is mostly that.
    out["python_blocks"] = sys.getallocatedblocks()
    if "malloc" in out and "anonymous_mb" in out:
        m = out["malloc"]
        out["outside_malloc_mb"] = round(out["anonymous_mb"] - m["heap_mb"] - m["large_mmap_mb"], 1)
    library = _sqlite_library()
    if library is not None:
        try:
            used, high = library.sqlite3_memory_used, library.sqlite3_memory_highwater
            used.restype = high.restype = ctypes.c_int64
            high.argtypes = [ctypes.c_int]
            out["sqlite"] = {"in_use_mb": _mb(used()), "peak_mb": _mb(high(0))}
        except (AttributeError, OSError, ValueError, TypeError):
            pass
    return out


def bound_cache(cache: dict, max_entries: int, max_age: float, now: float) -> None:
    """Keep a ``{key: (stamp, value, ...)}`` cache from growing for ever.

    Call before adding an entry (holding the cache's lock). Once it is over
    ``max_entries``, entries older than ``max_age`` go; if that is not enough,
    the oldest half. Several caches here checked an entry's age on read but
    never removed old ones, and grew all day: one held every bus route line
    anyone had looked at.
    """
    if len(cache) < max_entries:
        return
    for key in [k for k, v in cache.items() if now - v[0] >= max_age]:
        cache.pop(key, None)
    if len(cache) >= max_entries:
        for key in sorted(cache, key=lambda k: cache[k][0])[: max(1, len(cache) // 2)]:
            cache.pop(key, None)
