"""Bounded DAG execution. Handlers are trusted host adapters, never user code."""

from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from dataclasses import dataclass
from copy import deepcopy
import math
import time
from .engine import TaskError


@dataclass(frozen=True)
class Node:
    id: str
    capability: str
    after: tuple[str, ...] = ()


@dataclass(frozen=True)
class Handler:
    run: object
    mib: int
    lane: str = ""


def execute_graph(nodes, handlers, *, allow=(), workers=4, budget=512, timeout=60):
    nodes = list(nodes)
    handlers = dict(handlers)
    allow = frozenset(allow)
    if (
        type(workers) is not int
        or not 1 <= workers <= 32
        or type(budget) is not int
        or budget < 1
        or not math.isfinite(timeout)
        or timeout <= 0
    ):
        raise ValueError("limits")
    pending = {n.id: n for n in nodes}
    if len(nodes) > 4096 or len(pending) != len(nodes) or any(not n.id for n in nodes):
        raise TaskError("ids")
    for n in nodes:
        if n.capability not in allow or n.capability not in handlers:
            raise TaskError("denied")
        h = handlers[n.capability]
        if type(h.mib) is not int or not 0 < h.mib <= budget:
            raise TaskError("budget")
        if not set(n.after) <= pending.keys():
            raise TaskError("dependency")
    seen = set()
    while len(seen) < len(nodes):
        ready = {n.id for n in nodes if set(n.after) <= seen} - seen
        if not ready:
            raise TaskError("cycle")
        seen.update(ready)
    start = time.monotonic()
    deadline = start + timeout
    done = {}
    running = {}
    lanes = set()
    used = peak = 0

    def work(n, h, state):
        now = time.monotonic()
        result = None
        status = "ok"
        try:
            if now >= deadline:
                raise TaskError("timeout")
            result = h.run(n.id, state, deadline - now)
            if time.monotonic() > deadline:
                raise TaskError("timeout")
        except TaskError as exc:
            status = str(exc) if str(exc) != "ok" else "handler_failed"
            result = None
        except Exception:
            status = "handler_failed"
            result = None
        return dict(
            status=status,
            result=result,
            queue_ms=(now - start) * 1000,
            run_ms=(time.monotonic() - now) * 1000,
        )

    with ThreadPoolExecutor(max_workers=workers) as pool:
        while pending or running:
            for key, n in list(pending.items()):
                if not set(n.after) <= done.keys():
                    continue
                if (
                    any(done[k]["status"] != "ok" for k in n.after)
                    or time.monotonic() >= deadline
                ):
                    done[key] = dict(
                        status="blocked"
                        if any(done[k]["status"] != "ok" for k in n.after)
                        else "timeout",
                        result=None,
                    )
                    del pending[key]
                    continue
                h = handlers[n.capability]
                if len(running) >= workers or h.lane in lanes or used + h.mib > budget:
                    continue
                state = {k: deepcopy(done[k]["result"]) for k in n.after}
                if h.lane:
                    lanes.add(h.lane)
                used += h.mib
                peak = max(peak, used)
                running[pool.submit(work, n, h, state)] = (key, h)
                del pending[key]
            if running:
                for f in wait(running, return_when=FIRST_COMPLETED).done:
                    key, h = running.pop(f)
                    done[key] = f.result()
                    used -= h.mib
                    lanes.discard(h.lane)
    return dict(
        nodes=done, peak_reserved_mib=peak, wall_ms=(time.monotonic() - start) * 1000
    )
