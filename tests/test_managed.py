import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from mai import Intelligence, TaskError
from mai.daemon import Server, dedicated
from mai.runtime import runtime
from mai.scheduling import Model


class Isolation(unittest.TestCase):
    def test_dead_child_cannot_send(self):
        p = Mock()
        p.poll.return_value = 1
        s = Server(p, 11434)
        s.http = Mock()
        with self.assertRaisesRegex(RuntimeError, "ownership_lost"):
            s.call("generate", {"keep_alive": 0})
        s.http.open.assert_not_called()

    def test_wrong_listener_cannot_send(self):
        p = Mock()
        p.poll.return_value = None
        s = Server(p, 12345)
        s.http = Mock()
        with patch("mai.daemon.psutil.Process") as proc:
            proc.return_value.net_connections.return_value = []
            with self.assertRaisesRegex(RuntimeError, "ownership_lost"):
                s.call("ps")
        s.http.open.assert_not_called()

    @unittest.skipUnless(
        os.environ.get("MAI_MANAGED") == "1",
        "requires installed Qwen and a private Ollama child",
    )
    def test_two_services_and_log(self):
        m = Model(
            "qwen2.5:1.5b",
            "65ec06548149b04c096a120e4a6da9d4017ea809c91734ea5631e89f96ddc57b",
            1536,
            0.8,
        )
        with tempfile.TemporaryDirectory() as folder, dedicated() as other:
            path = Path(folder) / "log"
            with runtime(
                Intelligence(allow=["profit"], timeout_s=45),
                [m],
                audit_path=path,
                policy="lru",
            ) as host:
                self.assertNotEqual(host.scheduler.server.port, other.port)
                for _ in range(2):
                    out = host.execute(
                        "What remains after expenses?",
                        dict(price=9, cost=2, fees=1),
                        allow_models=[m.name],
                        timeout=45,
                    )
                    self.assertEqual(out["result"]["profit"], 6)
                with self.assertRaisesRegex(TaskError, "feasible"):
                    host.execute("margin", dict(price=1, cost=0, fees=0))
            self.assertEqual(other.call("ps")["models"], [])
            rows = [json.loads(x) for x in path.read_text().splitlines()]
            self.assertEqual(
                [
                    e["hit"]
                    for r in rows
                    for e in r.get("events", [])
                    if e["action"] == "select"
                ],
                [False, True],
            )
            self.assertFalse(path.stat().st_mode & 0o077)
            with self.assertRaises(FileExistsError):
                with runtime(Intelligence(), [], audit_path=path):
                    self.fail()
