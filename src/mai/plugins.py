"""Host-owned registry. Import only code already reviewed by the host."""

from dataclasses import dataclass, asdict
from importlib.metadata import version, PackageNotFoundError
import json
import re
import time
from .engine import TaskError
from .registry import ALIASES, CAPABILITIES, PLANS


@dataclass(frozen=True)
class Manifest:
    id: str
    kind: str
    inputs: dict
    outputs: dict
    estimated_mib: int
    version: str
    permissions: tuple[str, ...]
    dependencies: tuple[str, ...]
    source: str
    license: str
    errors: tuple[str, ...]
    verification: str


def copy_json(value):
    return json.loads(json.dumps(value, allow_nan=False))


def offline(schema):
    if isinstance(schema, dict):
        if any(
            k in schema
            for k in ("$ref", "$dynamicRef", "$recursiveRef", "$schema", "$id")
        ):
            raise ValueError("inline schemas only")
        for v in schema.values():
            offline(v)
    elif isinstance(schema, list):
        for v in schema:
            offline(v)


class Registry:
    def __init__(self, *, allow=(), grants=(), memory_mib=256):
        if type(memory_mib) is not int or memory_mib <= 0:
            raise ValueError("budget")
        self.allow = frozenset(allow)
        self.grants = frozenset(grants)
        self.memory_mib = memory_mib
        self._items = {}

    def register(self, manifest, handler, verify, *, trusted=False):
        if trusted is not True:
            raise TaskError("untrusted")
        from jsonschema import Draft202012Validator as Validator

        m = Manifest(**asdict(manifest))
        if (
            not re.fullmatch(r"[a-z][a-z0-9_.-]{1,63}", m.id)
            or m.id in self._items
            or m.id in CAPABILITIES
            or m.id in ALIASES
            or m.id in PLANS
        ):
            raise ValueError("reserved_or_duplicate")
        if (
            m.kind not in ("tool", "model")
            or type(m.estimated_mib) is not int
            or m.estimated_mib < 1
            or not callable(handler)
            or not callable(verify)
        ):
            raise ValueError("contract")
        for group in (m.permissions, m.dependencies, m.errors):
            if type(group) is not tuple or any(
                type(x) is not str or not x.strip() for x in group
            ):
                raise ValueError("metadata")
        if not m.errors or any(
            type(x) is not str or not x.strip()
            for x in (m.version, m.source, m.license, m.verification)
        ):
            raise ValueError("metadata")
        for schema in (m.inputs, m.outputs):
            offline(schema)
            if (
                schema.get("type") != "object"
                or schema.get("additionalProperties") is not False
            ):
                raise ValueError("closed_object_required")
            Validator.check_schema(schema)
        self._items[m.id] = (
            m,
            Validator(m.inputs),
            Validator(m.outputs),
            handler,
            verify,
        )

    def catalog(self):
        return [copy_json(asdict(item[0])) for item in self._items.values()]

    def execute(self, key, **fields):
        if key not in self.allow or key not in self._items:
            raise TaskError("denied")
        m, inputs, outputs, handler, verify = self._items[key]
        if not self.grants.issuperset(m.permissions):
            raise TaskError("denied")
        if m.estimated_mib > self.memory_mib:
            raise TaskError("budget")
        try:
            for dep in m.dependencies:
                version(dep)
        except PackageNotFoundError:
            raise TaskError("dependency") from None
        start = time.monotonic()
        try:
            data = copy_json(fields)
        except (TypeError, ValueError):
            raise TaskError("invalid_input") from None
        if not inputs.is_valid(data):
            raise TaskError("invalid_input")
        try:
            result = copy_json(handler(copy_json(data)))
        except Exception as e:
            reason = (
                str(e)
                if isinstance(e, TaskError) and str(e) in m.errors
                else "plugin_failed"
            )
            raise TaskError(reason) from None
        if not outputs.is_valid(result):
            raise TaskError("invalid_output")
        try:
            valid = verify(data, copy_json(result)) is True
        except Exception:
            valid = False
        if not valid:
            raise TaskError("verification_failed")
        return dict(
            result=result,
            events=[
                dict(
                    id=key,
                    version=m.version,
                    status="ok",
                    ms=(time.monotonic() - start) * 1000,
                )
            ],
        )
