# SPDX-License-Identifier: GPL-3.0-or-later
"""Job records: ids, idempotency keys, progress, cancel, history (bpy-free)."""
from __future__ import annotations

import collections
import threading
import time
import uuid

QUEUED, RUNNING, DONE, FAILED, CANCELLED = "queued", "running", "done", "failed", "cancelled"
TERMINAL = {DONE, FAILED, CANCELLED}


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

    def to_dict(self, with_result: bool = True) -> dict:
        d = {"job_id": self.id, "kind": self.kind, "summary": self.summary, "status": self.status,
             "progress": round(self.progress, 3), "message": self.message,
             "created": self.created, "started": self.started, "finished": self.finished,
             "cancel_requested": self.cancel_requested}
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
        if j.status == QUEUED and j.call is not None:
            with j.call.lock:
                if not j.call.started:
                    j.call.abandoned = True
                    j.status = CANCELLED
                    j.finished = time.time()
                    j.error = {"code": "cancelled", "message": "cancelled before start"}
                    j.done_event.set()
        return j

    def recent(self, n: int = 20) -> list[dict]:
        with self._lock:
            return [j.to_dict(with_result=False) for j in list(self._jobs.values())[-n:]]


JOBS = JobStore()
