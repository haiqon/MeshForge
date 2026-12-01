# SPDX-License-Identifier: GPL-3.0-or-later
"""Job records: ids, idempotency keys, progress, cancel, history, retry of transient failures and
per-operation duration statistics (bpy-free).

Retry policy (``RetryPolicy`` + ``JobStore.start``): only *transient* failures are retried, i.e. the
dispatcher could not start the work on Blender's main thread within ``start_timeout``
(``main_thread_busy``), or the work reported one of ``TRANSIENT_CODES`` / raised ``TransientError``
before doing anything. Operation errors (invalid params, geometry failures, internal errors) are
never retried. A call that already started on the main thread cannot be interrupted and is always
awaited, never re-submitted. Backoff is exponential: ``backoff_base * 2**(attempt-1)`` seconds
(capped at ``MAX_BACKOFF``). Cancelling the job stops any further attempt.

MCP: every job-backed tool accepts the common argument ``retry {max_attempts, backoff_base, start_timeout}``
(mcp/tools.py ``_run_job`` -> ``JOBS.start``); without it a job is submitted once and waits for the main
thread indefinitely (legacy behaviour). ``attempts`` / ``last_error`` / ``next_retry_at`` are part of
``Job.to_dict()`` and of the tool replies.
"""
from __future__ import annotations

import collections
import threading
import time
import uuid

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
TERMINAL = {DONE, FAILED, CANCELLED}
TRANSIENT_CODES = frozenset({"main_thread_busy", "dispatch_timeout"})
MAX_ATTEMPTS_LIMIT = 5
MAX_BACKOFF = 60.0


class TransientError(Exception):
    """Raised by job work that could not run *yet* (nothing was changed); eligible for a retry."""

    def __init__(self, message: str, code: str = "main_thread_busy"):
        super().__init__(message)
        self.code = code if code in TRANSIENT_CODES else "main_thread_busy"


class RetryPolicy:
    """max_attempts 1 (= no retry, default) .. 5; backoff_base seconds; start_timeout = how long one
    attempt may wait for the main thread before it counts as ``main_thread_busy``."""

    __slots__ = ("max_attempts", "backoff_base", "start_timeout")

    def __init__(self, max_attempts: int = 1, backoff_base: float = 1.0, start_timeout: float = 30.0):
        if isinstance(max_attempts, bool) or not isinstance(max_attempts, int) \
                or not 1 <= max_attempts <= MAX_ATTEMPTS_LIMIT:
            raise ValueError(f"max_attempts must be an integer 1..{MAX_ATTEMPTS_LIMIT}")
        for label, v, lo in (("backoff_base", backoff_base, 0.0), ("start_timeout", start_timeout, 0.001)):
            if isinstance(v, bool) or not isinstance(v, (int, float)) or not lo <= v <= 3600.0:
                raise ValueError(f"{label} must be a number {lo}..3600 seconds")
        self.max_attempts = max_attempts
        self.backoff_base = float(backoff_base)
        self.start_timeout = float(start_timeout)

    def delay(self, attempt: int) -> float:
        """Seconds to wait after failed attempt number *attempt* (1-based)."""
        return min(MAX_BACKOFF, self.backoff_base * (2 ** max(0, attempt - 1)))

    def to_dict(self) -> dict:
        return {"max_attempts": self.max_attempts, "backoff_base": self.backoff_base,
                "start_timeout": self.start_timeout}


class DurationStats:
    """Rolling per-operation durations (last *window* successful runs), in memory only."""

    def __init__(self, window: int = 20):
        self.window = window
        self._d: dict[str, collections.deque] = {}
        self._lock = threading.Lock()

    def record(self, name: str, seconds: float) -> None:
        with self._lock:
            self._d.setdefault(name, collections.deque(maxlen=self.window)).append(float(seconds))

    def estimate(self, name: str) -> dict:
        with self._lock:
            v = list(self._d.get(name, ()))
        if not v:
            return {"expected_seconds": None, "samples": 0, "window": self.window}
        return {"expected_seconds": sum(v) / len(v), "samples": len(v), "window": self.window,
                "min_seconds": min(v), "max_seconds": max(v), "last_seconds": v[-1]}

    def clear(self, name: str | None = None) -> None:
        with self._lock:
            if name is None:
                self._d.clear()
            else:
                self._d.pop(name, None)


DURATIONS = DurationStats()


class Job:
    def __init__(self, kind: str, summary: str, idempotency_key: str | None = None):
        self.id = "job_" + uuid.uuid4().hex[:16]
        self.kind = kind
        self.summary = summary
        self.idempotency_key = idempotency_key
        self.status = QUEUED
        self.progress = 0.0
        self.message = ""
        self.result = None
        self.error = None
        self.created = time.time()
        self.started = None
        self.finished = None
        self.cancel_requested = False
        self.done_event = threading.Event()
        self.call = None  # dispatcher _Call, for abandoning queued work
        self.attempts = 0            # attempts started so far (retry policy)
        self.max_attempts = 1
        self.last_error = None       # last transient failure {code, message, attempt, time}
        self.next_retry_at = None    # epoch seconds of the next attempt while backing off
        self.cancel_event = threading.Event()   # wakes a backoff wait
        self.lock = threading.Lock()

    def finish(self, status: str, error: dict | None = None) -> bool:
        """Move to a terminal state once; later calls are ignored (returns False)."""
        with self.lock:
            if self.status in TERMINAL:
                return False
            self.status = status
            if error is not None:
                self.error = error
            self.next_retry_at = None
            self.finished = time.time()
        self.done_event.set()
        return True

    def to_dict(self, with_result: bool = True) -> dict:
        d = {"job_id": self.id, "kind": self.kind, "summary": self.summary, "status": self.status,
             "progress": round(self.progress, 3), "message": self.message,
             "created": self.created, "started": self.started, "finished": self.finished,
             "cancel_requested": self.cancel_requested,
             "attempts": self.attempts, "max_attempts": self.max_attempts,
             "last_error": self.last_error, "next_retry_at": self.next_retry_at}
        if self.started and self.finished:
            d["elapsed"] = round(self.finished - self.started, 4)
        if with_result:
            d["result"] = self.result
            d["error"] = self.error
        return d


class JobStore:
    def __init__(self, keep: int = 500):
        self._jobs: "collections.OrderedDict[str, Job]" = collections.OrderedDict()
        self._idem: dict[str, str] = {}
        self._lock = threading.Lock()
        self.keep = keep

    def create(self, kind: str, summary: str, idempotency_key: str | None = None,
               fingerprint: str | None = None) -> tuple["Job | None", bool]:
        """Return (job, is_new). The existing job is returned for a repeated idempotency key with the same
        request fingerprint; (None, False) when the key was used for a different request."""
        with self._lock:
            if idempotency_key and idempotency_key in self._idem:
                j = self._jobs.get(self._idem[idempotency_key])
                if j is not None:
                    if fingerprint is not None and getattr(j, "fingerprint", None) not in (None, fingerprint):
                        return None, False
                    return j, False
            j = Job(kind, summary, idempotency_key)
            j.fingerprint = fingerprint
            self._jobs[j.id] = j
            if idempotency_key:
                self._idem[idempotency_key] = j.id
            while len(self._jobs) > self.keep:
                old_id, old = self._jobs.popitem(last=False)
                if old.idempotency_key:
                    self._idem.pop(old.idempotency_key, None)
            return j, True

    def get(self, job_id: str) -> Job | None:
        with self._lock:
            return self._jobs.get(job_id)

    def cancel(self, job_id: str) -> Job | None:
        j = self.get(job_id)
        if j is None or j.status in TERMINAL:
            return j
        j.cancel_requested = True
        j.cancel_event.set()         # stops a retry backoff wait: no further attempt is made
        if j.status == QUEUED and j.call is not None:
            with j.call.lock:
                if not j.call.started:
                    j.call.abandoned = True
                    j.finish(CANCELLED, {"code": "cancelled", "message": "cancelled before start"})
        return j

    def start(self, job: Job, fn, dispatcher, policy: RetryPolicy | None = None) -> threading.Thread:
        """Run ``fn(job)`` on the dispatcher's main thread under *policy* (driver = daemon thread).

        ``fn`` returns the job result (a dict envelope with ``status``) or raises. The job ends ``done`` /
        ``failed`` / ``cancelled``; ``job.attempts``, ``last_error`` and ``next_retry_at`` describe retries."""
        policy = policy or RetryPolicy()
        job.max_attempts = policy.max_attempts
        t = threading.Thread(target=self._drive, args=(job, fn, dispatcher, policy), daemon=True,
                             name=f"meshforge-{job.id}")
        t.start()
        return t

    @staticmethod
    def _drive(job: Job, fn, dispatcher, policy: RetryPolicy) -> None:
        cancelled = {"code": "cancelled", "message": "cancelled before start"}
        while True:
            if job.status in TERMINAL:
                return
            if job.cancel_requested:
                job.finish(CANCELLED, cancelled)
                return
            job.attempts += 1
            job.next_retry_at = None
            outcome: dict = {}

            def main(outcome=outcome):
                if job.cancel_requested or job.status in TERMINAL:
                    outcome["cancelled"] = True
                    return
                job.status = RUNNING
                job.started = job.started or time.time()
                outcome["result"] = fn(job)

            call = dispatcher.submit(main)
            job.call = call
            transient = None
            if not call.event.wait(policy.start_timeout):
                with call.lock:
                    if not call.started:
                        call.abandoned = True      # never runs: safe to submit again
                        transient = {"code": "main_thread_busy", "message":
                                     f"Blender main thread did not start the job within {policy.start_timeout:g}s"}
                if transient is None:
                    call.event.wait()              # already running: cannot be interrupted, never re-submitted
            if job.status in TERMINAL:             # cancelled while queued
                return
            if transient is None:
                err = call.error
                if isinstance(err, TransientError):
                    transient = {"code": err.code, "message": str(err)}
                elif err is not None:
                    job.finish(FAILED, {"code": "internal_error", "message": f"{type(err).__name__}: {err}"})
                    return
                elif outcome.get("cancelled"):
                    job.finish(CANCELLED, cancelled)
                    return
                else:
                    res = outcome.get("result")
                    st = res.get("status") if isinstance(res, dict) else "ok"
                    e = res.get("error") if isinstance(res, dict) else None
                    if st == "failed" and isinstance(e, dict) and e.get("code") in TRANSIENT_CODES:
                        transient = {"code": e["code"], "message": str(e.get("message", ""))}
                    else:
                        job.result = res
                        job.finish({"cancelled": CANCELLED, "failed": FAILED, "invalid": FAILED}.get(st, DONE))
                        return
            job.last_error = {**transient, "attempt": job.attempts, "time": time.time()}
            if job.attempts >= policy.max_attempts:
                job.finish(FAILED, {**transient, "details": {"attempts": job.attempts,
                                                             "max_attempts": policy.max_attempts}})
                return
            delay = policy.delay(job.attempts)
            with job.lock:
                if job.status in TERMINAL:
                    return
                job.status = QUEUED
                job.next_retry_at = time.time() + delay
                job.message = (f"retry {job.attempts + 1}/{policy.max_attempts} in {delay:g}s "
                               f"after {transient['code']}")
            if job.cancel_event.wait(delay):
                job.finish(CANCELLED, {"code": "cancelled", "message": "cancelled while waiting to retry"})
                return

    def recent(self, n: int = 20) -> list[dict]:
        with self._lock:
            return [j.to_dict(with_result=False) for j in list(self._jobs.values())[-n:]]


JOBS = JobStore()
