import os
import unittest
from unittest.mock import patch
from mai import Intelligence, LocalModel, TaskError


class ReleaseTests(unittest.TestCase):
    def test_cli(self):
        import io
        import json
        from contextlib import redirect_stdout, redirect_stderr
        from mai.__main__ import main

        output = io.StringIO()
        with (
            patch(
                "sys.argv",
                ["mai", "reference", "--text", "Order 742851", "--expected", "742851"],
            ),
            redirect_stdout(output),
        ):
            main()
        self.assertEqual(json.loads(output.getvalue())["result"]["reference"], "742851")
        with (
            patch("sys.argv", ["mai", "unknown"]),
            redirect_stderr(io.StringIO()),
            self.assertRaises(SystemExit),
        ):
            main()

    def test_reference(self):
        app = Intelligence(allow=["match"])
        result = app.execute("reference", text="Order 742851\r\n", expected="742851")
        self.assertEqual(result["result"], {"reference": "742851"})
        for extra in ("Order 111111", " Order 11X111", "ORDER: 742851"):
            with self.assertRaisesRegex(TaskError, "mismatch"):
                app.execute(
                    "reference", text="Order 742851\n" + extra, expected="742851"
                )

    def test_no_model_for_known(self):
        app = Intelligence(allow=["profit"])
        out = app.adaptive(
            "profit", model=LocalModel("absent", "absent"), price=8, cost=2, fees=1
        )
        self.assertEqual(out["result"]["profit"], 5)
        with self.assertRaisesRegex(TaskError, "denied"):
            Intelligence(allow=[]).adaptive(
                "anything", model=LocalModel("absent", "absent")
            )

    def test_lease_cleanup_and_allowlist(self):
        model = LocalModel("fixture", "digest")
        item = {"name": "fixture", "digest": "digest"}
        resident = []

        def api(endpoint, body=None):
            if endpoint == "tags":
                return {"models": [item]}
            if endpoint == "ps":
                return {"models": resident.copy()}
            if "prompt" in body:
                return {"response": "language"}
            resident[:] = [item] if body["keep_alive"] else []
            return {}

        with patch.object(model, "api", api):
            with self.assertRaisesRegex(ValueError, "route rejected"):
                with model.loaded():
                    model.choose("unknown", {}, {"profit"})
            self.assertEqual(resident, [])
            self.assertFalse(model.active)
            resident.append(item)
            with self.assertRaisesRegex(RuntimeError, "idle"):
                with model.loaded():
                    self.fail()
            self.assertEqual(resident, [item])

    def test_digest_refusal(self):
        model = LocalModel("fixture", "wrong")
        with patch.object(model, "api", return_value={"models": []}) as api:
            with self.assertRaisesRegex(ValueError, "digest"):
                with model.loaded():
                    self.fail()
            self.assertEqual(api.call_count, 2)

    def test_bad_config(self):
        for kwargs in (
            dict(allow=["shell"]),
            dict(memory_mib=True),
            dict(timeout_s=float("nan")),
        ):
            with self.assertRaises(ValueError):
                Intelligence(**kwargs)

    @unittest.skipUnless(
        os.environ.get("MAI_OLLAMA") == "1", "requires idle local Ollama"
    )
    def test_real_lease(self):
        model = LocalModel(
            "qwen2.5:1.5b",
            "65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b",
        )
        out = Intelligence(allow=["profit", "language"]).adaptive(
            "What remains after expenses?", model=model, price=8, cost=2, fees=1
        )
        self.assertEqual(out["result"]["profit"], 5)
        self.assertEqual([e["action"] for e in model.events], ["load", "unload"])
        self.assertEqual(model.resident(), [])
