"""Which threads use the CPU, and where in the code: a sampler that is always on.

Render's two shared cores are often saturated (an event loop a second
late, stop boards ten times slower than their queries) and nothing said
which part of the app was busy. Linux keeps CPU time per thread in
/proc/self/task/<tid>/stat; every tenth of a second this reads it, and for
each thread that used CPU since the last look, records where its Python
stack is. A thread waiting (sleep, socket, lock) uses no CPU and is not
counted, so the stacks are where time is really spent.

The cost is ~25 small file reads and one ``sys._current_frames`` per tick.
"""
from __future__ import annotations

import os
import re
import sys
import threading
import time
from collections import Counter

INTERVAL = 0.1
WINDOW_SECONDS = 60.0
STACK_DEPTH = 6
_TICKS = os.sysconf("SC_CLK_TCK") if hasattr(os, "sysconf") else 100
_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_DIGITS = re.compile(r"[\d_]+$")


def _thread_ticks() -> dict[int, int]:
    """CPU ticks (user + system) by native thread id."""
    out: dict[int, int] = {}
    try:
        tids = os.listdir("/proc/self/task")
    except OSError:
        return out
    for tid in tids:
        try:
            with open(f"/proc/self/task/{tid}/stat", "rb") as handle:
                fields = handle.read().rsplit(b")", 1)[1].split()
            out[int(tid)] = int(fields[11]) + int(fields[12])   # utime, stime
        except (OSError, IndexError, ValueError):
            continue
    return out


def _thread_label(thread: threading.Thread | None) -> str:
    if thread is None:
        return "(not Python)"
    name = thread.name or "thread"
    if name.startswith(("ThreadPoolExecutor", "AnyIO worker", "asyncio_")):
        return "request/worker pool"
    return _DIGITS.sub("", name).rstrip("-: ") or name


def _where(frame) -> str:
    """The innermost frames in this app's own code, leaf last: "main.py:health < state.py:all"."""
    parts = []
    outside = None
    while frame is not None and len(parts) < STACK_DEPTH:
        code = frame.f_code
        path = code.co_filename
        if path.startswith(_APP_DIR):
            parts.append(f"{os.path.basename(path)}:{code.co_name}")
        elif not parts and outside is None:
            outside = f"{os.path.basename(path)}:{code.co_name}"   # the library call it is in
        frame = frame.f_back
    if not parts:
        return outside or "(no Python frame)"
    where = " < ".join(parts)
    return f"{where} [in {outside}]" if outside else where


class CpuSampler:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._thread: threading.Thread | None = None
        self.started_at = time.monotonic()
        self.total_threads: Counter = Counter()      # label -> ticks since start
        self.total_stacks: Counter = Counter()       # (label, where) -> samples since start
        self._window_threads: Counter = Counter()
        self._window_stacks: Counter = Counter()
        self._window_started = time.monotonic()
        self._window_cpu_start = os.times()
        self.last_window: dict | None = None
        self.samples = 0

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, name="cpu-sampler", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        previous = _thread_ticks()
        own = threading.get_native_id()
        while True:
            time.sleep(INTERVAL)
            try:
                self._tick(previous, own)
            except Exception:  # noqa: BLE001 - a sampler must never take the app down
                pass

    def _tick(self, previous: dict[int, int], own: int) -> None:
        current = _thread_ticks()
        busy = {tid: ticks - previous.get(tid, ticks) for tid, ticks in current.items()}
        previous.clear()
        previous.update(current)
        busy = {tid: used for tid, used in busy.items() if used > 0 and tid != own}
        if not busy:
            self._roll()
            return
        by_native = {t.native_id: t for t in threading.enumerate() if t.native_id}
        frames = sys._current_frames()
        with self._lock:
            self.samples += 1
            for tid, used in busy.items():
                thread = by_native.get(tid)
                label = _thread_label(thread)
                self._window_threads[label] += used
                self.total_threads[label] += used
                frame = frames.get(thread.ident) if thread is not None else None
                if frame is not None:
                    key = (label, _where(frame))
                    self._window_stacks[key] += used
                    self.total_stacks[key] += used
        self._roll()

    def _roll(self) -> None:
        now = time.monotonic()
        if now - self._window_started < WINDOW_SECONDS:
            return
        cpu = os.times()
        used = (cpu.user - self._window_cpu_start.user) + (cpu.system - self._window_cpu_start.system)
        with self._lock:
            self.last_window = self._summary(self._window_threads, self._window_stacks, now - self._window_started, used)
            self._window_threads = Counter()
            self._window_stacks = Counter()
        self._window_started = now
        self._window_cpu_start = cpu

    @staticmethod
    def _summary(threads: Counter, stacks: Counter, seconds: float, cpu_seconds: float | None) -> dict:
        total = sum(threads.values()) or 1
        return {
            "seconds": round(seconds),
            "cpu_seconds": round(cpu_seconds, 1) if cpu_seconds is not None else round(total / _TICKS, 1),
            # 100 = one core fully busy for the whole window.
            "cpu_percent": round((cpu_seconds if cpu_seconds is not None else total / _TICKS) * 100 / max(seconds, 1)),
            "by_thread": [[label, round(ticks / _TICKS, 1), round(ticks * 100 / total)] for label, ticks in threads.most_common(12)],
            "hot": [[label, where, round(ticks / _TICKS, 1), round(ticks * 100 / total)] for (label, where), ticks in stacks.most_common(25)],
        }

    def report(self) -> dict:
        cpu = os.times()
        with self._lock:
            since_start = self._summary(self.total_threads, self.total_stacks, time.monotonic() - self.started_at,
                                        cpu.user + cpu.system)
            return {"last_minute": self.last_window, "since_start": since_start, "samples": self.samples,
                    "interval_seconds": INTERVAL}


sampler = CpuSampler()


BACKGROUND_NICE = 10


def lower_this_thread(nice: int = BACKGROUND_NICE) -> bool:
    """Run the calling thread at a lower CPU priority (Linux: per thread).

    For background work nobody is waiting on (a region's timetable rebuild, a
    day of rail journeys built ahead): with one core, it then takes the time
    left over by requests and the live feeds instead of competing with them.
    Only ever lowered, never raised back, so call it only on a thread that is
    background work for its whole life.
    """
    try:
        os.setpriority(os.PRIO_PROCESS, threading.get_native_id(), nice)
        return True
    except (AttributeError, OSError):
        return False
