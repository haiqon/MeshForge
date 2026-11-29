# SPDX-License-Identifier: GPL-3.0-or-later
"""Main-thread dispatcher (bpy-free; the add-on registers ``pump`` with bpy.app.timers).

Network threads call ``Dispatcher.call(fn, timeout)``; Blender's main thread calls
``pump()``. A call that times out before it starts is abandoned and never runs;
a call already running cannot be interrupted and is reported as still running.
"""
from __future__ import annotations

import collections
import threading
import time
import traceback
from typing import Any, Callable


class _Call:
    __slots__ = ("fn", "lock", "started", "abandoned", "done", "result", "error", "event")

    def __init__(self, fn):
        self.fn = fn
        self.lock = threading.Lock()
        self.started = False
        self.abandoned = False
        self.done = False
        self.result = None
        self.error = None
        self.event = threading.Event()


class DispatchTimeout(Exception):
    def __init__(self, started: bool):
        super().__init__("main thread busy" if not started else "still running on main thread")
        self.started = started


class Dispatcher:
    def __init__(self):
        self._q: collections.deque[_Call] = collections.deque()
        self._lock = threading.Lock()
        self.main_thread_id: int | None = None
        self.pumped = 0
        self.last_pump = 0.0

    def submit(self, fn: Callable[[], Any]) -> _Call:
        c = _Call(fn)
        with self._lock:
            self._q.append(c)
        return c

    def call(self, fn: Callable[[], Any], timeout: float = 60.0) -> Any:
        if self.main_thread_id is not None and threading.get_ident() == self.main_thread_id:
            return fn()  # already on main thread
        c = self.submit(fn)
        if not c.event.wait(timeout):
            with c.lock:
                if not c.started:
                    c.abandoned = True
                    raise DispatchTimeout(False)
            raise DispatchTimeout(True)
        if c.error is not None:
            raise c.error
        return c.result

    def pending(self) -> int:
        with self._lock:
            return len(self._q)

    def pump(self, budget: float = 0.05) -> int:
        """Run queued calls on the calling (main) thread for up to *budget* seconds."""
        self.main_thread_id = threading.get_ident()
        self.last_pump = time.time()
        end = time.perf_counter() + budget
        n = 0
        while True:
            with self._lock:
                if not self._q:
                    break
                c = self._q.popleft()
            with c.lock:
                if c.abandoned:
                    continue
                c.started = True
            try:
                c.result = c.fn()
            except BaseException as e:  # never leak into bpy timers (SystemExit would kill Blender)
                if not isinstance(e, Exception):
                    e = RuntimeError(f"{type(e).__name__}: {e}")
                e.__mf_traceback__ = traceback.format_exc()
                c.error = e
            finally:
                c.done = True
                c.event.set()
                n += 1
                self.pumped += 1
            if time.perf_counter() > end:
                break
        return n


DISPATCHER = Dispatcher()
