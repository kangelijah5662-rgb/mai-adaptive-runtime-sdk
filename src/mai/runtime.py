"""Application facade with an exclusive service and append-only decision log."""

from contextlib import contextmanager
import json
import os
import threading
import time
import uuid
from .daemon import dedicated
from .engine import TaskError
from .specialists import RecoveringScheduler


class Runtime:
    def __init__(self, app, scheduler, log, registry=None):
        self.app, self.scheduler, self.log, self.registry = (
            app,
            scheduler,
            log,
            registry,
        )
        self.lock = threading.Lock()
        self.closed = False
        self.log_lock = threading.Lock()

    def record(self, **row):
        with self.log_lock:
            self._write(row)

    def _write(self, row):
        self.log.write(
            json.dumps(dict(utc_epoch=time.time(), **row), allow_nan=False) + "\n"
        )
        self.log.flush()

    def execute(self, intent, fields, *, allow_models=(), quality=0, timeout=15):
        import math

        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("timeout")
        start = time.monotonic()
        token = uuid.uuid4().hex
        if self.closed:
            raise TaskError("closed")
        if not self.lock.acquire(timeout=timeout):
            self.record(
                id=token,
                status="queue_timeout",
                queue_ms=(time.monotonic() - start) * 1000,
            )
            raise TaskError("queue_timeout")
        queue = (time.monotonic() - start) * 1000
        first = len(self.scheduler.audit)
        status = "failed"
        plugin = None
        try:
            if self.closed:
                raise TaskError("closed")
            remaining = timeout - (time.monotonic() - start)
            if remaining <= 0:
                raise TaskError("queue_timeout")
            if self.registry and intent in {x["id"] for x in self.registry.catalog()}:
                plugin = intent
                spec = next(x for x in self.registry.catalog() if x["id"] == intent)
                size = spec["estimated_mib"]
                from .scheduling import memory

                state = memory()
                s = self.scheduler
                if s.broken:
                    raise TaskError("discard_service")
                if (
                    intent not in self.registry.allow
                    or not self.registry.grants.issuperset(spec["permissions"])
                ):
                    raise TaskError("denied")
                if (
                    size > min(s.budget, self.registry.memory_mib)
                    or state["available"] < size + s.reserve
                ):
                    raise TaskError("budget")
                s.server.deadline = start + timeout
                if s.live:
                    s.sync()
                while s.live and (
                    sum(s.reported.values()) + size > s.budget
                    or state["pressure"] >= s.pressure
                ):
                    s.drop(next(iter(s.live)), "plugin_headroom")
                if time.monotonic() >= start + timeout:
                    raise TaskError("timeout")
                out = self.registry.execute(intent, **fields)
                s.event("plugin", version=spec["version"], memory=state)
            else:
                out = self.scheduler.run(
                    self.app,
                    intent,
                    fields,
                    allow_models=allow_models,
                    quality=quality,
                    timeout=remaining,
                )
            if time.monotonic() - start > timeout:
                raise TaskError("timeout")
            status = "ok"
            return out
        except TaskError as exc:
            status = str(exc)
            raise
        finally:
            try:
                self.record(
                    id=token,
                    status=status,
                    plugin=plugin,
                    queue_ms=queue,
                    total_ms=(time.monotonic() - start) * 1000,
                    events=self.scheduler.audit[first:],
                )
            finally:
                del self.scheduler.audit[first:]
                self.lock.release()


@contextmanager
def runtime(app, models, *, audit_path, registry=None, **settings):
    """One serial host. Use a fresh private audit file. Never accept a service URL."""
    with (
        open(
            audit_path, "x", encoding="utf8", opener=lambda p, f: os.open(p, f, 0o600)
        ) as log,
        dedicated() as server,
    ):
        scheduler = RecoveringScheduler(server, models, **settings)
        host = Runtime(app, scheduler, log, registry)
        host.record(
            policy=scheduler.policy,
            slots=scheduler.slots,
            budget=scheduler.budget,
            ttl=scheduler.ttl,
            reserve=scheduler.reserve,
            pressure=scheduler.pressure,
        )
        try:
            yield host
        finally:
            with host.lock:
                host.closed = True
                first = len(scheduler.audit)
                try:
                    if not scheduler.broken:
                        scheduler.close()
                finally:
                    host.record(
                        discard=scheduler.broken, events=scheduler.audit[first:]
                    )
