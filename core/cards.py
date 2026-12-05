"""Drawn profile / rank cards (Pillow), in the After Hours style.

The reference bots (MEE6, Tatsu, Canvacord-style rank cards) all use the
same visual grammar, and this follows it: a dark card, a big circular
avatar with an accent ring on the left, the display name, RANK # and
LEVEL called out large on the right, and a gradient XP progress bar
with the numbers beside it. Colors are the house palette from
core/ui.py — moonlight violet on deep night.

Data in (plain dicts, unit-testable without Discord), PNG bytes out.
Avatar fetching lives with the callers (core.http); a missing avatar
falls back to an initial-letter disc, same as the family tree.
"""
import io

from PIL import Image, ImageDraw

# House palette (RGB mirrors of core/ui.py).
BG = (27, 25, 45)          # deep night panel
ACCENT = (167, 139, 250)   # moonlight violet == ui.ACCENT
ACCENT_2 = (244, 171, 252)  # gradient end — soft orchid
TEXT = (246, 245, 252)
MUTED = (166, 162, 198)
TRACK = (56, 52, 86)       # unfilled bar / hairlines

PROFILE_W, PROFILE_H = 1000, 560
RANK_W, RANK_H = 1000, 300


def _font(size: int, bold: bool = False):
    from core.tree import _font as tree_font
    return tree_font(size, bold)


def _fit(draw, text: str, font, max_width: int) -> str:
    """Truncate text with an ellipsis so it fits max_width."""
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "…", font=font) > max_width:
        text = text[:-1]
    return text.rstrip() + "…" if text else "…"


def _lerp(c1, c2, t: float):
    return tuple(round(a + (b - a) * t) for a, b in zip(c1, c2))


def _avatar_disc(raw: bytes | None, name: str, size: int) -> Image.Image:
    """A circular avatar image (RGBA): the fetched avatar, or an
    accent disc with the name's initial when there is no image."""
    disc = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    img = None
    if raw:
        try:
            src = Image.open(io.BytesIO(raw)).convert("RGB")
            side = min(src.width, src.height)
            left, top = (src.width - side) // 2, (src.height - side) // 2
            img = src.crop((left, top, left + side, top + side)).resize((size, size))
        except Exception:
            img = None
    if img is not None:
        mask = Image.new("L", (size, size), 0)
        ImageDraw.Draw(mask).ellipse([0, 0, size, size], fill=255)
        disc.paste(img, (0, 0), mask)
    else:
        d = ImageDraw.Draw(disc)
        d.ellipse([0, 0, size, size], fill=ACCENT + (255,))
        initial = (name[:1] or "?").upper()
        f = _font(int(size * 0.44), bold=True)
        tw = d.textlength(initial, font=f)
        d.text(((size - tw) / 2, size / 2 - size * 0.27), initial, font=f, fill=(255, 255, 255, 255))
    return disc


def _paste_avatar(canvas: Image.Image, raw, name: str, x: int, y: int, size: int):
    draw = ImageDraw.Draw(canvas)
    draw.ellipse([x - 5, y - 5, x + size + 5, y + size + 5], outline=ACCENT, width=6)
    disc = _avatar_disc(raw, name, size)
    canvas.paste(disc, (x, y), disc)


def _xp_bar(canvas: Image.Image, x: int, y: int, w: int, h: int, frac: float):
    """A rounded progress bar: dark track, violet-to-orchid gradient
    fill, and the percentage stamped in the middle."""
    frac = min(1.0, max(0.0, frac))
    mask = Image.new("L", (w, h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, w, h], radius=h // 2, fill=255)
    bar = Image.new("RGB", (w, h), TRACK)
    if frac > 0:
        strip = Image.new("RGB", (256, 1))
        strip.putdata([_lerp(ACCENT, ACCENT_2, i / 255) for i in range(256)])
        grad = strip.resize((w, h))
        bar.paste(grad.crop((0, 0, max(1, int(w * frac)), h)), (0, 0))
    canvas.paste(bar, (x, y), mask)
    draw = ImageDraw.Draw(canvas)
    pct = f"{int(frac * 100)}%"
    f = _font(int(h * 0.52), bold=True)
    tw = draw.textlength(pct, font=f)
    draw.text((x + (w - tw) / 2, y + h / 2 - int(h * 0.30)), pct, font=f, fill=(255, 255, 255))


def _right_text(draw, text: str, right_x: int, y: int, font, fill):
    tw = draw.textlength(text, font=font)
    draw.text((right_x - tw, y), text, font=font, fill=fill)


def render_rank_card(data: dict, avatar: bytes | None) -> bytes:
    """The slim level-focused card (MEE6/Tatsu rank-card layout)."""
    img = Image.new("RGB", (RANK_W, RANK_H), BG)
    _paste_avatar(img, avatar, data["name"], 44, 66, 168)
    draw = ImageDraw.Draw(img)
    name_f = _font(42, bold=True)
    draw.text((252, 46), _fit(draw, data["name"], name_f, 430), font=name_f, fill=TEXT)
    title_f = _font(26, bold=True)
    draw.text((252, 102), data["rank_title"], font=title_f, fill=ACCENT)
    big_f = _font(34, bold=True)
    rank_text = f"RANK #{data['rank_pos']}" if data.get("rank_pos") else "UNRANKED"
    _right_text(draw, rank_text, 956, 46, big_f, TEXT)
    _right_text(draw, f"LEVEL {data['level']}", 956, 92, big_f, ACCENT)
    label_f = _font(20, bold=True)
    draw.text((252, 168), "XP", font=label_f, fill=MUTED)
    nums = f"{data['xp_into']:,} / {data['xp_needed']:,} XP · {data['xp_total']:,} total"
    _right_text(draw, nums, 956, 166, _font(21), TEXT)
    frac = data["xp_into"] / data["xp_needed"] if data["xp_needed"] else 1.0
    _xp_bar(img, 252, 200, 704, 40, frac)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()


def render_profile_card(data: dict, avatar: bytes | None) -> bytes:
    """The full profile card: rank-card header plus the money / rep /
    achievement stat grid and the family line."""
    img = Image.new("RGB", (PROFILE_W, PROFILE_H), BG)
    _paste_avatar(img, avatar, data["name"], 48, 48, 204)
    draw = ImageDraw.Draw(img)
    name_f = _font(46, bold=True)
    draw.text((292, 52), _fit(draw, data["name"], name_f, 400), font=name_f, fill=TEXT)
    title_f = _font(27, bold=True)
    draw.text((292, 114), data["rank_title"], font=title_f, fill=ACCENT)
    big_f = _font(32, bold=True)
    rank_text = f"RANK #{data['rank_pos']}" if data.get("rank_pos") else "UNRANKED"
    _right_text(draw, rank_text, 952, 52, big_f, TEXT)
    _right_text(draw, f"LEVEL {data['level']}", 952, 96, big_f, ACCENT)
    label_f = _font(19, bold=True)
    draw.text((292, 168), "XP PROGRESS", font=label_f, fill=MUTED)
    nums = f"{data['xp_into']:,} / {data['xp_needed']:,} XP · {data['xp_total']:,} total"
    _right_text(draw, nums, 952, 164, _font(21), TEXT)
    frac = data["xp_into"] / data["xp_needed"] if data["xp_needed"] else 1.0
    _xp_bar(img, 292, 198, 660, 42, frac)

    stats = [
        ("WALLET", f"{data['wallet']:,}"),
        (data["bank_label"].upper(), f"{data['bank']:,}"),
        ("NET WORTH", f"{data['net_worth']:,}"),
        ("TOTAL XP", f"{data['xp_total']:,}"),
        ("REPUTATION", f"★ {data['rep']}"),
        ("ACHIEVEMENTS", data["achievements"]),
    ]
    lab_f = _font(18, bold=True)
    val_f = _font(31, bold=True)
    col_x = [48, 356, 664]
    for i, (label, value) in enumerate(stats):
        x = col_x[i % 3]
        y = 292 if i < 3 else 396
        draw.text((x, y), label, font=lab_f, fill=MUTED)
        draw.text((x, y + 28), _fit(draw, value, val_f, 280), font=val_f, fill=TEXT)

    draw.line([(48, 492), (952, 492)], fill=TRACK, width=2)
    fam = data.get("family_line")
    if fam:
        draw.text((48, 508), _fit(draw, fam, _font(22), 904), font=_font(22), fill=TEXT)
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
