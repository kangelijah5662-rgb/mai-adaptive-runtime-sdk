"""Run from repository root after building the language helper."""

import io
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
from mai import Intelligence


def fixture(reference: str = "742851", blank: bool = False) -> bytes:
    image = Image.new("L", (1100, 200), 255)
    if not blank:
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=42)
        draw.multiline_text(
            (25, 25),
            f"Order {reference}\nPlease deliver this package to the front desk.\nThank you for your order.",
            font=font,
            fill=0,
            spacing=10,
        )
    out = io.BytesIO()
    image.save(out, format="PNG")
    return out.getvalue()


def reconcile(image: bytes, expected: str) -> dict:
    host = Intelligence(
        allow=["ocr", "language", "match"], language_helper=Path("build/language")
    )
    return host.execute("核对单据", image=image, expected=expected)


if __name__ == "__main__":
    print(reconcile(fixture(), "742851"))
