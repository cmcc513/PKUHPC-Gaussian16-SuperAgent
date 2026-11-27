"""Generate the application icon (multi-size .ico + a 256 px PNG).

Run after changing the design::

    python scripts/make_icon.py

The drawing is generated from code so the repository carries no third-party artwork:
a dark rounded tile with a ball-and-stick fragment (C–O–H) in the workbench palette.
"""

from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw

ROOT = Path(__file__).resolve().parents[1]
ICON_DIR = ROOT / "src" / "pkuhpc_g16" / "resources" / "icons"
CANVAS = 1024
SIZES = [16, 24, 32, 48, 64, 128, 256]

TOP = (22, 32, 46)
BOTTOM = (8, 12, 18)
FRAME = (47, 129, 247, 110)

CARBON = ((110, 214, 236), (24, 92, 120))
OXYGEN = ((255, 138, 128), (168, 38, 38))
HYDROGEN = ((246, 249, 252), (170, 182, 196))
BOND = (206, 216, 227)


def _gradient(size: int) -> Image.Image:
    image = Image.new("RGB", (size, size), BOTTOM)
    draw = ImageDraw.Draw(image)
    for y in range(size):
        ratio = y / max(1, size - 1)
        color = tuple(
            int(round(TOP[channel] + (BOTTOM[channel] - TOP[channel]) * ratio)) for channel in range(3)
        )
        draw.line([(0, y), (size, y)], fill=color)
    return image


def _ball(image: Image.Image, center: tuple[int, int], radius: int, colors) -> None:
    """Radial-shaded sphere with a soft rim, drawn as shrinking circles."""
    outer, inner = colors
    draw = ImageDraw.Draw(image)
    steps = max(24, radius // 3)
    for step in range(steps, 0, -1):
        ratio = step / steps
        color = tuple(
            int(round(outer[channel] + (inner[channel] - outer[channel]) * (1 - ratio) ** 0.85))
            for channel in range(3)
        )
        x0 = center[0] - radius * ratio
        y0 = center[1] - radius * ratio
        x1 = center[0] + radius * ratio
        y1 = center[1] + radius * ratio
        draw.ellipse([x0, y0, x1, y1], fill=color)
    # soft specular highlight, blended instead of painted as a flat disc
    glow = int(radius * 0.34)
    highlight = Image.new("RGBA", image.size, (0, 0, 0, 0))
    ImageDraw.Draw(highlight).ellipse(
        [
            center[0] - glow + int(radius * 0.30),
            center[1] - glow - int(radius * 0.34),
            center[0] + glow + int(radius * 0.30),
            center[1] + glow - int(radius * 0.34),
        ],
        fill=(255, 255, 255, 80),
    )
    image.alpha_composite(highlight)
    draw.ellipse(
        [
            center[0] - radius,
            center[1] - radius,
            center[0] + radius,
            center[1] + radius,
        ],
        outline=(10, 14, 20, 190),
        width=max(4, radius // 14),
    )


def _stick(draw: ImageDraw.ImageDraw, start: tuple[int, int], end: tuple[int, int], width: int) -> None:
    draw.line([start, end], fill=BOND, width=width)
    radius = width // 2
    for point in (start, end):
        draw.ellipse(
            [point[0] - radius, point[1] - radius, point[0] + radius, point[1] + radius], fill=BOND
        )


def render(size: int = CANVAS) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle([36, 36, size - 36, size - 36], radius=190, fill=255)

    background = _gradient(size).convert("RGBA")
    image = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    image.paste(background, (0, 0), mask)

    frame = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    ImageDraw.Draw(frame).rounded_rectangle(
        [36, 36, size - 36, size - 36], radius=190, outline=FRAME, width=10
    )
    image = Image.alpha_composite(image, frame)

    carbon = (330, 590)
    oxygen = (566, 404)
    hydrogen = (712, 656)
    draw = ImageDraw.Draw(image)
    _stick(draw, carbon, oxygen, 54)
    _stick(draw, oxygen, hydrogen, 42)

    _ball(image, carbon, 140, CARBON)
    _ball(image, oxygen, 112, OXYGEN)
    _ball(image, hydrogen, 82, HYDROGEN)
    return image


def main() -> int:
    ICON_DIR.mkdir(parents=True, exist_ok=True)
    master = render(CANVAS)
    png = ICON_DIR / "app-256.png"
    master.resize((256, 256), Image.LANCZOS).save(png)
    preview = ICON_DIR / "app-preview.png"
    master.resize((512, 512), Image.LANCZOS).save(preview)

    ico = ICON_DIR / "app.ico"
    master.save(ico, format="ICO", sizes=[(size, size) for size in SIZES])
    for size in SIZES:
        master.resize((size, size), Image.LANCZOS).save(ICON_DIR / f"app-{size}.png")
    print(f"图标已生成：{ico}（{', '.join(str(s) for s in SIZES)} px）、{png}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
