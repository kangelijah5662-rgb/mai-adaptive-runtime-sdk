import os
import sys
import time
import unittest
from pathlib import Path

from mai import Intelligence, TaskError
from mai.engine import infer


class Tests(unittest.TestCase):
    def test_profit(self):
        out = Intelligence().execute("计算利润", price=20, cost=30, fees=1)
        self.assertEqual(out["result"], {"profit": -11})
        self.assertGreater(out["events"][0]["host_rss"], 0)

    def test_invalid(self):
        for x in (-1, True, 0.1, "100"):
            with self.assertRaisesRegex(TaskError, "invalid_cents"):
                Intelligence().execute("profit", price=x, cost=0, fees=0)

    def test_policy(self):
        for ai, reason in [
            (Intelligence(allow=["ocr"]), "denied"),
            (Intelligence(memory_mib=10), "budget"),
            (Intelligence(), "missing_helper"),
        ]:
            with self.assertRaisesRegex(TaskError, reason) as caught:
                ai.execute("document")
            self.assertFalse(caught.exception.events)

    def test_unknown(self):
        with self.assertRaisesRegex(TaskError, "unsupported"):
            Intelligence().execute("run shell")

    def test_timeout(self):
        with self.assertRaises(TimeoutError):
            infer([], b"", time.monotonic() - 1)
        import subprocess

        with self.assertRaises(subprocess.TimeoutExpired):
            infer(
                [sys.executable, "-c", "import time; time.sleep(2)"],
                b"",
                time.monotonic() + 0.05,
            )

    def test_duplicate_reference(self):
        with self.assertRaisesRegex(TaskError, "mismatch"):
            Intelligence()._step(
                "match",
                {"expected": "742851"},
                {"text": "Order 742851\nOrder 742851"},
                time.monotonic() + 1,
            )

    def test_bad_file(self):
        with self.assertRaisesRegex(TaskError, "invalid_input"):
            Intelligence().execute("ocr", image=b"bad png")

    @unittest.skipUnless(
        os.environ.get("MAI_REAL") == "1", "requires macOS helper and Tesseract"
    )
    def test_real(self):
        from examples.document import fixture, reconcile

        result = reconcile(fixture(), "742851")
        self.assertEqual(result["result"]["language"], "en")
        self.assertEqual(
            [x["id"] for x in result["events"]], ["ocr", "match", "language"]
        )
        with self.assertRaisesRegex(TaskError, "mismatch") as failed:
            reconcile(fixture(), "000000")
        self.assertEqual([e["id"] for e in failed.exception.events], ["ocr", "match"])
        ai = Intelligence(language_helper=Path("build/language"))
        self.assertEqual(
            ai.execute("language", text="这是一个用于测试语言识别的中文句子。")[
                "result"
            ]["language"].split("-")[0],
            "zh",
        )
