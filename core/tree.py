"""Family tree: assemble a member's recorded family from the marriages
+ children tables, lay it out, and draw it as a PNG (Pillow).

Data model (all plain dicts, unit-testable without Discord):
  union node: {"a": uid, "b": uid | None, "roles": {uid: role},
               "children": [child node, ...]}
  child node: a union node, or a leaf {"person": uid}
Roles are "husband" / "wife" / "single" and only drive the card tint:
pink for the wife's card, blue for the husband's, violet for everyone
else — the customer's reference chart.

Layout is a simple recursive tidy-tree: partner cards sit side by side,
children blocks hang below, parents centered over their children.
Generation 0 is the top union; nothing renders below MAX_GEN.
"""
import io

from core import db

CARD_W, CARD_H = 168, 200
COUPLE_GAP = 28
H_GAP = 40
V_GAP = 110
MARGIN = 30
MAX_GEN = 5          # top union is gen 0 → descendants reach gen 5
MAX_PERSONS = 90     # hard stop so a huge family can't blow up the image

TINTS = {
    "husband": ((219, 234, 254), (96, 165, 250)),
    "wife": ((252, 231, 243), (244, 114, 182)),
    "single": ((237, 233, 254), (167, 139, 250)),
}


def _union_roles(guild_id: int, a: int, b: int | None) -> dict:
    if b is None:
        return {a: "single"}
    marriage = db.find_marriage_between(guild_id, a, b)
    if marriage is not None:
        return {marriage["husband_id"]: "husband", marriage["wife_id"]: "wife"}
    # No marriage record (e.g. a pre-bot family): display convention —
    # the first-recorded parent takes the left (husband) slot.
    return {a: "husband", b: "wife"}


def _children_rows(guild_id: int, a: int, b: int | None) -> list:
    if b is not None:
        return db.get_children_of_couple(guild_id, a, b)
    rows = db.get_children(guild_id, a)
    return [r for r in rows if r["parent_b"] is None and r["parent_a"] == a]


def _make_union(guild_id: int, a: int, b: int | None, gen: int, seen: set) -> dict:
    node = {"a": a, "b": b, "roles": _union_roles(guild_id, a, b), "children": []}
    if gen >= MAX_GEN:
        return node
    for row in _children_rows(guild_id, a, b):
        child_id = row["child_id"]
        if child_id in seen:
            node["children"].append({"person": child_id})
            continue
        seen.add(child_id)
        marriage = db.get_marriage(guild_id, child_id)
        if marriage is not None:
            node["children"].append(_make_union(
                guild_id, marriage["husband_id"], marriage["wife_id"], gen + 1, seen))
        elif _children_rows(guild_id, child_id, None):
            node["children"].append(_make_union(guild_id, child_id, None, gen + 1, seen))
        else:
            node["children"].append({"person": child_id})
    return node


def build_tree(guild_id: int, root_id: int) -> dict:
    """The family around one member: their parents' union on top when
    recorded (the member appears among its children), otherwise the
    member's own union — or the member alone with their children.
    Recorded siblings of the member who aren't already in the tree
    ride along as "side_siblings" — layout() parks their cards beside
    the member at the member's own generation."""
    seen: set = set()
    parents = db.get_parents(guild_id, root_id)
    if parents is not None:
        a, b = parents["parent_a"], parents["parent_b"]
        seen.update(x for x in (a, b) if x is not None)
        root = _make_union(guild_id, a, b, 0, seen)
    elif (marriage := db.get_marriage(guild_id, root_id)) is not None:
        seen.update((marriage["husband_id"], marriage["wife_id"]))
        root = _make_union(guild_id, marriage["husband_id"], marriage["wife_id"], 0, seen)
    else:
        seen.add(root_id)
        root = _make_union(guild_id, root_id, None, 0, seen)
    inside = persons(root)
    side = []
    for row in db.get_siblings(guild_id, root_id):
        other = db.sibling_other(row, root_id)
        if other not in inside and other not in side:
            side.append(other)
    root["focus"] = root_id
    root["side_siblings"] = side
    return root


def persons(tree: dict) -> set:
    out = set()

    def walk(node):
        if "person" in node:
            out.add(node["person"])
            return
        out.add(node["a"])
        if node["b"] is not None:
            out.add(node["b"])
        for child in node["children"]:
            walk(child)

    walk(tree)
    out.update(tree.get("side_siblings") or [])
    return out


def layout(tree: dict) -> tuple[list, list, int, int]:
    """Returns (placements, connectors, width, height). Placements are
    (user_id, center_x, top_y, gen, role); connectors are segments
    ((x1, y1), (x2, y2)) in absolute image coordinates."""
    placements: list = []
    connectors: list = []

    def place(node, left: float, gen: int) -> float:
        """Lay out a node with its left edge at `left`; returns its width."""
        y = MARGIN + gen * (CARD_H + V_GAP)
        if "person" in node:
            placements.append((node["person"], left + CARD_W / 2, y, gen, "single"))
            return CARD_W
        partners = [node["a"]] + ([node["b"]] if node["b"] is not None else [])
        couple_w = len(partners) * CARD_W + (COUPLE_GAP if len(partners) == 2 else 0)
        # children first, laid out from `left`; their placements and
        # connectors are the tail of both lists, so they can be shifted
        # as one block once the unit's true width is known.
        mark_p, mark_c = len(placements), len(connectors)
        child_widths = []
        child_left = left
        for child in node["children"]:
            w = place(child, child_left, gen + 1)
            child_widths.append(w)
            child_left += w + H_GAP
        kids_w = (sum(child_widths) + H_GAP * (len(child_widths) - 1)) if child_widths else 0
        width = max(couple_w, kids_w)
        if kids_w and width > kids_w:
            shift = (width - kids_w) / 2
            placements[mark_p:] = [(uid, cx + shift, ty, g, r)
                                   for uid, cx, ty, g, r in placements[mark_p:]]
            connectors[mark_c:] = [((x1 + shift, y1), (x2 + shift, y2))
                                   for (x1, y1), (x2, y2) in connectors[mark_c:]]
        p_left = left + (width - couple_w) / 2
        centers = []
        for i, uid in enumerate(partners):
            cx = p_left + i * (CARD_W + COUPLE_GAP) + CARD_W / 2
            placements.append((uid, cx, y, gen, node["roles"][uid]))
            centers.append(cx)
        if node["children"]:
            couple_cx = sum(centers) / len(centers)
            bus_y = y + CARD_H + V_GAP / 2
            connectors.append(((couple_cx, y + CARD_H), (couple_cx, bus_y)))
            tops = [_top_center(child, placements) for child in node["children"]]
            connectors.append(((min(tops), bus_y), (max(tops), bus_y)))
            for tx in tops:
                connectors.append(((tx, bus_y), (tx, y + CARD_H + V_GAP)))
        return width

    width = place(tree, MARGIN, 0)
    # Side siblings: a row of plain cards beside the focal member at
    # the member's own generation, joined by one horizontal bar at
    # card mid-height (drawn first, so it passes under the cards).
    side = tree.get("side_siblings") or []
    focal = next((p for p in placements if p[0] == tree.get("focus")), None)
    if side and focal is not None:
        _, fx, fy, fgen, _ = focal
        mid_y = fy + CARD_H / 2
        sx = MARGIN + width + H_GAP
        centers = []
        for uid in side:
            cx = sx + CARD_W / 2
            placements.append((uid, cx, fy, fgen, "single"))
            centers.append(cx)
            sx += CARD_W + H_GAP
        connectors.append(((fx, mid_y), (centers[-1], mid_y)))
        width = sx - H_GAP - MARGIN
    deepest = max((p[3] for p in placements), default=0)
    height = MARGIN * 2 + (deepest + 1) * CARD_H + deepest * V_GAP
    return placements, connectors, int(width + MARGIN * 2), int(height)


def _top_center(node, placements) -> float:
    """The x a child's connector lands on: the middle of its top row."""
    if "person" in node:
        uid = node["person"]
        for p in placements:
            if p[0] == uid:
                return p[1]
        return 0.0
    xs = [p[1] for p in placements if p[0] in (node["a"], node["b"])]
    return sum(xs) / len(xs) if xs else 0.0


# ---------------- rendering ----------------

_FONT_PATHS = [
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
]


def _font(size: int, bold: bool = False):
    from PIL import ImageFont
    paths = _FONT_PATHS if bold else list(reversed(_FONT_PATHS))
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default()


def _wrap(draw, text: str, font, max_width: int) -> list[str]:
    words, lines, current = text.split(), [], ""
    for word in words:
        trial = f"{current} {word}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = word
    if current:
        lines.append(current)
    return lines[:2] or [""]


def render_png(tree: dict, names: dict, avatars: dict) -> bytes:
    """Draw the tree. `names`: user_id -> display name. `avatars`:
    user_id -> raw image bytes (or missing/None for a letter card)."""
    from PIL import Image, ImageDraw

    placements, connectors, width, height = layout(tree)
    img = Image.new("RGB", (width, height), (247, 245, 240))
    draw = ImageDraw.Draw(img)
    for (x1, y1), (x2, y2) in connectors:
        draw.line([(x1, y1), (x2, y2)], fill=(120, 113, 108), width=3)
    name_font = _font(19, bold=True)
    role_font = _font(14)
    for uid, cx, top, _gen, role in placements:
        fill, border = TINTS[role]
        x0, y0, x1, y1 = cx - CARD_W / 2, top, cx + CARD_W / 2, top + CARD_H
        draw.rounded_rectangle([x0, y0, x1, y1], radius=16, fill=fill, outline=border, width=3)
        # avatar circle
        av_size = 96
        ax0, ay0 = cx - av_size / 2, y0 + 14
        avatar_img = None
        raw = avatars.get(uid)
        if raw:
            try:
                avatar_img = Image.open(io.BytesIO(raw)).convert("RGB")
                avatar_img.thumbnail((av_size, av_size))
            except Exception:
                avatar_img = None
        if avatar_img is not None:
            mask = Image.new("L", (av_size, av_size), 0)
            ImageDraw.Draw(mask).ellipse([0, 0, av_size, av_size], fill=255)
            img.paste(avatar_img, (int(ax0), int(ay0)), mask)
        else:
            draw.ellipse([ax0, ay0, ax0 + av_size, ay0 + av_size], fill=border)
            name = names.get(uid, f"User {uid}")
            initial = (name[:1] or "?").upper()
            f = _font(40, bold=True)
            tw = draw.textlength(initial, font=f)
            draw.text((cx - tw / 2, ay0 + av_size / 2 - 26), initial, font=f, fill=(255, 255, 255))
        # name (up to two lines, centered)
        name = names.get(uid, f"User {uid}")
        lines = _wrap(draw, name, name_font, CARD_W - 16)
        ty = y0 + 122
        for line in lines:
            tw = draw.textlength(line, font=name_font)
            draw.text((cx - tw / 2, ty), line, font=name_font, fill=(31, 27, 24))
            ty += 24
        label = {"husband": "Husband", "wife": "Wife"}.get(role)
        if label:
            tw = draw.textlength(label, font=role_font)
            draw.text((cx - tw / 2, y0 + CARD_H - 26), label, font=role_font, fill=(87, 80, 75))
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
