"""Generate the coinflip coin assets (heads / tails / mid-flip) with PIL.

Night-gold design: deep gold coin, dark rim with tick marks.
Heads = crescent moon + star (After Hours emblem). Tails = "AH" monogram.
Run once; outputs live in ../assets/. Re-run to regenerate.
"""
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

OUT = Path(__file__).resolve().parent.parent / "assets"
OUT.mkdir(exist_ok=True)
S = 480


def _font(size: int, bold: bool = True):
    names = [
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf" if bold
        else "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for n in names:
        try:
            return ImageFont.truetype(n, size)
        except OSError:
            continue
    return ImageFont.load_default()


def coin_base(squash: float = 1.0) -> Image.Image:
    """A gold coin. squash < 1 squashes it vertically (mid-flip look)."""
    img = Image.new("RGBA", (S, int(S * squash) + 8), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    cx, cy = S // 2, (int(S * squash) + 8) // 2
    rx, ry = S // 2 - 6, int((S // 2 - 6) * squash)
    # body: layered ellipses for a simple radial shade
    for i, col in enumerate([(120, 84, 20, 255), (150, 108, 28, 255), (176, 130, 38, 255),
                             (198, 152, 50, 255), (214, 170, 66, 255)]):
        f = 1 - i * 0.045
        d.ellipse([cx - rx * f, cy - ry * f, cx + rx * f, cy + ry * f], fill=col)
    # rim
    d.ellipse([cx - rx, cy - ry, cx + rx, cy + ry], outline=(92, 62, 14, 255), width=6)
    # rim ticks
    import math
    for k in range(48):
        a = 2 * math.pi * k / 48
        x1, y1 = cx + (rx - 16) * math.cos(a), cy + (ry - 16 * squash) * math.sin(a)
        x2, y2 = cx + (rx - 4) * math.cos(a), cy + (ry - 4 * squash) * math.sin(a)
        d.line([x1, y1, x2, y2], fill=(120, 84, 20, 255), width=3)
    # inner ring
    f = 0.78
    d.ellipse([cx - rx * f, cy - ry * f, cx + rx * f, cy + ry * f],
              outline=(120, 84, 20, 255), width=4)
    return img


def draw_heads() -> Image.Image:
    img = coin_base()
    d = ImageDraw.Draw(img)
    cx, cy = S // 2, S // 2
    # crescent moon: gold-dark circle minus offset circle of the face color
    r = 105
    d.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(110, 76, 18, 255))
    d.ellipse([cx - r + 62, cy - r - 18, cx + r + 62, cy + r - 18], fill=(214, 170, 66, 255))
    # star
    import math
    sx, sy, ro, ri = cx + 58, cy - 58, 34, 14
    pts = []
    for k in range(10):
        ang = -math.pi / 2 + k * math.pi / 5
        rad = ro if k % 2 == 0 else ri
        pts.append((sx + rad * math.cos(ang), sy + rad * math.sin(ang)))
    d.polygon(pts, fill=(110, 76, 18, 255))
    d.text((cx, cy + 148), "HEADS", font=_font(44), fill=(110, 76, 18, 255), anchor="mm")
    return img


def draw_tails() -> Image.Image:
    img = coin_base()
    d = ImageDraw.Draw(img)
    cx, cy = S // 2, S // 2
    d.text((cx, cy - 28), "AH", font=_font(150), fill=(110, 76, 18, 255), anchor="mm")
    d.text((cx, cy + 148), "TAILS", font=_font(44), fill=(110, 76, 18, 255), anchor="mm")
    return img


def draw_flip() -> Image.Image:
    return coin_base(squash=0.32)


if __name__ == "__main__":
    draw_heads().save(OUT / "coin_heads.png")
    draw_tails().save(OUT / "coin_tails.png")
    draw_flip().save(OUT / "coin_flip.png")
    print("wrote", sorted(p.name for p in OUT.glob("coin_*.png")))
