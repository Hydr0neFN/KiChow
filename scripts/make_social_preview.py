"""Make docs/media/social-preview.png (1280x640), GitHub's social card: the lit banner, one line and the address.

    node scripts/banner/render.mjs 1280 1 frames 0.5
    python scripts/make_social_preview.py frames/000.png [out.png]

GitHub does not read the image from the repo: upload it by hand under
Settings -> General -> Social preview (see docs/internal/REPO_SETTINGS.md).
"""
from __future__ import annotations

import sys
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
W, H = 1280, 640
LINE = "KiCad schematics that people can read, and the board from the same intent"
ADDRESS = "github.com/Hydr0neFN/KiChow"
FONTS = ("/System/Library/Fonts/Helvetica.ttc", r"C:\Windows\Fonts\segoeui.ttf",
         "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf")


def font(size: int) -> ImageFont.FreeTypeFont:
    for f in FONTS:
        if Path(f).exists():
            return ImageFont.truetype(f, size)
    return ImageFont.load_default(size)


def main(argv: list[str]) -> int:
    if not argv:
        print(__doc__)
        return 2
    out = Path(argv[1]) if len(argv) > 1 else ROOT / "docs" / "media" / "social-preview.png"
    frame = Image.open(argv[0]).convert("RGB")
    frame = frame.resize((W, round(frame.height * W / frame.width)), Image.Resampling.LANCZOS)
    im = Image.new("RGB", (W, H), (0, 0, 0))
    im.paste(frame, (0, 0))
    d = ImageDraw.Draw(im)
    d.text((W / 2, 566), LINE, font=font(30), fill=(238, 233, 224), anchor="ma")
    d.text((W / 2, 604), ADDRESS, font=font(21), fill=(168, 160, 148), anchor="ma")
    out.parent.mkdir(parents=True, exist_ok=True)
    im.save(out, optimize=True)
    print(f"{out} {im.size} {out.stat().st_size / 1e3:.0f} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
