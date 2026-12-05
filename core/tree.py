"""Family tree: assemble a member's recorded family from the marriages
+ children tables, lay it out, and draw it as a PNG (Pillow).

Data model (all plain dicts, unit-testable without Discord):
  union node: {"a": uid, "b": uid | None, "roles": {uid: role},
               "labels": {uid: label}, "children": [child node, ...]}
  child node: a union node, or a leaf {"person": uid, "label": label}
Roles are "husband" / "wife" / "single" and only drive the card tint:
pink for the wife's card, blue for the husband's, violet for everyone
else — the customer's reference chart.

Labels are computed at build time, relative to the member the tree was
built for (the focal): "Self", "Husband"/"Wife", "Father"/"Mother",
"Son"/"Daughter", "Sibling", … — one per card, drawn under the name.
The root node also carries "row_labels" for its row siblings.

Sibling placement follows real genealogy drawing: when the focal has
recorded parents, recorded siblings hang in the parents' children row
exactly like birth siblings. With no recorded parents, the focal and
their siblings share the top row under one horizontal sibling bar —
but only while nobody in the group has a spouse: once any of them is
married, a spouse in that top row breaks the sibling row, so the
siblings drop a generation and hang under the focal's union like
children instead (Grimm's ruling, 2026-12-05).

Layout is a simple recursive tidy-tree: partner cards sit side by side,
children blocks hang below, parents centered over their children.
Generation 0 is the top union; nothing renders below MAX_GEN.
"""
import io

from core import db

CARD_W, CARD_H = 168, 216
COUPLE_GAP = 28
H_GAP = 40
V_GAP = 110
MARGIN = 30
SIB_BAR_LIFT = 46   # extra headroom when a sibling bar rides above the top row
SIB_BAR_DROP = 26   # bar sits this far above the sibling cards' tops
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


def _child_node(guild_id: int, child_id: int, gen: int, seen: set) -> dict:
    """One child of a union, built the way every child is built: a
    union node when the child has a marriage or children of their own,
    a plain leaf otherwise. `seen` must already contain child_id."""
    marriage = db.get_marriage(guild_id, child_id)
    if marriage is not None:
        return _make_union(
            guild_id, marriage["husband_id"], marriage["wife_id"], gen, seen)
    if _children_rows(guild_id, child_id, None):
        return _make_union(guild_id, child_id, None, gen, seen)
    return {"person": child_id}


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
        node["children"].append(_child_node(guild_id, child_id, gen + 1, seen))
    return node


# ---------------- relationship labels (relative to the focal) ----------------

def _relation_facts(guild_id: int, focal_id: int) -> dict:
    """Who everyone is to the focal member, straight from the records:
    id sets for each relation the label rules consult."""
    parents = db.get_parents(guild_id, focal_id)
    parent_ids: set = set()
    if parents is not None:
        parent_ids = {p for p in (parents["parent_a"], parents["parent_b"]) if p is not None}
    grandparent_ids: set = set()
    for pid in parent_ids:
        gp = db.get_parents(guild_id, pid)
        if gp is not None:
            grandparent_ids.update(
                p for p in (gp["parent_a"], gp["parent_b"]) if p is not None)
    spouse_id = None
    marriage = db.get_marriage(guild_id, focal_id)
    if marriage is not None:
        spouse_id = (marriage["wife_id"] if marriage["husband_id"] == focal_id
                     else marriage["husband_id"])
    child_ids = {r["child_id"] for r in db.get_children(guild_id, focal_id)}
    grandchild_ids: set = set()
    for cid in child_ids:
        grandchild_ids.update(r["child_id"] for r in db.get_children(guild_id, cid))
    sibling_ids = {db.sibling_other(r, focal_id) for r in db.get_siblings(guild_id, focal_id)}
    for pid in parent_ids:  # birth siblings share a recorded parent
        sibling_ids.update(r["child_id"] for r in db.get_children(guild_id, pid))
    sibling_ids.discard(focal_id)
    return {"parents": parent_ids, "grandparents": grandparent_ids,
            "spouse": spouse_id, "children": child_ids,
            "grandchildren": grandchild_ids, "siblings": sibling_ids}


def _label_for(guild_id: int, focal_id: int, facts: dict, uid: int,
               role: str | None) -> str:
    """The label for one card. `role` is the person's husband/wife role
    in their own union when one is recorded ("single"/None otherwise);
    gendered words are only used when that role is actually known."""
    if uid == focal_id:
        return "Self"
    if uid == facts["spouse"]:
        return {"husband": "Husband", "wife": "Wife"}.get(role, "Spouse")
    if uid in facts["parents"]:
        return {"husband": "Father", "wife": "Mother"}.get(role, "Parent")
    if uid in facts["grandparents"]:
        return {"husband": "Grandfather", "wife": "Grandmother"}.get(role, "Grandparent")
    if uid in facts["children"]:
        return {"husband": "Son", "wife": "Daughter"}.get(role, "Child")
    if uid in facts["siblings"]:
        link = db.get_sibling_link(guild_id, focal_id, uid)
        # The stored word names the target from the ASKER's side; it
        # describes this sibling from the focal's side only when the
        # focal was the asker.
        if link is not None and link["user_a"] == focal_id:
            return str(link["relation"]).capitalize()
        return "Sibling"
    if uid in facts["grandchildren"]:
        return "Grandchild"
    return {"husband": "Husband", "wife": "Wife"}.get(role, "Relative")


def relation_label(guild_id: int, focal_id: int, uid: int,
                   role: str | None = None) -> str:
    """One person's label relative to a focal member — the same rules
    build_tree stamps onto the nodes, exposed for direct checks."""
    return _label_for(guild_id, focal_id, _relation_facts(guild_id, focal_id), uid, role)


def _assign_labels(guild_id: int, root: dict, focal_id: int) -> None:
    """Stamp a label onto every node (and the row siblings) of a
    built tree, relative to the focal member."""
    facts = _relation_facts(guild_id, focal_id)

    def walk(node):
        if "person" in node:
            node["label"] = _label_for(guild_id, focal_id, facts, node["person"], None)
            return
        node["labels"] = {
            uid: _label_for(guild_id, focal_id, facts, uid, node["roles"].get(uid))
            for uid in (node["a"], node["b"]) if uid is not None
        }
        for child in node["children"]:
            walk(child)

    walk(root)
    root["row_labels"] = {
        uid: _label_for(guild_id, focal_id, facts, uid, None)
        for uid in root.get("row_siblings") or []
    }


def build_tree(guild_id: int, root_id: int) -> dict:
    """The family around one member: their parents' union on top when
    recorded (the member appears among its children), otherwise the
    member's own union — or the member alone with their children.
    Recorded siblings of the member who aren't already in the tree
    join the drawing the way a real family tree puts them: as extra
    children of the parents' union when the parents are recorded
    (built exactly like birth siblings); as children of the member's
    own union when anyone in the parentless sibling group has a
    spouse (a married top row can't carry a sibling bar); otherwise
    as "row_siblings" sharing the member's own row under a sibling
    bar."""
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
    extra = []
    for row in db.get_siblings(guild_id, root_id):
        other = db.sibling_other(row, root_id)
        if other not in inside and other not in extra:
            extra.append(other)
    root["focus"] = root_id
    if parents is not None:
        for uid in extra:
            if uid in seen:
                continue
            seen.add(uid)
            root["children"].append(_child_node(guild_id, uid, 1, seen))
        root["row_siblings"] = []
    elif extra and _group_has_spouse(guild_id, root_id, extra):
        # A spouse anywhere in a parentless sibling group breaks the
        # top row: the focal's union stays the root and the siblings
        # drop a generation, hanging under it exactly like children —
        # each as their own unit, spouse and children included.
        for uid in extra:
            if uid in seen:
                continue
            seen.add(uid)
            root["children"].append(_child_node(guild_id, uid, 1, seen))
        root["row_siblings"] = []
    else:
        root["row_siblings"] = extra
    _assign_labels(guild_id, root, root_id)
    return root


def _group_has_spouse(guild_id: int, focal_id: int, sibling_ids: list) -> bool:
    """True when the focal or any of their recorded siblings has a
    marriage — the trigger for dropping a parentless sibling group a
    generation instead of drawing the sibling bar."""
    return any(db.get_marriage(guild_id, uid) is not None
               for uid in [focal_id, *sibling_ids])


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
    out.update(tree.get("row_siblings") or [])
    return out


def layout(tree: dict) -> tuple[list, list, int, int]:
    """Returns (placements, connectors, width, height). Placements are
    (user_id, center_x, top_y, gen, role, label); connectors are
    segments ((x1, y1), (x2, y2)) in absolute image coordinates."""
    placements: list = []
    connectors: list = []

    def place(node, left: float, gen: int) -> float:
        """Lay out a node with its left edge at `left`; returns its width."""
        y = MARGIN + gen * (CARD_H + V_GAP)
        if "person" in node:
            placements.append((node["person"], left + CARD_W / 2, y, gen,
                               "single", node.get("label", "")))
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
            placements[mark_p:] = [(uid, cx + shift, ty, g, r, lbl)
                                   for uid, cx, ty, g, r, lbl in placements[mark_p:]]
            connectors[mark_c:] = [((x1 + shift, y1), (x2 + shift, y2))
                                   for (x1, y1), (x2, y2) in connectors[mark_c:]]
        p_left = left + (width - couple_w) / 2
        centers = []
        for i, uid in enumerate(partners):
            cx = p_left + i * (CARD_W + COUPLE_GAP) + CARD_W / 2
            placements.append((uid, cx, y, gen, node["roles"][uid],
                               (node.get("labels") or {}).get(uid, "")))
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
    # Row siblings (only when the focal has no recorded parents): the
    # focal and their siblings share the top row under one horizontal
    # sibling bar, standard genealogy style. The placed tree shifts
    # down by SIB_BAR_LIFT so the bar and its drop ticks get clear
    # space above the cards instead of crossing them.
    row = tree.get("row_siblings") or []
    row_labels = tree.get("row_labels") or {}
    focal = next((p for p in placements if p[0] == tree.get("focus")), None)
    lift = 0
    if row and focal is not None:
        lift = SIB_BAR_LIFT
        placements = [(uid, cx, ty + lift, g, r, lbl)
                      for uid, cx, ty, g, r, lbl in placements]
        connectors = [((x1, y1 + lift), (x2, y2 + lift))
                      for (x1, y1), (x2, y2) in connectors]
        _, fx, fy, fgen, _, _ = next(
            p for p in placements if p[0] == tree.get("focus"))
        bar_y = fy - SIB_BAR_DROP
        sx = MARGIN + width + H_GAP
        centers = [fx]
        for uid in row:
            cx = sx + CARD_W / 2
            placements.append((uid, cx, fy, fgen, "single", row_labels.get(uid, "")))
            centers.append(cx)
            sx += CARD_W + H_GAP
        connectors.append(((min(centers), bar_y), (max(centers), bar_y)))
        for cx in centers:
            connectors.append(((cx, bar_y), (cx, fy)))
        width = sx - H_GAP - MARGIN
    deepest = max((p[3] for p in placements), default=0)
    height = MARGIN * 2 + lift + (deepest + 1) * CARD_H + deepest * V_GAP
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
    """Wrap a display name into at most two lines that FIT max_width.
    A single token wider than the line (long spaceless Discord names)
    is hard-broken character by character — before this, such a name
    was drawn whole and spilled sideways across the neighbouring
    cards, which is the overlap Grimm reported. When two lines still
    can't hold the name, the second line is ellipsized so the cut is
    visible instead of silent."""
    tokens: list[str] = []
    for word in text.split():
        while word and draw.textlength(word, font=font) > max_width:
            cut = 1
            while (cut < len(word)
                   and draw.textlength(word[:cut + 1], font=font) <= max_width):
                cut += 1
            tokens.append(word[:cut])
            word = word[cut:]
        if word:
            tokens.append(word)
    lines, current = [], ""
    for token in tokens:
        trial = f"{current} {token}".strip()
        if draw.textlength(trial, font=font) <= max_width:
            current = trial
        else:
            if current:
                lines.append(current)
            current = token
    if current:
        lines.append(current)
    if len(lines) > 2:
        lines = lines[:2]
        last = lines[-1]
        while last and draw.textlength(last + "…", font=font) > max_width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines or [""]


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
    label_font = _font(15)
    for uid, cx, top, _gen, role, label in placements:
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
        # relationship label under the name, smaller and muted
        if label:
            tw = draw.textlength(label, font=label_font)
            draw.text((cx - tw / 2, y0 + 178), label, font=label_font, fill=(87, 80, 75))
    out = io.BytesIO()
    img.save(out, format="PNG", optimize=True)
    return out.getvalue()
