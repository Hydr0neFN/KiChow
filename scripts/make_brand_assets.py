"""Draw the KiChow brand assets with Pillow (no design tools, the same result on each run).

    python scripts/make_brand_assets.py

Writes:
  installer/windows/assets/welcome.bmp   164x314  MUI2 welcome/finish side panel  (via installer/windows/make_art.py:
  installer/windows/assets/header.bmp    150x57   MUI2 page header                 a real board, no text)
  installer/windows/assets/kichow.ico    16…256   installer / uninstaller / shortcut icon
  mcpb/icon.png                          512x512  Claude Desktop extension icon
  plugin/assets/logo.png                 256x256  Claude Code / Codex plugin logo

The mark is a "K" of PCB traces: 45-degree corners and plated pads. A shine crosses the copper, as in the banner
(scripts/banner/scene.html). The tile has the colour of KiSpice.
"""
from __future__ import annotations

import argparse
import math
import os
import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
BG = (0x13, 0x26, 0x2A)
COPPER, SHINE = (0xF2, 0x9A, 0x50), (0xFF, 0xF3, 0xDC)

# "K" in a 100x100 design box
STROKES = [[(31, 21), (31, 79)], [(69, 21), (40, 50), (69, 79)], [(31, 50), (40, 50)]]
PADS = [(31, 21), (31, 79), (69, 21), (69, 79)]
SMALL = [[(30, 17), (30, 83)], [(72, 17), (39, 50), (72, 83)], [(30, 50), (39, 50)]]     # tiny sizes: bolder, no pads
BAND = 54                                                                               # where the shine is, along x - 0.3 (y - 50)


def _mix(a, b, t: float) -> tuple:
    return tuple(round(p + (q - p) * t) for p, q in zip(a, b))


def _copper(size: int) -> Image.Image:
    """The colour of the copper for each place of the tile, with the bright band."""
    strip = Image.new("RGB", (400, 1))                       # the places -100 to 300 of the design box
    for i in range(400):
        strip.putpixel((i, 0), _mix(COPPER, SHINE, 0.9 * math.exp(-((i - 100 - BAND) / 4.5) ** 2)))
    k = 100.0 / size
    return strip.resize((400, 3)).transform((size, size), Image.Transform.AFFINE,
                                            (k, -0.3 * k, 100 + 15, 0, 0, 1), Image.Resampling.BILINEAR)


def _star(size: int, at: tuple, reach: float) -> Image.Image:
    """A glint with four rays, and a soft light around it."""
    k = size / 100.0
    out = Image.new("L", (size, size), 0)
    pts = []
    for i in range(8):
        r = reach if i % 2 == 0 else reach * 0.13
        a = math.radians(45 * i - 12)
        pts.append(((at[0] + r * math.cos(a)) * k, (at[1] + r * math.sin(a)) * k))
    ImageDraw.Draw(out).polygon(pts, fill=255)
    glow = out.filter(ImageFilter.GaussianBlur(reach * 0.16 * k)).point(lambda v: min(255, int(v * 1.5)))
    return Image.composite(Image.new("L", out.size, 255), glow, out)


def draw_mark(size: int, tile: bool = True) -> Image.Image:
    """The mark at ``size`` px (drawn four times as large, then made smaller)."""
    s = size * 4
    k = s / 100.0
    small = size <= 24
    im = Image.new("RGBA", (s, s), (0, 0, 0, 0))
    if tile:
        ImageDraw.Draw(im).rounded_rectangle([0, 0, s - 1, s - 1], radius=int(s * 0.19), fill=BG + (255,))
    mask = Image.new("L", (s, s), 0)
    d = ImageDraw.Draw(mask)
    w = (15.0 if small else 9.0) * k

    def dot(x, y, r, fill):
        d.ellipse([x * k - r, y * k - r, x * k + r, y * k + r], fill=fill)

    for path in SMALL if small else STROKES:
        d.line([(x * k, y * k) for x, y in path], fill=255, width=round(w), joint="curve")
        for x, y in path:
            dot(x, y, w / 2, 255)
    if not small:
        for x, y in PADS:
            dot(x, y, 9.2 * k, 255)
        for x, y in PADS:
            dot(x, y, 3.4 * k, 0)
    im.paste(Image.new("RGB", (s, s), COPPER) if small else _copper(s), (0, 0), mask)
    if size >= 48:
        im.paste(Image.new("RGB", (s, s), (255, 250, 238)), (0, 0), _star(s, (69, 21), 21.0))
    return im.resize((size, size), Image.Resampling.LANCZOS)


def icon(path: Path):
    sizes = [16, 20, 24, 32, 40, 48, 64, 128, 256]
    imgs = [draw_mark(s) for s in sizes]
    imgs[-1].save(path, format="ICO", sizes=[(s, s) for s in sizes], append_images=imgs[:-1])


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("--root", default=str(ROOT))
    a = ap.parse_args(argv)
    root = Path(a.root)
    inst = root / "installer" / "windows" / "assets"
    inst.mkdir(parents=True, exist_ok=True)
    # the installer's side panel and header are drawn from a real board by installer/windows/make_art.py
    import importlib.util
    spec = importlib.util.spec_from_file_location("make_art", ROOT / "installer" / "windows" / "make_art.py")
    art = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(art)
    art.main(["--out", str(inst)])
    icon(inst / "kichow.ico")
    (root / "mcpb").mkdir(exist_ok=True)
    draw_mark(512).save(root / "mcpb" / "icon.png", optimize=True)
    (root / "plugin" / "assets").mkdir(parents=True, exist_ok=True)
    draw_mark(256).save(root / "plugin" / "assets" / "logo.png", optimize=True)
    # previews for humans (not shipped)
    prev = Path(os.environ["COPPER_ASSET_PREVIEW"]) if os.environ.get("COPPER_ASSET_PREVIEW") else None
    if prev:
        prev.mkdir(parents=True, exist_ok=True)
        for s in (16, 32, 48):
            draw_mark(s).resize((s * 8, s * 8), Image.Resampling.NEAREST).save(prev / f"icon{s}x8.png")
        Image.open(inst / "welcome.bmp").resize((328, 628), Image.Resampling.LANCZOS).save(prev / "welcome2x.png")
        Image.open(inst / "header.bmp").resize((450, 171), Image.Resampling.LANCZOS).save(prev / "header3x.png")
    print("brand assets written under", root)


if __name__ == "__main__":
    sys.exit(main())
