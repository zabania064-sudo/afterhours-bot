"""Generate the coinflip coin assets (heads / tails / mid-flip) with PIL.

Night-gold design: deep gold coin, dark rim with tick marks.
Heads = crescent moon + star (After Hours emblem). Tails = "AHC" monogram.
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
    d.text((cx, cy - 28), "AHC", font=_font(118), fill=(110, 76, 18, 255), anchor="mm")
    d.text((cx, cy + 148), "TAILS", font=_font(44), fill=(110, 76, 18, 255), anchor="mm")
    return img


def make_flip_gif(frames: int = 16) -> None:
    """A real spinning coin: two full turns, face swaps heads/tails as it
    rotates around the vertical axis, darker when edge-on."""
    import math
    from PIL import ImageEnhance
    heads, tails = draw_heads(), draw_tails()
    out = []
    for i in range(frames):
        theta = 2 * math.pi * 2 * i / frames
        c = math.cos(theta)
        w = max(0.07, abs(c))
        face = heads if c >= 0 else tails
        fw = max(2, int(S * w))
        squashed = face.resize((fw, S), Image.LANCZOS)
        # edge-on frames read darker, like a real coin catching less light
        bright = 0.45 + 0.55 * abs(c)
        squashed = ImageEnhance.Brightness(squashed).enhance(bright)
        canvas = Image.new("RGBA", (S, S), (0, 0, 0, 0))
        canvas.paste(squashed, ((S - fw) // 2, 0), squashed)
        out.append(canvas)
    out[0].save(OUT / "coin_flip_raw.gif", save_all=True, append_images=out[1:],
                duration=70, loop=0, disposal=2, transparency=0)
    # PIL's own GIF palette wrecks the face color; rebuild via ffmpeg's
    # palettegen/paletteuse, which keeps transparency and colors honest.
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        for i, fr in enumerate(out):
            fr.save(f"{td}/f{i:02d}.png")
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-i", f"{td}/f%02d.png",
                        "-vf", "palettegen=reserve_transparent=1", f"{td}/pal.png"], check=True)
        subprocess.run(["ffmpeg", "-y", "-v", "error", "-framerate", "14", "-i", f"{td}/f%02d.png",
                        "-i", f"{td}/pal.png", "-lavfi", "paletteuse=alpha_threshold=128",
                        str(OUT / "coin_flip.gif")], check=True)
    (OUT / "coin_flip_raw.gif").unlink(missing_ok=True)


if __name__ == "__main__":
    draw_heads().save(OUT / "coin_heads.png")
    draw_tails().save(OUT / "coin_tails.png")
    make_flip_gif()
    print("wrote", sorted(p.name for p in OUT.glob("coin_*")))
