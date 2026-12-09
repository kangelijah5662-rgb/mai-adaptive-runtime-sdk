"""Estimate the outcome and cost of an entire bounded translation route."""

from .engine import TaskError
from .routing import feature
from .realtime_priors import PAIRS


def evidence(digest, goal, kind):
    groups = PAIRS.get(digest, {})
    other = "english" if goal == "chinese" else "chinese"
    local = groups.get(goal + "." + kind, [0] * 4)
    pooled = groups.get(other + "." + kind, [0] * 4)
    return [a + 0.35 * b for a, b in zip(local, pooled)]


def select(
    costs, scheduler, models, options, goal, text, checked, follow, retry, remaining_ms
):
    """Only consider providers already admitted by the scheduler."""
    rows = []
    kind = feature(text)
    for ms, name, victims in options:
        m = models[name]
        key = "/".join(
            [
                "rt7",
                m.digest,
                goal,
                kind,
                "long" if len(text) > 80 else "short",
                "checked" if checked else "basic",
            ]
        )
        n, passed, failed, rescued = evidence(m.digest, goal, kind)
        obs = costs.score(key, 1)
        weight = min(6, obs["samples"])
        # Runtime can observe validation failures but cannot observe the lexical grade.
        failure = (failed + 0.5 + weight * obs["failure_ewma"]) / (n + 3 + weight)
        conditional_pass = (passed + 2) / (n - failed + 2.5)
        first = (1 - failure) * conditional_pass
        recovery = (rescued + 1) / (failed + 2)
        after = (set(scheduler.live) - set(victims)) | {name}

        def next_cost(other):
            h = scheduler.history.get(other.name, {})
            cost = h.get("infer", other.infer_ms) + scheduler.tool_ms
            if other.name not in after:
                cost += h.get("load", other.load_ms)
                if (
                    len(after) >= scheduler.slots
                    or sum(models[k].mib for k in after if k in models) + other.mib
                    > scheduler.budget
                ):
                    cost += scheduler.history.get(name, {}).get("unload", 100)
            return cost

        backups = [models[k] for _, k, _ in options if k != name]
        fallback = next_cost(backups[0]) if retry and len(backups) == 1 else 0
        possible = bool(fallback and ms + fallback <= remaining_ms)
        score = first + (failure * recovery if possible else 0)
        next_load = sum(
            scheduler.history.get(k, {}).get("load", v.load_ms)
            for k, v in models.items()
            if follow and k == "qwen2.5:1.5b" and k not in after
        )
        expected = ms + next_load + (failure * fallback if possible else 0)
        rows.append(
            dict(
                name=name,
                key=key,
                feature=kind,
                local_samples=obs["samples"],
                weighted_examples=round(n, 2),
                first_score=round(first, 5),
                validation_risk=round(failure, 5),
                conditional_rescue=round(recovery, 5),
                retry_budgeted=possible,
                retry_ms=round(fallback, 2),
                score=round(score, 5),
                ms=round(ms, 2),
                next_load_ms=round(next_load, 2),
                expected_ms=round(expected, 2),
                victims=list(victims),
            )
        )
    if not rows:
        raise TaskError("no_feasible_model")
    best = max(r["score"] for r in rows)
    for r in rows:
        gap = best - r["score"]
        r["eligible"] = gap <= 0.08
        r["objective_ms"] = round(r["expected_ms"] + 3200 * gap, 2)
    choice = min(
        (r for r in rows if r["eligible"]),
        key=lambda r: (
            r["objective_ms"],
            -r["first_score"],
            models[r["name"]].mib,
            r["name"],
        ),
    )
    return choice, rows
