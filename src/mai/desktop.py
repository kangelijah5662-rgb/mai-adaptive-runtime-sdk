"""Line-oriented local bridge. No network listener. One request at a time."""

import argparse
import json
import os
import signal
import sys
import threading
import time
from pathlib import Path
import psutil
from .engine import TaskError
from .batch import translate_batch
from .studio import Studio


def send(row):
    print(json.dumps(row, ensure_ascii=False, separators=(",", ":")), flush=True)


class Guard:
    def __init__(self, limit):
        self.limit = limit * 2**20
        self.host = psutil.Process()
        self.stop = threading.Event()
        self.cancel = threading.Event()
        self.deadline = float("inf")
        self.peak = 0
        self.swap = 0
        self.pressure = 0
        self.samples = 0
        self.thread = threading.Thread(target=self.watch, daemon=True)

    def abort(self, reason):
        # This bridge owns all descendants. Never enumerate or stop unrelated servers.
        for p in reversed(self.host.children(recursive=True)):
            try:
                p.kill()
            except psutil.Error:
                pass
        try:
            send(dict(event="fatal", error=reason))
        finally:
            os._exit(2)

    def watch(self):
        while not self.stop.wait(0.04):
            if self.cancel.is_set():
                self.abort("cancelled")
            if time.monotonic() > self.deadline:
                self.abort("timeout")
            rss = 0
            try:
                for p in [self.host, *self.host.children(recursive=True)]:
                    try:
                        rss += p.memory_info().rss
                    except psutil.NoSuchProcess:
                        pass
            except psutil.Error:
                self.abort("monitor_failed")
            self.swap = max(self.swap, psutil.swap_memory().used)
            vm = psutil.virtual_memory()
            self.pressure = max(self.pressure, 1 - vm.available / vm.total)
            self.peak = max(self.peak, rss)
            self.samples += 1
            if rss > self.limit:
                self.abort("rss_limit")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--helper", type=Path, default=Path("build/language"))
    parser.add_argument("--db", type=Path)
    parser.add_argument("--rss-mib", type=int, default=3072)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args()
    if not 1 <= args.rss_mib <= 65536:
        parser.error("invalid RSS threshold")
    os.umask(0o077)
    app = Studio(args.helper, args.db)
    guard = Guard(args.rss_mib)
    signal.signal(signal.SIGTERM, lambda *_: guard.cancel.set())
    guard.thread.start()
    try:
        while True:
            line = sys.stdin.buffer.readline(12000001)
            if not line:
                break
            if len(line) > 12000000:
                raise SystemExit("oversize request")
            guard.peak = guard.host.memory_info().rss
            guard.samples = 0
            guard.swap = psutil.swap_memory().used
            vm = psutil.virtual_memory()
            guard.pressure = 1 - vm.available / vm.total
            guard.deadline = time.monotonic() + 100
            try:
                req = json.loads(line)
                if not isinstance(req, dict):
                    raise ValueError("request")
                action = req.get("action", "run")
                if action == "reset":
                    app.costs.clear()
                    app.close_models()
                    result = dict(ok=True, values={"reset": "ok"})
                elif action == "release":
                    app.close_models()
                    result = dict(ok=True, values={"release": "ok"})
                elif action == "batch":
                    if set(req) - {
                        "action",
                        "items",
                        "models",
                        "retry",
                        "grouped",
                        "timeout",
                    }:
                        raise TaskError("batch_input")
                    result = translate_batch(
                        app,
                        req.get("items"),
                        models=req.get("models"),
                        retry=req.get("retry"),
                        grouped=req.get("grouped", True) is True,
                        timeout=req.get("timeout", 90),
                        emit=send,
                    )
                elif action == "run":
                    result = app.execute(req, send)
                else:
                    raise ValueError("action")
            except TaskError as exc:
                result = dict(ok=False, error=str(exc), decisions=exc.events)
            except (ValueError, TypeError, AttributeError):
                result = dict(ok=False, error="input")
            except Exception:
                result = dict(ok=False, error="backend")
            audit = []
            if app.scheduler:
                audit = app.scheduler.audit[:]
                app.scheduler.audit.clear()
            guard.deadline = float("inf")
            send(
                dict(
                    event="result",
                    audit=audit,
                    peak_rss=guard.peak,
                    samples=guard.samples,
                    peak_system_swap=guard.swap,
                    pressure_proxy=guard.pressure,
                    energy_j=None,
                    **result,
                )
            )
            if args.once:
                return 0 if result["ok"] else 1
    finally:
        try:
            app.close()
        finally:
            guard.stop.set()
            guard.thread.join()


if __name__ == "__main__":
    sys.exit(main())
