"""Build a reviewed WAT example. Only the pinned binary can run."""

from pathlib import Path
import wasmtime
from mai.guest import invoke
from mai.plugins import Manifest, Registry

PIN = "15679aa7d560c0edd6f90517e8656e29af1d6354b01a3d10af17caeb2afa6db1"
SPEC = Manifest(
    "retail.digit",
    "tool",
    dict(
        type="object",
        properties=dict(payload=dict(type="integer", minimum=0, maximum=9999999999999)),
        required=["payload"],
        additionalProperties=False,
    ),
    dict(
        type="object",
        properties=dict(digit=dict(type="integer", minimum=0, maximum=9)),
        required=["digit"],
        additionalProperties=False,
    ),
    128,
    "1",
    ("guest.compute",),
    ("wasmtime",),
    "examples/check_digit.wat",
    "Apache-2.0",
    ("guest_timeout", "denied", "worker_failed"),
    "Recompute weighted checksum in the host",
)


def install(registry):
    module = bytes(
        wasmtime.wat2wasm(Path(__file__).with_name("check_digit.wat").read_text())
    )

    def run(fields):
        return dict(
            digit=invoke(module, fields["payload"], digest=PIN, approved=[PIN])[
                "result"
            ]
        )

    def verify(fields, out):
        return (
            out["digit"]
            + sum(
                int(c) * (1 if i % 2 else 3)
                for i, c in enumerate(reversed(str(fields["payload"])))
            )
        ) % 10 == 0

    registry.register(SPEC, run, verify, trusted=True)


if __name__ == "__main__":
    registry = Registry(allow=[SPEC.id], grants=SPEC.permissions)
    install(registry)
    print(registry.execute(SPEC.id, payload=400638133393))
