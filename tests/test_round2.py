"""Deterministic service doubles for policy invariants. No benchmark numbers here."""

import io
import json
import unittest
from dataclasses import replace
from unittest.mock import patch
from mai import Intelligence, TaskError
from mai.plugins import Registry
from mai.runtime import Runtime
from mai.scheduling import Scheduler, Model
from examples.gtin import SPEC, normalize, verify

MEM = dict(available=8192, pressure=0.4, rss=0, swap=0)
DATA = dict(price=9, cost=2, fees=1)
MODELS = [Model(n, n, 100, q) for n, q in zip("abc", [0.8, 0.9, 0.95])]


class Fake:
    def __init__(self):
        self.live = {}
        self.calls = []
        self.answer = "profit"
        self.tags = [dict(name=m.name, digest=m.digest) for m in MODELS]

    def call(self, path, body=None):
        if path == "tags":
            return {"models": self.tags}
        if path == "ps":
            return {"models": list(self.live.values())}
        self.calls.append(body)
        n = body["model"]
        if "prompt" in body:
            if isinstance(self.answer, Exception):
                raise self.answer
            return dict(response=self.answer)
        if body["keep_alive"]:
            self.live[n] = dict(name=n, digest=n, size=100)
        else:
            self.live.pop(n)
        return {}


class Policies(unittest.TestCase):
    def setUp(self):
        mock = patch("mai.scheduling.memory", return_value=MEM)
        self.mem = mock.start()
        self.addCleanup(mock.stop)
        self.s = Fake()
        self.app = Intelligence(allow=["profit"])
        self.a = Scheduler(self.s, MODELS, policy="lru", slots=2)

    def ask(self, n="a", **kw):
        return self.a.run(self.app, "margin", DATA, allow_models=n, **kw)

    def test_exact_no_model(self):
        self.assertEqual(self.a.run(self.app, "计算利润", DATA)["result"]["profit"], 6)
        self.assertFalse(self.s.calls)

    def test_lru_recency(self):
        for n in "abac":
            self.ask(n)
        self.assertEqual(set(self.s.live), set("ac"))
        self.a.close()
        self.assertFalse(self.s.live)

    def test_immediate(self):
        self.a.policy = "immediate"
        self.ask()
        self.ask()
        self.assertFalse(self.s.live)
        self.assertEqual(
            [e["reload"] for e in self.a.audit if e["action"] == "load"], [False, True]
        )

    def test_native_expiry(self):
        self.a.policy = "ttl"
        self.ask()
        self.assertEqual(self.s.calls[-1]["keep_alive"], 3)
        self.s.live.clear()
        self.ask()
        self.assertEqual(self.a.history["a"]["loads"], 2)

    def test_adaptive(self):
        self.a.policy = "adaptive"
        m = MODELS[0]
        self.assertGreater(
            self.a.duration(m, MEM), self.a.duration(m, dict(MEM, pressure=0.94))
        )
        self.ask()
        self.mem.return_value = dict(MEM, pressure=0.99)
        with self.assertRaisesRegex(TaskError, "pressure"):
            self.ask()
        self.assertFalse(self.s.live)

    def test_cached_permission(self):
        self.ask()
        with self.assertRaisesRegex(TaskError, "feasible"):
            self.ask("")
        with self.assertRaisesRegex(TaskError, "denied"):
            self.a.run(Intelligence(allow=[]), "margin", DATA, allow_models=["a"])
        self.assertEqual(len(self.s.calls), 2)

    def test_quality_and_time(self):
        self.ask("ab", quality=0.85)
        self.assertIn("b", self.s.live)
        with self.assertRaisesRegex(TaskError, "feasible"):
            self.ask("a", timeout=0.05)
        self.a.rule_quality["profit"] = 0.4
        with self.assertRaisesRegex(TaskError, "rule_quality"):
            self.a.run(self.app, "profit", DATA, quality=0.8)

    def test_history(self):
        self.a.history["a"] = {"load": 4000}
        self.ask("ab")
        self.assertIn("b", self.s.live)
        self.ask("ab")
        self.assertEqual(self.a.history["b"]["loads"], 1)

    def test_foreign(self):
        self.s.live["a"] = dict(name="a", digest="a")
        with self.assertRaisesRegex(TaskError, "foreign"):
            self.ask()
        self.assertFalse(self.s.calls)

    def test_changed_digest(self):
        self.ask()
        self.s.tags[0]["digest"] = "changed"
        with self.assertRaisesRegex(TaskError, "digest"):
            self.a.close()
        self.assertIn("a", self.s.live)

    def test_failure_no_retry(self):
        self.s.answer = TimeoutError()
        with self.assertRaisesRegex(TaskError, "timeout"):
            self.ask()
        with self.assertRaisesRegex(TaskError, "discard"):
            self.ask()
        self.assertEqual(len(self.s.calls), 2)

    def test_output_cannot_grant(self):
        self.s.answer = "language"
        with self.assertRaisesRegex(TaskError, "backend"):
            self.ask()

    def test_budget(self):
        self.a.budget = 50
        with self.assertRaisesRegex(TaskError, "feasible"):
            self.ask()
        self.assertFalse(self.s.calls)

    def test_queue(self):
        with self.a.lock:
            with self.assertRaisesRegex(TaskError, "queue_timeout"):
                self.ask(timeout=0.005)
        self.assertGreater(self.a.audit[-1]["queue_ms"], 0)

    def test_invalid_config(self):
        for kw in [dict(slots=0), dict(ttl=-1), dict(pressure=2), dict(policy="typo")]:
            with self.assertRaises(ValueError):
                Scheduler(self.s, MODELS, **kw)

    def test_log(self):
        log = io.StringIO()
        host = Runtime(self.app, self.a, log)
        host.execute("private words", DATA, allow_models=["a"])
        self.assertNotIn("private words", log.getvalue())
        self.assertEqual(json.loads(log.getvalue())["status"], "ok")


class Plugins(unittest.TestCase):
    def registry(self, **kw):
        return Registry(**dict(dict(allow=[SPEC.id], grants=SPEC.permissions), **kw))

    def test_real(self):
        r = self.registry()
        r.register(SPEC, normalize, verify, trusted=True)
        for code in ("4006381333931", "036000291452", "96385074", "04006381333931"):
            self.assertEqual(
                r.execute(SPEC.id, code=code)["result"]["gtin14"], code.zfill(14)
            )
        with self.assertRaisesRegex(TaskError, "invalid_gtin"):
            r.execute(SPEC.id, code="4006381333932")
        with self.assertRaisesRegex(TaskError, "invalid_input"):
            r.execute(SPEC.id, code=123)
        out = Runtime(Intelligence(), Scheduler(Fake(), []), io.StringIO(), r).execute(
            SPEC.id, dict(code="96385074")
        )
        self.assertEqual(out["result"]["gtin14"], "00000096385074")

    def test_default_deny(self):
        with self.assertRaisesRegex(TaskError, "untrusted"):
            Registry().register(SPEC, normalize, verify)
        for r in [Registry(), self.registry(grants=[])]:
            r.register(SPEC, normalize, verify, trusted=True)
            with self.assertRaisesRegex(TaskError, "denied"):
                r.execute(SPEC.id, code="96385074")

    def test_bad_outputs(self):
        for value, reason in [
            ({}, "invalid_output"),
            ({"gtin14": "0" * 14}, "verification_failed"),
        ]:
            r = self.registry()
            r.register(SPEC, lambda x: value, verify, trusted=True)
            with self.assertRaisesRegex(TaskError, reason):
                r.execute(SPEC.id, code="96385074")

    def test_metadata(self):
        r = self.registry()
        for m in [
            replace(SPEC, id="profit"),
            replace(SPEC, license=""),
            replace(SPEC, inputs={"$ref": "https://invalid.example"}),
        ]:
            with self.assertRaises(ValueError):
                r.register(m, normalize, verify, trusted=True)
        r.register(SPEC, normalize, verify, trusted=True)
        with self.assertRaises(ValueError):
            r.register(SPEC, normalize, verify, trusted=True)
        r.catalog()[0]["inputs"].clear()
        with self.assertRaisesRegex(TaskError, "invalid_input"):
            r.execute(SPEC.id, code="bad")

    def test_dependency(self):
        r = self.registry()
        r.register(
            replace(SPEC, dependencies=("mai-nonexistent-test-dep",)),
            normalize,
            verify,
            trusted=True,
        )
        with self.assertRaisesRegex(TaskError, "dependency"):
            r.execute(SPEC.id, code="96385074")
