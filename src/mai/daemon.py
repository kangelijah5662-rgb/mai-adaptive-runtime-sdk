"""A private, short-lived Ollama process. Never attach to the desktop daemon."""

import os
import socket
import subprocess
import time
import json
import urllib.request
from contextlib import contextmanager
import psutil
from .local import LocalModel


class Client(LocalModel):
    def __init__(self, server, name, digest):
        super().__init__(name, digest)
        self.server = server
        self.keep = 120
        self.stats = {}

    def api(self, endpoint, body=None):
        if body and "prompt" in body:
            body = dict(body, keep_alive=self.keep)
        response = self.server.call(endpoint, body)
        if body and "prompt" in body:
            self.stats = {
                k: response.get(k)
                for k in (
                    "load_duration",
                    "eval_duration",
                    "prompt_eval_duration",
                    "eval_count",
                    "prompt_eval_count",
                )
            }
        return response


class Server:
    def __init__(self, proc, port):
        self.proc, self.port = proc, port
        self.deadline = float("inf")
        self.http = LocalModel("", "").client

    def owned(self):
        return self.proc.poll() is None and any(
            c.status == psutil.CONN_LISTEN
            and c.laddr.ip == "127.0.0.1"
            and c.laddr.port == self.port
            for c in psutil.Process(self.proc.pid).net_connections("tcp")
        )

    def call(self, path, body=None):
        if not self.owned():
            raise RuntimeError("ownership_lost")
        remaining = min(30, self.deadline - time.monotonic())
        if remaining <= 0:
            raise TimeoutError
        req = urllib.request.Request(
            f"http://127.0.0.1:{self.port}/api/{path}",
            data=json.dumps(body).encode() if body else None,
            headers={"Content-Type": "application/json"},
        )
        with self.http.open(req, timeout=remaining) as r:
            return json.load(r)


@contextmanager
def dedicated():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    env = dict(
        os.environ,
        OLLAMA_HOST=f"127.0.0.1:{port}",
        OLLAMA_NO_CLOUD="1",
        OLLAMA_NOPRUNE="1",
        OLLAMA_NUM_PARALLEL="1",
        OLLAMA_MAX_QUEUE="1",
    )
    proc = subprocess.Popen(
        ["ollama", "serve"],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        server = Server(proc, port)
        for _ in range(150):
            if proc.poll() is not None:
                raise RuntimeError("private_service_failed")
            if server.owned():
                break
            time.sleep(0.05)
        else:
            raise TimeoutError("startup")
        if server.call("ps")["models"]:
            raise RuntimeError("unexpected_resident")
        yield server
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=8)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()
