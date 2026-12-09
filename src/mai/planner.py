"""Closed-world backward planning. Only the host constructs capabilities."""

from dataclasses import dataclass
from pathlib import Path
import sqlite3
import threading
import math
import time
from .engine import TaskError
from .graph import Node, Handler, execute_graph


@dataclass(frozen=True)
class Skill:
    id: str
    output: str
    needs: tuple[str, ...]
    run: object
    mib: int = 1
    prior: float = 5
    lane: str = ""
    revision: str = "1"
    retry_group: str = ""


class Costs:
    """Per-device structural outcomes only. No requests, filenames or model responses."""

    def __init__(self, path=None):
        self.lock = threading.Lock()
        if path:
            Path(path).parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.db = sqlite3.connect(
            str(path) if path else ":memory:", check_same_thread=False
        )
        self.db.execute(
            "CREATE TABLE IF NOT EXISTS costs(k TEXT PRIMARY KEY,n INTEGER,ms REAL,fail REAL)"
        )

    def score(self, key, prior):
        with self.lock:
            r = self.db.execute(
                "SELECT n,ms,fail FROM costs WHERE k=?", (key,)
            ).fetchone()
        n, ms, fail = r or (0, prior, 0.0)
        return dict(
            samples=n,
            estimate_ms=round(
                (ms * n + prior * 2) / (n + 2) + fail * max(1000, prior * 3), 3
            ),
            failure_ewma=round(fail, 4),
        )

    def observe(self, key, ms, ok):
        if not math.isfinite(ms) or ms < 0:
            raise ValueError("duration")
        with self.lock, self.db:
            self.db.execute(
                "INSERT INTO costs VALUES(?,1,?,?) ON CONFLICT(k) DO UPDATE SET n=n+1,ms=.7*ms+.3*excluded.ms,fail=.7*fail+.3*excluded.fail",
                (key, ms, int(not ok)),
            )

    def clear(self):
        with self.lock, self.db:
            self.db.execute("DELETE FROM costs")

    def close(self):
        self.db.close()


class Planner:
    def __init__(self, costs):
        self.skills = {}
        self.costs = costs

    def register(self, skill):
        if (
            not skill.id
            or skill.id in self.skills
            or not skill.output
            or not callable(skill.run)
            or skill.mib < 1
            or not math.isfinite(skill.prior)
            or skill.prior <= 0
        ):
            raise ValueError("invalid_skill")
        self.skills[skill.id] = skill

    def plan(self, goals, inputs, *, allow=(), budget=2048, bucket="default", warm=()):
        grants = frozenset(allow)
        warm = frozenset(warm)
        decisions = []
        chosen = {}
        goals = tuple(dict.fromkeys(goals))
        if not goals or len(goals) > 16:
            raise TaskError("goals")

        def visit(fact, stack, known):
            if fact in inputs or fact in known:
                return 0, known
            if fact in stack or len(stack) > 24:
                raise TaskError("cycle")
            candidates = []
            for s in self.skills.values():
                if s.output != fact:
                    continue
                key = "/".join(
                    [s.id, s.revision, bucket, "warm" if s.id in warm else "cold"]
                )
                score = self.costs.score(key, s.prior * (0.25 if s.id in warm else 1))
                reason = (
                    "permission"
                    if s.id not in grants
                    else "budget"
                    if s.mib > budget
                    else None
                )
                branch = dict(known)
                total = score["estimate_ms"]
                if not reason:
                    try:
                        for need in s.needs:
                            cost, branch = visit(need, stack | {fact}, branch)
                            total += cost
                    except TaskError:
                        reason = "dependency"
                decisions.append(
                    dict(
                        skill=s.id,
                        output=fact,
                        reason=reason,
                        total_ms=round(total, 3),
                        **score,
                    )
                )
                if not reason:
                    branch[fact] = (s, key)
                    candidates.append((total, s.id, branch))
            if not candidates:
                raise TaskError("unavailable:" + fact, decisions)
            total, _, branch = min(candidates, key=lambda x: x[:2])
            return total, branch

        for g in goals:
            _, chosen = visit(g, set(), chosen)
        return chosen, decisions

    def run(
        self,
        goals,
        inputs,
        *,
        allow=(),
        budget=2048,
        workers=4,
        timeout=60,
        bucket="default",
        warm=(),
        emit=lambda e: None,
    ):
        goals = tuple(dict.fromkeys(goals))
        allow = frozenset(allow)
        warm = frozenset(warm)
        chosen, decisions = self.plan(
            goals, inputs, allow=allow, budget=budget, bucket=bucket, warm=warm
        )
        nodes = []
        handlers = {}
        attempts = {}
        for fact, (s, key) in chosen.items():
            nodes.append(Node(fact, s.id, tuple(k for k in s.needs if k in chosen)))
            alternatives = []
            if s.retry_group:
                for other in self.skills.values():
                    if (
                        other.id != s.id
                        and other.id in allow
                        and other.mib <= budget
                        and (other.output, other.needs, other.lane, other.retry_group)
                        == (s.output, s.needs, s.lane, s.retry_group)
                    ):
                        k = "/".join(
                            [
                                other.id,
                                other.revision,
                                bucket,
                                "warm" if other.id in warm else "cold",
                            ]
                        )
                        score = self.costs.score(
                            k, other.prior * (0.25 if other.id in warm else 1)
                        )
                        alternatives.append((score["estimate_ms"], other.id, other, k))
            options = [(s, key)]
            if alternatives:
                options.append(min(alternatives)[2:])
            attempts[fact] = []

            def run(i, state, remaining, options=options):
                deadline = time.monotonic() + remaining
                for index, (provider, history) in enumerate(options):
                    if time.monotonic() >= deadline:
                        raise TaskError("timeout")
                    emit(dict(event="step", skill=provider.id, output=i))
                    args = {
                        k: state[k] if k in state else inputs[k] for k in provider.needs
                    }
                    start = time.monotonic()
                    if start >= deadline:
                        raise TaskError("timeout")
                    status = "handler_failed"
                    try:
                        value = provider.run(args, deadline - start)
                        if time.monotonic() > deadline:
                            raise TaskError("timeout")
                        status = "ok"
                        return value
                    except TaskError as exc:
                        status = str(exc) if str(exc) != "ok" else "handler_failed"
                        if (
                            index
                            or len(options) == 1
                            or status
                            not in {
                                "numbers_changed",
                                "target_language",
                                "invalid_output",
                            }
                        ):
                            raise
                    finally:
                        ms = (time.monotonic() - start) * 1000
                        attempts[i].append(
                            dict(skill=provider.id, status=status, ms=ms)
                        )
                        self.costs.observe(history, ms, status == "ok")

            handlers[s.id] = Handler(run, max(v.mib for v, _ in options), s.lane)
        plan = [
            dict(
                output=n.id,
                skill=n.capability,
                after=list(n.after),
                mib=handlers[n.capability].mib,
            )
            for n in nodes
        ]
        emit(dict(event="plan", plan=plan))
        result = execute_graph(
            nodes,
            handlers,
            allow=allow,
            budget=budget,
            workers=workers,
            timeout=timeout,
        )
        result["attempts"] = attempts
        values = {
            k: inputs[k] if k in inputs else result["nodes"][k]["result"] for k in goals
        }
        return dict(
            ok=all(x["status"] == "ok" for x in result["nodes"].values()),
            values=values,
            plan=plan,
            decisions=decisions,
            **result,
        )
