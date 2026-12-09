"""Predict validation risk before translation. No prompt or response is persisted."""

from collections import OrderedDict
import hashlib
import re
import time

from .route_priors import PRIORS
from .engine import TaskError

RETRYABLE = {"numbers_changed", "target_language", "invalid_output"}
BAND = 0.055


def feature(text):
    if re.search(r"[0-9]{1,2}:[0-9]{2}", text):
        return "clock"
    if re.search(r"零下|负数|below zero|minus|[-−][0-9]", text, re.I):
        return "signed"
    if re.search(r"[0-9]", text):
        return "numeric"
    return "plain"


def profile(costs, model, goal, text, checked):
    kind = feature(text)
    key = "/".join(
        [
            "route6",
            model.digest,
            goal,
            kind,
            "long" if len(text) > 80 else "short",
            "checked" if checked else "basic",
        ]
    )
    # Deduplicated fixed-provider observations, pooled across directions for rare features.
    data = PRIORS.get(model.digest, {})
    wins, n = data.get(kind, (0, 0))
    dw, dn = data.get(goal + "." + kind, (0, 0))
    # Direction-specific examples are included once at full weight.
    wins = dw + 0.5 * (wins - dw)
    n = dn + 0.5 * (n - dn)
    prior = (wins + 2) / (n + 3)
    obs = costs.score(key, 1)
    weight = min(5, obs["samples"])
    strength = min(10, n + 3)
    score = (prior * strength + (1 - obs["failure_ewma"]) * weight) / (
        strength + weight
    )
    return key, dict(
        feature=kind,
        prior=round(prior, 5),
        local_samples=obs["samples"],
        score=round(score, 5),
    )


def choose(
    costs, models, options, goal, text, checked, follow_qwen=False, balanced=False
):
    rows = []
    for ms, name, victims in options:
        model = models[name]
        key, info = profile(costs, model, goal, text, checked)
        # A chained summary requires Qwen, so account for the next cold load.
        next_load = (
            next((m.load_ms for m in models.values() if m.name == "qwen2.5:1.5b"), 0)
            if follow_qwen and name != "qwen2.5:1.5b"
            else 0
        )
        rows.append(
            dict(
                name=name,
                key=key,
                ms=round(ms, 2),
                next_load_ms=next_load,
                victims=list(victims),
                **info,
            )
        )
    if not rows:
        raise TaskError("no_feasible_model")
    best = max(r["score"] for r in rows)
    for r in rows:
        gap = best - r["score"]
        r["eligible"] = gap <= (0.30 if balanced else BAND)
        r["risk_ms"] = round(2400 * gap, 2) if balanced else 0
        r["objective_ms"] = round(r["ms"] + r["next_load_ms"] + r["risk_ms"], 2)
    pick = min(
        (r for r in rows if r["eligible"]),
        key=lambda r: (
            r["objective_ms"],
            -r["score"],
            models[r["name"]].mib,
            r["name"],
        ),
    )
    return pick, rows


class Memo:
    """One trusted serial session. Keys contain a one-way input fingerprint."""

    def __init__(self):
        self.entries = OrderedDict()

    def clear(self):
        self.entries.clear()

    @staticmethod
    def key(model, goal, text, checked):
        return (model.digest, goal, checked, hashlib.sha256(text.encode()).digest())

    def get(self, key):
        now = time.monotonic()
        for k, (until, _) in list(self.entries.items()):
            if until <= now:
                del self.entries[k]
        if key in self.entries:
            self.entries.move_to_end(key)
            return self.entries[key][1]
        return None

    def put(self, key, value):
        self.entries[key] = (time.monotonic() + 120, value)
        self.entries.move_to_end(key)
        while len(self.entries) > 16:
            self.entries.popitem(last=False)
