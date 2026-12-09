from __future__ import annotations

import io
import logging
import math
import re
import subprocess
import time
from collections.abc import Iterable
from pathlib import Path
from typing import Any

import psutil

from .local import LocalModel
from .registry import ALIASES, CAPABILITIES, PLANS

log = logging.getLogger("mai")


class TaskError(ValueError):
    def __init__(self, reason: str, events: list[dict] | None = None):
        super().__init__(reason)
        self.events = list(events or [])


def clean_png(data: bytes) -> bytes:
    from PIL import Image

    if type(data) is not bytes or not 0 < len(data) <= 8_000_000:
        raise ValueError("invalid_image")
    if len(data) < 24 or data[:8] != b"\x89PNG\r\n\x1a\n":
        raise ValueError("invalid_image")
    width = int.from_bytes(data[16:20], "big")
    height = int.from_bytes(data[20:24], "big")
    if width * height > 6_000_000 or max(width, height) > 8000:
        raise ValueError("image_too_large")
    with Image.open(io.BytesIO(data), formats=["PNG"]) as image:
        if image.size != (width, height):
            raise ValueError("image_too_large")
        output = io.BytesIO()
        image.convert("L").save(output, format="PNG")
        return output.getvalue()


def infer(command: list[str], data: bytes, deadline: float) -> str:
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError
    result = subprocess.run(
        command,
        input=data,
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        timeout=remaining,
        check=True,
    )
    value = result.stdout.decode().strip()
    if not value or len(value) > 65536:
        raise TaskError("invalid_output")
    return value


class Intelligence:
    def __init__(
        self,
        *,
        allow: Iterable[str] = tuple(CAPABILITIES),
        memory_mib: int = 512,
        timeout_s: float = 15,
        language_helper: str | Path | None = None,
    ):
        self.allow = frozenset(allow)
        if self.allow.difference(CAPABILITIES):
            raise ValueError("unknown_capability")
        if type(memory_mib) is not int or memory_mib <= 0:
            raise ValueError("invalid_budget")
        if not math.isfinite(timeout_s) or timeout_s <= 0:
            raise ValueError("invalid_timeout")
        self.memory_mib = memory_mib
        self.timeout_s = timeout_s
        self.helper = Path(language_helper).resolve() if language_helper else None

    def execute(self, intent: str, **inputs: Any) -> dict:
        plan = PLANS.get(ALIASES.get(intent, intent))
        if not plan:
            raise TaskError("unsupported")
        return self._run(plan, inputs)

    def adaptive(self, intent: str, *, model: LocalModel, **inputs: Any) -> dict:
        """Use rules first. Unknown intents may use an explicitly supplied local router.

        Model startup has its own timeout and memory requirements outside tool admission.
        """
        if ALIASES.get(intent, intent) in PLANS:
            return self.execute(intent, **inputs)
        if not self.allow.intersection({"profit", "language"}):
            raise TaskError("denied")
        start = time.monotonic()
        try:
            with model.loaded():
                chosen = model.choose(intent, inputs, set(self.allow))
        except (OSError, RuntimeError, ValueError) as exc:
            raise TaskError("route_failed") from exc
        event = dict(
            id="local_router",
            status="ok",
            ms=(time.monotonic() - start) * 1000,
            host_rss=psutil.Process().memory_info().rss,
        )
        try:
            out = self.execute(chosen, **inputs)
        except TaskError as exc:
            raise TaskError(str(exc), [event, *exc.events]) from exc
        out["events"].insert(0, event)
        return out

    def _run(self, plan: tuple[str, ...], inputs: dict, *, deadline=None) -> dict:
        deadline = (
            deadline if deadline is not None else time.monotonic() + self.timeout_s
        )
        if not self.allow.issuperset(plan):
            raise TaskError("denied")
        if any(CAPABILITIES[k].estimated_mib > self.memory_mib for k in plan):
            raise TaskError("budget")
        if "language" in plan and not self.helper:
            raise TaskError("missing_helper")
        events: list[dict] = []
        state: dict = {}
        for key in plan:
            start = time.monotonic()
            reason = None
            try:
                if time.monotonic() >= deadline:
                    raise TimeoutError
                self._step(key, inputs, state, deadline)
                if time.monotonic() > deadline:
                    raise TimeoutError
            except TaskError as exc:
                reason = str(exc)
            except (TimeoutError, subprocess.TimeoutExpired):
                reason = "timeout"
            except (FileNotFoundError, PermissionError, ImportError):
                reason = "dependency"
            except subprocess.CalledProcessError:
                reason = "backend"
            except (
                KeyError,
                TypeError,
                ValueError,
                OSError,
                OverflowError,
                SyntaxError,
            ):
                reason = "invalid_input"
            events.append(
                dict(
                    id=key,
                    status=reason or "ok",
                    ms=round((time.monotonic() - start) * 1000, 3),
                    host_rss=psutil.Process().memory_info().rss,
                )
            )
            log.info("step %s", events[-1])
            if reason:
                raise TaskError(reason, events)
        return {"result": state, "events": events}

    def _step(self, key: str, inputs: dict, state: dict, deadline: float) -> None:
        if key == "profit":
            price, cost, fees = (inputs[k] for k in ("price", "cost", "fees"))
            if any(
                type(v) is not int or not 0 <= v <= 10**15 for v in (price, cost, fees)
            ):
                raise TaskError("invalid_cents")
            state["profit"] = price - cost - fees
        elif key == "ocr":
            raw = clean_png(inputs["image"])
            state["text"] = infer(
                ["tesseract", "stdin", "stdout", "-l", "eng", "--psm", "6"],
                raw,
                deadline,
            )
        elif key == "language":
            text = state["text"] if "text" in state else inputs["text"]
            if not isinstance(text, str) or not text.strip() or len(text) > 65536:
                raise TaskError("invalid_text")
            tag = infer([str(self.helper)], text.encode(), deadline)
            if tag == "und" or not re.fullmatch(r"[a-z]{2,3}(-[A-Za-z0-9]+)*", tag):
                raise TaskError("invalid_language")
            state["language"] = tag
        elif key == "match":
            expected = inputs["expected"]
            text = state.get("text", inputs.get("text"))
            if (
                not isinstance(text, str)
                or len(text) > 65536
                or not isinstance(expected, str)
            ):
                raise TaskError("invalid_reference")
            lines = [
                line.strip()
                for line in text.splitlines()
                if re.match(r"(?i)^order\b", line.strip())
            ]
            found = [
                m[1]
                for line in lines
                if (m := re.fullmatch(r"(?i)order[ \t]+([0-9]{6})", line))
            ]
            if len(lines) != 1:
                raise TaskError("mismatch")
            if found != [expected]:
                raise TaskError("mismatch")
            state["reference"] = expected
        else:
            raise TaskError("unsupported")
