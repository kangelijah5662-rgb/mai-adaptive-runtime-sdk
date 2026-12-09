"""Retail GTIN validation. No lookup of ownership or product identity."""

from mai.plugins import Manifest, Registry
from mai import TaskError


def obj(**props):
    return dict(
        type="object",
        properties=props,
        required=list(props),
        additionalProperties=False,
    )


SPEC = Manifest(
    id="retail.gtin",
    kind="tool",
    inputs=obj(
        code=dict(type="string", pattern=r"^(?:[0-9]{8}|[0-9]{12,14})$", maxLength=14)
    ),
    outputs=obj(gtin14=dict(type="string", pattern="^[0-9]{14}$")),
    estimated_mib=1,
    version="1.0",
    permissions=("retail.validate",),
    dependencies=(),
    source="Local implementation of the GS1 modulo-10 check digit, no weights",
    license="Apache-2.0",
    errors=("invalid_gtin",),
    verification="Preserve leading zeros and check the weighted sum on the padded representation",
)


def normalize(data):
    code = data["code"]
    if not code.isascii() or not code.isdigit():
        raise TaskError("invalid_gtin")
    total = sum(
        int(x) * (3 if i % 2 == 0 else 1) for i, x in enumerate(reversed(code[:-1]))
    )
    if (-total) % 10 != int(code[-1]):
        raise TaskError("invalid_gtin")
    return {"gtin14": code.zfill(14)}


def verify(data, result):
    digits = result["gtin14"]
    return (
        digits == data["code"].zfill(14)
        and sum(int(x) * w for x, w in zip(digits, [3, 1] * 7)) % 10 == 0
    )


if __name__ == "__main__":
    registry = Registry(allow=[SPEC.id], grants=["retail.validate"])
    registry.register(SPEC, normalize, verify, trusted=True)
    print(registry.execute(SPEC.id, code="4006381333931"))
