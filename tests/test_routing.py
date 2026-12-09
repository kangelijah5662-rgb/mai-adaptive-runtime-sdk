import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from mai import TaskError
from mai.planner import Costs
from mai.routing import Memo, choose, feature, profile
from mai.studio import Studio, Q, M
from mai.sdk import Runtime


class Ranking(unittest.TestCase):
    def setUp(self):
        self.c = Costs()
        self.addCleanup(self.c.close)
        self.models = {m.name: m for m in [Q, M]}

    def pick(self, text, q=1400, m=250, follow=False):
        return choose(
            self.c,
            self.models,
            [(q, Q.name, []), (m, M.name, [])],
            "english",
            text,
            True,
            follow,
        )[0]["name"]

    def test_shape(self):
        self.assertEqual(
            [feature(t) for t in ["12:41", "零下 4", "123", "abc"]],
            ["clock", "signed", "numeric", "plain"],
        )

    def test_quality_over_cost(self):
        self.assertEqual(self.pick("请在 14:25 到达"), Q.name)
        self.assertEqual(self.pick("今天零下 17 度", 100, 1000), M.name)

    def test_close_scores_use_cost(self):
        self.assertEqual(self.pick("普通内容"), M.name)
        self.assertEqual(self.pick("普通内容", 200, 950), Q.name)

    def test_chain_cost(self):
        self.assertEqual(self.pick("普通内容", 500, 300, True), Q.name)

    def test_no_eligible_provider(self):
        with self.assertRaisesRegex(TaskError, "no_feasible"):
            choose(self.c, self.models, [], "english", "hi", True)

    def test_only_admitted(self):
        chosen, rows = choose(
            self.c, self.models, [(800, M.name, [])], "english", "12:40", True
        )
        self.assertEqual(chosen["name"], M.name)
        self.assertEqual(len(rows), 1)

    def test_feedback_scope_and_reset(self):
        key, _ = profile(self.c, M, "english", "普通内容", True)
        for _ in range(5):
            self.c.observe(key, 200, False)
        self.assertEqual(self.pick("新文本"), Q.name)
        self.assertEqual(self.pick("订单 23"), M.name)
        self.assertEqual(
            profile(self.c, M, "chinese", "hello", True)[1]["local_samples"], 0
        )
        self.assertEqual(
            profile(self.c, M, "english", "hello", False)[1]["local_samples"], 0
        )
        self.c.clear()
        self.assertEqual(self.pick("新文本"), M.name)

    def test_persistent_aggregates_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "db"
            c = Costs(path)
            key, _ = profile(c, Q, "english", "secret-phrase", True)
            c.observe(key, 12, True)
            c.close()
            c = Costs(path)
            self.assertEqual(
                profile(c, Q, "english", "other", True)[1]["local_samples"], 1
            )
            c.close()
            self.assertNotIn(b"secret-phrase", path.read_bytes())


class SessionReuse(unittest.TestCase):
    def test_expiry_and_capacity(self):
        memo = Memo()
        with patch("mai.routing.time.monotonic", return_value=1):
            for i in range(17):
                memo.put(i, str(i))
            self.assertIsNone(memo.get(0))
            self.assertEqual(memo.get(1), "1")
        with patch("mai.routing.time.monotonic", return_value=121):
            self.assertIsNone(memo.get(1))

    def test_scope(self):
        keys = {
            Memo.key(m, g, t, v)
            for m in (Q, M)
            for g in ("english", "chinese")
            for t in ("abc", "ABC")
            for v in (True, False)
        }
        self.assertEqual(len(keys), 16)
        self.assertNotIn("abc", str([k[:3] for k in keys]))

    def test_sdk_defaults(self):
        with Runtime() as app, patch.object(app._app, "execute") as call:
            app.run("translate", "data")
            req = call.call_args.args[0]
            self.assertEqual(req["translation_policy"], "predict")
            self.assertFalse(req["models"] or req["reuse_translation"])


class Execution(unittest.TestCase):
    def setUp(self):
        self.s = Studio(helper=__file__)
        self.addCleanup(self.s.close)
        self.s.models = [Q, M]
        clock = Mock()
        clock.broken = False
        clock.sync.return_value = {}
        clock.feasible.side_effect = lambda allowed, *args: [
            (500, n, []) for n in sorted(allowed)
        ]
        self.s.scheduler = clock
        self.s.connect = Mock()
        self.s.transform = Mock(return_value="hello")
        self.req = dict(
            goal="翻译成英文", text="你好", models=True, reuse_translation=True
        )

    def test_repeat_rechecks_admission(self):
        self.s.execute(self.req)
        r = self.s.execute(self.req)
        self.assertTrue(r["routes"][0]["cache_hit"])
        self.assertEqual(self.s.transform.call_count, 1)
        self.s.scheduler.feasible.side_effect = TaskError("no_feasible_model")
        self.assertFalse(self.s.execute(self.req)["ok"])

    def test_order_gate_even_with_hit(self):
        self.req["text"] = "Order 111111"
        self.s.execute(self.req)
        r = self.s.execute(dict(self.req, expected="222222"))
        self.assertFalse(r["ok"])
        self.assertEqual(r["routes"], [])
        self.assertEqual(r["nodes"]["english"]["status"], "blocked")

    def test_no_model_permission(self):
        self.s.execute(self.req)
        with self.assertRaisesRegex(TaskError, "models_disabled"):
            self.s.execute(dict(self.req, models=False))
        self.assertFalse(self.s.memo.entries)

    def test_no_helper_no_reuse(self):
        self.s.helper = None
        for _ in range(2):
            self.s.execute(self.req)
        self.assertEqual(self.s.transform.call_count, 2)

    def test_release_clears(self):
        self.s.execute(self.req)
        self.s.close_models()
        self.assertFalse(self.s.memo.entries)

    def test_retry_distinct_and_bounded(self):
        self.s.transform.side_effect = [
            TaskError("target_language"),
            TaskError("numbers_changed"),
        ]
        r = self.s.execute(dict(self.req, translation_policy="predict_retry"))
        self.assertFalse(r["ok"])
        self.assertEqual(len({t["selected"] for t in r["routes"]}), 2)
        self.assertFalse(self.s.memo.entries)

    def test_failure_then_recover(self):
        self.s.transform.side_effect = [TaskError("invalid_output"), "valid"]
        r = self.s.execute(dict(self.req, translation_policy="predict_retry"))
        self.assertTrue(r["ok"])
        self.assertEqual([t["status"] for t in r["routes"]], ["invalid_output", "ok"])

    def test_pressure_never_retried_or_learned_as_quality(self):
        self.s.transform.side_effect = TaskError("pressure")
        r = self.s.execute(dict(self.req, translation_policy="predict_retry"))
        self.assertFalse(r["ok"])
        self.assertEqual(self.s.transform.call_count, 1)
        self.assertEqual(
            profile(self.s.costs, Q, "english", "你好", True)[1]["local_samples"], 0
        )
