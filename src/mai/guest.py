"""Pinned core WebAssembly only. No WASI, imports, filesystem or network API."""

import hashlib
import json
import math
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from .engine import TaskError


def invoke(module, value, *, digest, approved=(), pages=2, fuel=100000, timeout=3):
    if (
        type(module) is not bytes
        or not 8 <= len(module) <= 65536
        or module[:8] != b"\0asm\x01\0\0\0"
    ):
        raise TaskError("binary")
    actual = hashlib.sha256(module).hexdigest()
    if actual != digest or actual not in frozenset(approved):
        raise TaskError("denied")
    if type(value) is not int or not -(2**63) <= value < 2**63:
        raise TaskError("integer")
    if (
        type(pages) is not int
        or not 1 <= pages <= 64
        or type(fuel) is not int
        or not 1 <= fuel <= 10000000
        or not math.isfinite(timeout)
        or not 0 < timeout <= 30
    ):
        raise TaskError("limits")
    with tempfile.TemporaryDirectory() as folder:
        try:
            r = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    str(Path(__file__).resolve().with_name("_guest.py")),
                    str(value),
                    str(pages),
                    str(fuel),
                ],
                input=module,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
                cwd=folder,
                env={
                    "HOME": folder,
                    "TMPDIR": folder,
                    "PATH": os.defpath,
                    "RAYON_NUM_THREADS": "1",
                },
                timeout=timeout,
            )
        except subprocess.TimeoutExpired:
            raise TaskError("guest_timeout") from None
    if r.returncode:
        raise TaskError("worker_failed")
    out = json.loads(r.stdout)
    if "error" in out:
        raise TaskError(out["error"])
    return dict(digest=actual, **out)
