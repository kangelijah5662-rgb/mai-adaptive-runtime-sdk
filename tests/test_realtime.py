"""No model downloads or live services. Exercise the released SDK boundary."""

from types import SimpleNamespace
import unittest
from unittest.mock import patch, Mock

from mai import TaskError
from mai.planner import Costs
from mai.realtime import select, evidence
from mai.realtime_priors import PAIRS
from mai.sdk import Runtime
from mai.studio import Q, M, Studio


class Decision(unittest.TestCase):
    def setUp(self):
        self.costs = Costs()
        self.addCleanup(self.costs.close)
        self.s = SimpleNamespace(
            live={Q.name: True}, history={}, slots=1, budget=2048, tool_ms=5
        )
        self.models = {Q.name: Q, M.name: M}
        self.options = [(205, Q.name, []), (1200, M.name, [Q.name])]

    def decide(self, retry=True, remaining=5000, follow=False):
        return select(
            self.costs,
            self.s,
            self.models,
            self.options,
            "english",
            "请在 11:05 到达",
            True,
            follow,
            retry,
            remaining,
        )

    def test_frozen_counts(self):
        self.assertEqual(set(PAIRS), {M.digest, Q.digest})
        for groups in PAIRS.values():
            self.assertEqual(sum(x[0] for x in groups.values()), 76)
            for n, p, f, r in groups.values():
                self.assertLessEqual(p + f, n)
                self.assertLessEqual(r, f)
        self.assertEqual(evidence("new", "english", "clock"), [0] * 4)

    def test_quality_and_time_include_recovery(self):
        _, base = self.decide(False)
        _, retry = self.decide()
        for a, b in zip(base, retry):
            self.assertFalse(a["retry_budgeted"])
            self.assertTrue(b["retry_budgeted"])
            self.assertLessEqual(a["score"], b["score"])
            self.assertLessEqual(b["score"], 1)
            self.assertGreater(b["expected_ms"], a["expected_ms"])

    def test_deadline_no_recovery_credit(self):
        _, rows = self.decide(remaining=1201)
        self.assertTrue(
            all(
                not r["retry_budgeted"] and r["score"] == r["first_score"] for r in rows
            )
        )

    def test_unavailable_is_not_a_backup(self):
        self.options = self.options[:1]
        choice, rows = self.decide()
        self.assertEqual(choice["name"], Q.name)
        self.assertFalse(rows[0]["retry_budgeted"])
        self.options = []
        with self.assertRaisesRegex(TaskError, "no_feasible"):
            self.decide()

    def test_dual_resident_reduces_backup_cost(self):
        _, one = self.decide()
        self.s.slots = 2
        self.s.budget = 3584
        self.s.live[M.name] = True
        self.options = [(205, Q.name, []), (205, M.name, [])]
        _, two = self.decide(follow=True)
        self.assertLess(two[0]["retry_ms"], one[0]["retry_ms"])
        self.assertEqual(two[1]["next_load_ms"], 0)

    def test_local_failure_scoped(self):
        _, rows = self.decide()
        self.costs.observe(rows[0]["key"], 300, False)
        _, after = self.decide()
        self.assertGreater(after[0]["validation_risk"], rows[0]["validation_risk"])
        self.assertEqual(after[1]["validation_risk"], rows[1]["validation_risk"])
        self.assertNotIn("11:05", str(after))


class Boundaries(unittest.TestCase):
    def test_sdk_requires_explicit_dual(self):
        with self.assertRaises(ValueError):
            Runtime(dual_residency=True)
        for dual, policy in [(False, "realtime_retry"), (True, "realtime_dual_retry")]:
            with (
                Runtime(
                    realtime=True, dual_residency=dual, retry_translation=True
                ) as app,
                patch.object(app._app, "execute") as call,
            ):
                app.run("翻译成英文", "你好")
                req = call.call_args.args[0]
                self.assertEqual(req["translation_policy"], policy)
                self.assertFalse(req["models"])

    def test_high_pressure_downgrades(self):
        s = Studio()
        self.addCleanup(s.close)
        with patch(
            "mai.studio.memory", side_effect=[{"pressure": 0.5}, {"pressure": 0.90}]
        ):
            s.residency(True)
            self.assertTrue(s.dual)
            s.scheduler = Mock(broken=False)
            old = s.scheduler
            s.residency(True)
            old.close.assert_called_once()
            self.assertFalse(s.dual)
            self.assertIsNone(s.scheduler)

    def test_no_permission_no_discovery(self):
        with (
            Runtime(realtime=True, dual_residency=True) as app,
            patch.object(app._app, "connect") as connect,
        ):
            with self.assertRaisesRegex(TaskError, "models_disabled"):
                app.run("翻译成英文", "文本")
            connect.assert_not_called()

    def test_order_failure_blocks_inference(self):
        s = Studio()
        self.addCleanup(s.close)
        s.models = [Q, M]
        s.scheduler = Mock(broken=False)
        s.scheduler.sync.return_value = {}
        with patch.object(s, "connect"), patch.object(s, "generate") as generate:
            r = s.execute(
                dict(
                    goal="翻译成英文",
                    text="Order 123456",
                    expected="222222",
                    models=True,
                    translation_policy="realtime_retry",
                )
            )
            self.assertFalse(r["ok"])
            self.assertEqual(r["routes"], [])
            generate.assert_not_called()
