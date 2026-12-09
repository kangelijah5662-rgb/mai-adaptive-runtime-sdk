from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class Capability:
    id: str
    kind: str
    input: str
    output: str
    estimated_mib: int
    backend: str
    version: str = "1"
    network: bool = False


CAPABILITIES = MappingProxyType(
    {
        item.id: item
        for item in (
            Capability("profit", "tool", "integer cents", "integer cents", 1, "python"),
            Capability("ocr", "model", "PNG", "text", 256, "tesseract eng"),
            Capability(
                "language",
                "model",
                "text",
                "language tag",
                128,
                "Apple NaturalLanguage",
            ),
            Capability(
                "match",
                "tool",
                "text and expected reference",
                "matched ID",
                1,
                "python",
            ),
        )
    }
)

PLANS = {
    "reference": ("match",),
    "profit": ("profit",),
    "language": ("language",),
    "ocr": ("ocr",),
    "document": ("ocr", "match", "language"),
}
ALIASES = {
    "计算利润": "profit",
    "识别语言": "language",
    "识别文字": "ocr",
    "核对单据": "document",
}
