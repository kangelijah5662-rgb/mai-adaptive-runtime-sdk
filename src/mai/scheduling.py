"""Serial scheduling for a dedicated server. All durations in milliseconds unless named."""

import math
import time
import threading
from contextlib import contextmanager
from dataclasses import dataclass
import psutil
from .daemon import Client
from .engine import TaskError
from .registry import PLANS, ALIASES, CAPABILITIES

clock = time.monotonic
POLICIES = ("rules", "resident", "immediate", "ttl", "lru", "adaptive")


@dataclass(frozen=True)
class Model:
    name: str
    digest: str
    mib: int
    quality: float
    load_ms: float = 800
    infer_ms: float = 200

    def __post_init__(self):
        if (
            not self.name
            or not self.digest
            or type(self.mib) is not int
            or self.mib < 1
            or not 0 <= self.quality <= 1
            or not all(
                math.isfinite(v) and v > 0 for v in (self.load_ms, self.infer_ms)
            )
        ):
            raise ValueError("invalid_profile")


def memory():
    v = psutil.virtual_memory()
    return dict(
        available=v.available // 2**20,
        pressure=round(1 - v.available / v.total, 5),
        rss=psutil.Process().memory_info().rss,
        swap=psutil.swap_memory().used,
    )


class Scheduler:
    def __init__(
        self,
        server,
        models,
        *,
        policy="adaptive",
        slots=2,
        budget=3072,
        reserve=384,
        ttl=3,
        pressure=0.95,
        rule_quality=None,
    ):
        if (
            policy not in POLICIES
            or any(type(n) is not int or n <= 0 for n in (slots, budget, ttl))
            or type(reserve) is not int
            or reserve < 0
            or not 0 < pressure <= 1
        ):
            raise ValueError("configuration")
        self.rule_quality = dict(rule_quality or {})
        if any(k not in PLANS or not 0 <= v <= 1 for k, v in self.rule_quality.items()):
            raise ValueError("rule_quality")
        self.reported = {}
        self.server = server
        models = list(models)
        self.models = {m.name: m for m in models}
        if len(self.models) != len(models):
            raise ValueError("duplicate_model")
        self.policy, self.slots, self.budget, self.reserve, self.ttl, self.pressure = (
            policy,
            slots,
            budget,
            reserve,
            ttl,
            pressure,
        )
        self.live = {}
        self.history = {}
        self.audit = []
        self.lock = threading.Lock()
        self.start = clock()
        self.broken = False
        self.tool_ms = 5.0

    def event(self, action, **data):
        e = dict(action=action, at=round((clock() - self.start) * 1000, 3), **data)
        self.audit.append(e)
        return e

    def sync(self):
        actual = {x["name"]: x for x in self.server.call("ps")["models"]}
        if any(
            n not in self.live or self.models[n].digest != x["digest"]
            for n, x in actual.items()
        ):
            self.broken = True
            raise TaskError("foreign_resident")
        for n in list(self.live):
            if n not in actual:
                del self.live[n]
                self.event("absent", name=n, ms=None)
        self.reported = {
            k: max(self.models[k].mib, v.get("size", 0) / 2**20)
            for k, v in actual.items()
        }
        return actual

    def installed(self):
        return {(x["name"], x["digest"]) for x in self.server.call("tags")["models"]}

    @contextmanager
    def timed(self, action, name, **details):
        e = self.event(action, name=name, **details)
        t = clock()
        try:
            yield e
            e["ok"] = True
        except Exception as exc:
            e.update(ok=False, error=type(exc).__name__)
            raise
        finally:
            e["ms"] = round((clock() - t) * 1000, 3)

    def drop(self, n, why):
        if n not in self.sync():
            return
        m = self.models[n]
        if (n, m.digest) not in self.installed():
            raise TaskError("digest_changed")
        with self.timed("unload", n, reason=why) as timing:
            self.server.call("generate", dict(model=n, stream=False, keep_alive=0))
            for _ in range(100):
                if n not in self.sync():
                    break
                time.sleep(0.05)
            else:
                raise TaskError("unload_timeout")
        self.update(n, "unload", timing["ms"])

    def close(self):
        with self.lock:
            if self.broken:
                raise TaskError("discard_service")
            self.server.deadline = clock() + 15
            for n in list(self.live):
                self.drop(n, "close")

    def duration(self, m, mem):
        if self.policy == "ttl":
            return self.ttl
        if self.policy != "adaptive":
            return -1 if self.policy in ("resident", "lru") else 60
        h = self.history.get(m.name, {})
        ratio = h.get("load", m.load_ms) / max(1, h.get("infer", m.infer_ms))
        gap = max(0.1, h.get("gap", 1))
        headroom = max(0.1, min(1, (self.pressure - mem["pressure"]) * 6))
        return max(1, min(120, round(self.ttl * headroom * (1 + ratio / (1 + gap)))))

    def rank(self, allowed, quality, remaining, mem, tool_mib):
        return min(self.feasible(allowed, quality, remaining, mem, tool_mib))

    def feasible(self, allowed, quality, remaining, mem, tool_mib):
        installed = self.installed()
        options = []
        for n, m in self.models.items():
            h = self.history.get(n, {})
            hit = n in self.live
            load = h.get("load", m.load_ms)
            infer = h.get("infer", m.infer_ms)
            victims = []
            used = sum(self.reported.get(k, self.models[k].mib) for k in self.live)
            for k in self.live:
                if hit or (
                    len(self.live) - len(victims) < self.slots
                    and used + m.mib + tool_mib <= self.budget
                ):
                    break
                victims.append(k)
                used -= self.reported.get(k, self.models[k].mib)
            cost = (
                infer
                + (0 if hit else load)
                + self.tool_ms
                + sum(self.history.get(k, {}).get("unload", 100) for k in victims)
                + (h.get("unload", 100) if self.policy == "immediate" else 0)
            )
            reason = next(
                (
                    why
                    for bad, why in [
                        (n not in allowed, "permission"),
                        ((n, m.digest) not in installed, "unavailable"),
                        (m.quality < quality, "quality"),
                        (
                            m.mib + tool_mib > self.budget
                            or (hit and used + tool_mib > self.budget),
                            "budget",
                        ),
                        (
                            mem["pressure"] >= self.pressure
                            or mem["available"]
                            < self.reserve + tool_mib + (0 if hit else m.mib),
                            "pressure",
                        ),
                        (cost > remaining, "deadline"),
                    ]
                    if bad
                ),
                None,
            )
            self.event(
                "candidate",
                name=n,
                digest=m.digest,
                hit=hit,
                estimated_mib=m.mib,
                tool_mib=tool_mib,
                slot_limit=self.slots,
                budget_mib=self.budget,
                reserve_mib=self.reserve,
                pressure_limit=self.pressure,
                quality=m.quality,
                required=quality,
                load=load,
                infer=infer,
                estimate=cost,
                tool_ms=self.tool_ms,
                remaining=remaining,
                victims=victims,
                reject=reason,
            )
            if not reason:
                options.append((cost, n, victims))
        if not options:
            raise TaskError("no_feasible_model")
        return options

    def update(self, n, key, value):
        h = self.history.setdefault(n, {})
        h[key] = 0.7 * h.get(key, value) + 0.3 * value

    @contextmanager
    def lease(self, n, victims, mem, tool_mib=0):
        m = self.models[n]
        for v in victims:
            self.drop(v, "capacity")
        if (n, m.digest) not in self.installed():
            raise TaskError("unavailable")
        hit = n in self.sync()
        now = memory()
        if now["pressure"] >= self.pressure or now[
            "available"
        ] < self.reserve + tool_mib + (0 if hit else m.mib):
            raise TaskError("pressure")
        h = self.history.setdefault(n, {})
        if "last" in h:
            self.update(n, "gap", clock() - h["last"])
        client = Client(self.server, n, m.digest)
        client.keep = self.duration(m, now)
        self.event("select", name=n, hit=hit, keep_s=client.keep)
        if sum(self.reported.values()) + tool_mib + (
            0 if hit else m.mib
        ) > self.budget or (not hit and len(self.live) >= self.slots):
            raise TaskError("budget")
        if not hit:
            with self.timed("load", n, reload=bool(h.get("loads"))) as e:
                self.server.call(
                    "generate",
                    dict(
                        model=n,
                        stream=False,
                        keep_alive=client.keep,
                        options={"num_ctx": 1024},
                    ),
                )
                self.live[n] = clock()
                actual = self.sync()
                if n not in actual:
                    raise TaskError("load_missing")
                e["reported"] = actual[n].get("size")
                if (
                    sum(
                        max(self.models[k].mib, x.get("size", 0) / 2**20)
                        for k, x in actual.items()
                    )
                    + tool_mib
                    > self.budget
                ):
                    self.drop(n, "reported_budget")
                    raise TaskError("budget")
            self.update(n, "load", e["ms"])
            h["loads"] = h.get("loads", 0) + 1
        self.live.pop(n, None)
        self.live[n] = clock()
        client.active = True
        try:
            yield client
        except (OSError, RuntimeError, psutil.Error):
            self.broken = True
            raise
        finally:
            client.active = False
            h["last"] = clock()
            if (
                self.policy == "immediate"
                and not self.broken
                and clock() < self.server.deadline
            ):
                self.drop(n, "immediate")

    def run(self, app, intent, fields, *, allow_models=(), quality=0, timeout=15):
        if not 0 <= quality <= 1 or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError("limits")
        start = clock()
        deadline = start + min(timeout, app.timeout_s)
        acquired = self.lock.acquire(timeout=deadline - start)
        queue = (clock() - start) * 1000
        status = "failed"
        try:
            if not acquired:
                raise TaskError("queue_timeout")
            if self.broken:
                raise TaskError("discard_service")
            self.server.deadline = deadline
            plan = PLANS.get(ALIASES.get(intent, intent))
            mem = memory()
            self.event(
                "request",
                kind=list(plan or []),
                allowed=sorted(app.allow),
                memory=mem,
                quality=quality,
                timeout_s=deadline - start,
            )
            if plan and not app.allow.issuperset(plan):
                raise TaskError("denied")
            known = ALIASES.get(intent, intent)
            rating = self.rule_quality.get(known)
            if plan and rating is not None and rating < quality:
                self.event("reject", reason="rule_quality", rating=rating)
                raise TaskError("rule_quality")
            if plan and self.policy != "resident":
                size = max(CAPABILITIES[k].estimated_mib for k in plan)
                if size > self.budget or mem["available"] < self.reserve + size:
                    raise TaskError("budget")
                if self.live:
                    self.sync()
                    while self.live and (
                        sum(self.reported.get(k, self.models[k].mib) for k in self.live)
                        + size
                        > self.budget
                        or (
                            self.policy == "adaptive"
                            and mem["pressure"] >= self.pressure
                        )
                    ):
                        self.drop(next(iter(self.live)), "rule_headroom")
                self.event("rule", reason="exact", rating=rating)
                route = intent
            else:
                if self.policy == "rules":
                    raise TaskError("unsupported")
                tools = app.allow.intersection({"profit", "language"})
                tools = {
                    k
                    for k in tools
                    if CAPABILITIES[k].estimated_mib <= app.memory_mib
                    and (k != "language" or (app.helper and app.helper.is_file()))
                }
                if not tools:
                    raise TaskError("denied")
                size = max(CAPABILITIES[k].estimated_mib for k in tools)
                self.sync()
                if self.policy == "adaptive" and mem["pressure"] >= self.pressure:
                    for n in list(self.live):
                        self.drop(n, "pressure")
                    raise TaskError("pressure")
                _, n, victims = self.rank(
                    set(allow_models), quality, (deadline - clock()) * 1000, mem, size
                )
                with self.lease(n, victims, mem, size) as client:
                    if clock() >= deadline:
                        raise TimeoutError
                    with self.timed("infer", n) as e:
                        route = client.choose(intent, fields, tools)
                        e.update(route=route, backend_ns=client.stats)
                    self.update(n, "infer", e["ms"])
            if clock() >= deadline:
                raise TaskError("timeout")
            tool_start = clock()
            out = app._run(PLANS[ALIASES.get(route, route)], fields, deadline=deadline)
            self.tool_ms = 0.7 * self.tool_ms + 0.3 * (clock() - tool_start) * 1000
            if clock() > deadline:
                raise TaskError("timeout")
            status = "ok"
            return out
        except TaskError as exc:
            status = str(exc)
            if acquired and status in {
                "unload_timeout",
                "digest_changed",
                "load_missing",
            }:
                self.broken = True
            raise
        except TimeoutError as exc:
            if acquired:
                self.broken = True
            status = "timeout"
            raise TaskError(status) from exc
        except (OSError, RuntimeError, ValueError, KeyError, psutil.Error) as exc:
            if acquired and not isinstance(exc, ValueError):
                self.broken = True
            status = "backend"
            raise TaskError(status) from exc
        finally:
            try:
                self.event(
                    "finish",
                    status=status,
                    queue_ms=queue,
                    total_ms=(clock() - start) * 1000,
                    memory=memory(),
                )
            finally:
                if acquired:
                    self.lock.release()
