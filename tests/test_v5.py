import unittest
from pathlib import Path
from unittest.mock import patch
from mai import TaskError
from mai.sdk import Runtime, profit_report
from mai.planner import Costs, Planner, Skill

DATA = (
    Path(__file__)
    .resolve()
    .parents[1]
    .joinpath("examples/products.csv")
    .read_text(encoding="utf8")
)
HEADER = "period,sku,revenue,cost,fees\n"
PAIR = '2025-12,"A,1",0.01,1,0\n2026-01,"A,1",0,1,0.02'


class Reports(unittest.TestCase):
    def test_totals(self):
        r = profit_report(DATA)
        self.assertTrue(r["ok"])
        c = r["values"]["comparison"]
        self.assertEqual(c["totals"], dict(before=725000, after=632000, delta=-93000))
        self.assertEqual(c["products"][0]["effects"], [-50000, -50000, -5000])
        self.assertEqual(len(r["plan"]), 3)
        self.assertNotIn("背包", r["values"]["report"])

    def test_bom_quotes_losses(self):
        c = profit_report("\ufeff" + HEADER + PAIR)["values"]["comparison"]
        self.assertEqual(c["totals"]["delta"], -3)
        self.assertEqual(c["products"][0]["sku"], "A,1")

    def test_invalid(self):
        for data, reason in [
            ("bad", "header"),
            (HEADER + PAIR + "\n" + PAIR, "duplicate"),
            (HEADER + PAIR.replace("2026-01", "2026-13"), "period"),
            (HEADER + PAIR.splitlines()[0], "period"),
            (HEADER + PAIR.replace("A,1", "B", 1), "unpaired"),
            (HEADER + PAIR.replace("A,1", "=formula"), "sku"),
            (HEADER + PAIR.replace("0.01", "-1"), "amount"),
            (HEADER + PAIR.replace("0.01", "NaN"), "amount"),
            (HEADER + PAIR.replace("0.01", "1.234"), "amount"),
            ("x" * 50001, "size"),
        ]:
            with self.subTest(reason=reason):
                r = profit_report(data)
                self.assertFalse(r["ok"])
                self.assertIsNone(r["values"]["report"])
                self.assertIn(
                    "report_" + reason, [v["status"] for v in r["nodes"].values()]
                )

    def test_no_declines(self):
        r = profit_report(HEADER + PAIR.replace("2025-12", "2026-02"))
        self.assertIn("没有利润下降", r["values"]["report"])

    def test_runtime(self):
        with Runtime() as app, patch.object(app._app, "connect") as spy:
            r = app.run(
                "读取这份商品报表，找出利润下降的商品，分析原因，生成中文报告", DATA
            )
            self.assertEqual(
                r["values"]["report"], profit_report(DATA)["values"]["report"]
            )
            with self.assertRaisesRegex(TaskError, "models_disabled"):
                app.run("翻译成英文", "hello")
            with self.assertRaisesRegex(TaskError, "report_input"):
                app.run("profit report", DATA, expected="123456")
            with self.assertRaisesRegex(TaskError, "unsupported_instruction"):
                app.run("上传利润报表", DATA)
            spy.assert_not_called()


class Recovery(unittest.TestCase):
    def setUp(self):
        c = Costs()
        self.addCleanup(c.close)
        self.p = Planner(c)
        self.calls = []
        self.error = "numbers_changed"

        def fail(d, t):
            self.calls.append("bad")
            raise TaskError(self.error)

        def good(d, t):
            self.calls.append("good")
            return "ok"

        self.p.register(Skill("bad", "out", (), fail, 1, 1, retry_group="read"))
        self.p.register(Skill("good", "out", (), good, 9, 2, retry_group="read"))

    def test_learn_from_both(self):
        r = self.p.run(["out"], {}, allow=self.p.skills)
        self.assertTrue(r["ok"])
        self.assertEqual(self.calls, ["bad", "good"])
        self.assertEqual(r["peak_reserved_mib"], 9)
        self.assertEqual(
            [a["status"] for a in r["attempts"]["out"]], ["numbers_changed", "ok"]
        )
        self.assertEqual(
            self.p.plan(["out"], {}, allow=self.p.skills)[0]["out"][0].id, "good"
        )

    def test_permission(self):
        self.assertFalse(self.p.run(["out"], {}, allow=["bad"])["ok"])
        self.assertEqual(self.calls, ["bad"])

    def test_memory(self):
        self.assertFalse(self.p.run(["out"], {}, allow=self.p.skills, budget=8)["ok"])
        self.assertEqual(self.calls, ["bad"])

    def test_no_retry_on_policy_failure(self):
        self.error = "denied"
        self.assertFalse(self.p.run(["out"], {}, allow=self.p.skills)["ok"])
        self.assertEqual(self.calls, ["bad"])

    def test_no_implicit_retry(self):
        self.p.skills.pop("good")
        self.p.register(Skill("other", "out", (), lambda d, t: "unsafe", prior=3))
        self.assertFalse(self.p.run(["out"], {}, allow=self.p.skills)["ok"])

    def test_two_attempt_limit(self):
        def fail(d, t):
            raise TaskError("invalid_output")

        self.p.register(Skill("second", "out", (), fail, prior=1.5, retry_group="read"))
        r = self.p.run(["out"], {}, allow=self.p.skills)
        self.assertFalse(r["ok"])
        self.assertEqual(len(r["attempts"]["out"]), 2)


class ClockChecks(unittest.TestCase):
    def test_preserves_format(self):
        with (
            Runtime() as app,
            patch.object(app._app, "generate", return_value="在 06 点 05 分"),
        ):
            with self.assertRaisesRegex(TaskError, "numbers_changed"):
                app._app.transform(None, "chinese", "At 06:05", 10)

    def test_accepts_exact(self):
        with (
            Runtime() as app,
            patch.object(app._app, "generate", return_value="在 06:05"),
        ):
            self.assertEqual(
                app._app.transform(None, "chinese", "At 06:05", 10), "在 06:05"
            )

    def test_retry_opt_in(self):
        for flag, mode in [(False, "single"), (True, "adaptive")]:
            with (
                Runtime(retry_translation=flag, predictive=False) as app,
                patch.object(app._app, "execute") as execute,
            ):
                app.run("profit", "1 0 0")
                self.assertEqual(execute.call_args.args[0]["translation_policy"], mode)
