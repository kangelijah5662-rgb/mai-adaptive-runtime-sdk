"""Bounded, explicitly independent translations with a shared deadline."""

import math
import time
from .engine import TaskError
from .routing import choose, RETRYABLE
from .scheduling import memory


def translate_batch(
    app,
    items,
    *,
    models=False,
    retry=False,
    grouped=True,
    timeout=90,
    emit=lambda e: None,
):
    start = time.monotonic()
    if models is not True:
        raise TaskError("models_disabled")
    if (
        type(timeout) not in (float, int)
        or not math.isfinite(timeout)
        or not 0 < timeout <= 90
    ):
        raise TaskError("limits")
    if not isinstance(items, list) or not 1 <= len(items) <= 32:
        raise TaskError("batch_input")
    for item in items:
        if (
            not isinstance(item, dict)
            or set(item) != {"goal", "text"}
            or item["goal"] not in ("english", "chinese")
            or not isinstance(item["text"], str)
            or not item["text"].strip()
            or len(item["text"]) > 450
            or len(item["text"].encode()) > 1200
        ):
            raise TaskError("batch_input")
    items = [dict(x) for x in items]
    deadline = start + timeout
    app.residency(False)
    app.memo.clear()
    app.connect()
    s = app.scheduler
    s.server.deadline = deadline
    live = set(s.sync())
    pool = {m.name: m for m in app.models}
    options = s.feasible(
        set(pool), 0, (deadline - time.monotonic()) * 1000, memory(), 0
    )
    checked = bool(app.helper and app.helper.is_file())
    results = []
    for item in items:
        pick, rows = choose(
            app.costs, pool, options, item["goal"], item["text"], checked
        )
        results.append(
            dict(
                selected=pick["name"],
                candidates=rows,
                attempts=[],
                status="pending",
                value=None,
            )
        )
    order = []

    def attempt(i, name):
        row = results[i]
        if deadline <= time.monotonic() or s.broken:
            row["status"] = "discard_service" if s.broken else "timeout"
            return
        candidate = next(c for c in row["candidates"] if c["name"] == name)
        item = items[i]
        order.append(i)
        emit(dict(event="step", skill=f"{i + 1}/{len(items)} · {name}"))
        t = time.monotonic()
        try:
            if t >= deadline:
                raise TaskError("timeout")
            # generate() checks availability, memory, deadline and digest again per item.
            value = app.transform(pool[name], item["goal"], item["text"], deadline - t)
            if time.monotonic() > deadline:
                raise TaskError("timeout")
            row.update(status="ok", value=value)
        except TaskError as exc:
            row["status"] = str(exc)
        ms = (time.monotonic() - t) * 1000
        row["attempts"].append(dict(name=name, status=row["status"], ms=ms))
        row["completed_ms"] = (time.monotonic() - start) * 1000
        if row["status"] == "ok" or row["status"] in RETRYABLE:
            app.costs.observe(candidate["key"], ms, row["status"] == "ok")

    def alternate(i):
        row = results[i]
        if retry is True and row["status"] in RETRYABLE:
            return next(
                (r["name"] for r in row["candidates"] if r["name"] != row["selected"]),
                None,
            )
        return None

    first = [(i, r["selected"]) for i, r in enumerate(results)]
    if grouped:
        first.sort(key=lambda pair: (pair[1] not in live, pair[1]))
    for i, name in first:
        attempt(i, name)
        if not grouped and (other := alternate(i)):
            attempt(i, other)
    if grouped:
        pending = [(i, other) for i in range(len(items)) if (other := alternate(i))]
        for i, name in sorted(
            pending, key=lambda pair: (pair[1] not in s.live, pair[1])
        ):
            attempt(i, name)
    passed = sum(r["status"] == "ok" for r in results)
    lines = [
        f"{i + 1}. " + (r["value"] or "[" + r["status"] + "]")
        for i, r in enumerate(results)
    ]
    return dict(
        ok=passed == len(items),
        error=None if passed == len(items) else "batch_partial",
        values={"batch": "\n".join(lines)},
        items=results,
        order=order,
        grouped=grouped,
        completed=passed,
        total_ms=(time.monotonic() - start) * 1000,
    )
