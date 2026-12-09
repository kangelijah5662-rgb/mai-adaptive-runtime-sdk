import unittest
from unittest.mock import Mock, patch
from mai.batch import translate_batch
from mai.engine import TaskError
from mai.routing import choose
from mai.sdk import Runtime
from mai.studio import Studio, Q, M


class Bulk(unittest.TestCase):
    def setUp(self):
        self.app = Studio()
        self.addCleanup(self.app.close)
        self.app.models = [Q, M]
        self.app.connect = Mock()
        s = Mock(broken=False, live={})
        s.sync.return_value = {}
        s.feasible.return_value = [(900, Q.name, []), (900, M.name, [])]
        self.app.scheduler = s
        self.app.transform = Mock(side_effect=lambda m, g, t, d: t)
        self.items = [
            dict(goal="english", text=t) for t in ["12:05", "零下 8", "14:30"]
        ]

    def test_groups_and_restores_order(self):
        r = translate_batch(self.app, self.items, models=True)
        self.assertEqual(r["order"], [1, 0, 2])
        self.assertEqual(
            [x["value"] for x in r["items"]], [x["text"] for x in self.items]
        )

    def test_serial_control(self):
        r = translate_batch(self.app, self.items, models=True, grouped=False)
        self.assertEqual(r["order"], [0, 1, 2])

    def test_partial_failure(self):
        self.app.transform.side_effect = [TaskError("pressure"), "a", "b"]
        r = translate_batch(self.app, self.items, models=True, retry=True)
        self.assertFalse(r["ok"])
        self.assertEqual(r["completed"], 2)
        self.assertEqual(r["items"][1]["status"], "pressure")
        self.assertEqual(len(r["order"]), 3)

    def test_one_alternate(self):
        self.app.transform.side_effect = [TaskError("numbers_changed"), "a", "b", "c"]
        r = translate_batch(self.app, self.items, models=True, retry=True)
        self.assertTrue(r["ok"])
        self.assertEqual(r["order"], [1, 0, 2, 1])
        self.assertEqual(
            [a["name"] for a in r["items"][1]["attempts"]], [M.name, Q.name]
        )

    def test_reject_before_connect(self):
        for items in [
            [],
            self.items * 11,
            [{"goal": "upload", "text": "hi"}],
            [dict(self.items[0], expected="123456")],
            [dict(goal="english", text="字" * 401)],
        ]:
            with self.assertRaises(TaskError):
                translate_batch(self.app, items, models=True)
        with self.assertRaises(TaskError):
            self.app.execute(
                dict(goal="逐行翻译成英文", text="xyz", expected="123456", models=True)
            )
        self.app.connect.assert_not_called()

    def test_sdk_default_denies(self):
        with Runtime() as app, self.assertRaisesRegex(TaskError, "models_disabled"):
            app.translate_many(self.items)

    def test_sdk_balanced(self):
        with (
            Runtime(models=True, balanced=True, retry_translation=True) as app,
            patch.object(app._app, "execute") as call,
        ):
            app.run("翻译成英文", "你好")
            self.assertEqual(
                call.call_args.args[0]["translation_policy"], "balanced_retry"
            )

    def test_switch_tradeoff(self):
        pool = {m.name: m for m in (Q, M)}
        opts = [(1300, Q.name, [M.name]), (210, M.name, [])]
        args = (self.app.costs, pool, opts, "chinese", "At 17:20", True)
        self.assertEqual(choose(*args)[0]["name"], Q.name)
        self.assertEqual(choose(*args, balanced=True)[0]["name"], M.name)
        # A large quality gap remains binding even in the lower-switch mode.
        self.assertEqual(
            choose(*args[:3], "english", "在 17:20", True, balanced=True)[0]["name"],
            Q.name,
        )

    def test_explicit_line_goal(self):
        r = self.app.execute(
            dict(goal="逐行翻译成英文", text="你好\n再见", models=True)
        )
        self.assertEqual(r["completed"], 2)
