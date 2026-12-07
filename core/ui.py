"""The After Hours house style — every output in a box.

One embed factory for the whole bot: moonlight-violet accent (the
server's night identity), semantic colors ONLY for success / error /
warning states, the 🌙 footer on everything, titles as "emoji Title",
stat blocks as aligned inline fields with thousands separators, and
money as plain grouped numbers with the AHC suffix — the moon lives
in the footer and the branding, never as a bullet in front of every
amount. Gen Z social-server polish: a clear title line, short labeled
lines (label as the field name, value bold), requirements and costs
one item per line, a next-step or status line where the flow has one,
and no walls of plain text anywhere a member looks.
"""
import re
import unicodedata

import discord

from core.config import CONFIG

ACCENT = discord.Color(0xA78BFA)    # moonlight violet — the signature
SUCCESS = discord.Color(0x57F287)
ERROR = discord.Color(0xED4245)
WARNING = discord.Color(0xFEE75C)
FOOTER_TEXT = "🌙 ✦ After Hours ✦"

_CODE = CONFIG["currency_code"]


def money(amount: int) -> str:
    """The one way money is written anywhere in the bot: a bold grouped
    number with the AHC suffix, no glyph in front of it."""
    return f"**{amount:,}** {_CODE}"


def embed(title: str | None = None, description: str | None = None,
          color: discord.Color = ACCENT) -> discord.Embed:
    """A house-style embed: accent color + the standard footer."""
    e = discord.Embed(title=title, description=description, color=color)
    e.set_footer(text=FOOTER_TEXT)
    return e


def portrait(e: discord.Embed, member) -> discord.Embed:
    """Dress a member card with the member's avatar as the thumbnail —
    the single flourish that makes a plain result box feel finished.
    Guarded: test doubles and avatar-less members simply skip it."""
    avatar = getattr(member, "display_avatar", None)
    if avatar is not None and getattr(avatar, "url", None):
        e.set_thumbnail(url=avatar.url)
    return e


def stats(e: discord.Embed, pairs, inline: bool = True) -> discord.Embed:
    """Add a block of (name, value) stat fields with one alignment.
    Inline (the default) lays stats out in a 2-3 across grid so a stat
    block stays compact instead of stacking down the box."""
    for name, value in pairs:
        e.add_field(name=name, value=value, inline=inline)
    return e


def _char_width(ch: str) -> int:
    """Terminal columns one character occupies: combining marks ride
    on their base character (0), wide glyphs take two, the rest one.
    Monospace tables break when this is ignored — a display name
    stacked with combining marks is short in len() and long on
    screen, and the row explodes across lines on a phone."""
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


def display_width(s: str) -> int:
    """How many monospace columns `s` actually occupies."""
    return sum(_char_width(ch) for ch in str(s))


def _clip_display(s: str, width: int) -> str:
    """Clip to `width` display columns, the ellipsis inside the cut."""
    if display_width(s) <= width:
        return s
    if width < 1:
        return ""
    out, used = [], 0
    for ch in s:
        cw = _char_width(ch)
        if used + cw > width - 1:
            break
        out.append(ch)
        used += cw
    return "".join(out) + "…"


def clean_name(name, width: int) -> str:
    """A board-safe version of a display name: the decorative symbol
    soup, combining stacks and modifier-letter ornaments (ˣʰ and
    friends) come off — full letters, digits and basic punctuation
    stay — whitespace collapses, and the result is clipped to
    `width` display columns. A name like '˗ˏˋ ✘ komi ˣʰ ₊…' reads
    back as 'komi': the person survives, the table does too."""
    kept = []
    for ch in str(name):
        cat = unicodedata.category(ch)
        if (cat[0] in ("L", "N") and cat != "Lm") or cat == "Pd" or ch in " ._-":
            kept.append(ch)
    s = " ".join("".join(kept).split()).strip(" ._-")
    if not s:
        s = str(name).strip()
    return _clip_display(s, width)


def table(columns, rows, limit: int = 25, char_budget: int = 3500):
    """Render a fixed-width monospace table as a Discord code block —
    the staff-board format. `columns` is a list of (header, width) or
    (header, width, align) with align "l" (default) or "r"; `rows` is a
    list of value tuples in the same order. Values are flattened
    (newlines and backticks stripped) and cut with an ellipsis when
    they outgrow their column, so every row stays the same width.
    Widths are DISPLAY columns (wide glyphs count two, combining
    marks zero), so decorated names cannot break the alignment.
    At most `limit` rows are shown and the block never grows past
    `char_budget` characters. Returns (block, hidden): the code block
    text and the number of rows left out — the caller adds its own
    "+N more" line so nothing silently vanishes."""
    cols = []
    for col in columns:
        align = col[2] if len(col) > 2 else "l"
        cols.append((str(col[0]), int(col[1]), align))

    def fmt(value, width, align):
        s = str(value).replace("`", "'").replace("\n", " ").replace("\r", " ")
        s = _clip_display(s, width)
        pad = " " * max(0, width - display_width(s))
        return (pad + s) if align == "r" else (s + pad)

    body = "\n".join(["  ".join(fmt(h, w, a) for h, w, a in cols),
                      "  ".join("-" * w for _, w, _ in cols)])
    shown = 0
    for row in rows:
        if shown >= limit:
            break
        line = "  ".join(fmt(v, w, a) for v, (_, w, a) in zip(row, cols))
        if len(body) + len(line) + 1 + len("```\n") + len("\n```") > char_budget:
            break
        body += "\n" + line
        shown += 1
    return "```\n" + body + "\n```", len(rows) - shown


# The progress engines (core/progress.py) announce earnings as trailing
# text lines — "🏆 Achievement unlocked: **Name** (+250 AHC)" and the
# 🗺️ mission twin. In an embed those lines become structured fields:
# every unlock from ONE action batched into a single field, so an
# announcement is a designed box, never a plain-text footnote.
_ACH_LINE = re.compile(r"^🏆 Achievement unlocked: \*\*(.+)\*\* \(\+([0-9,]+) " + _CODE + r"\)$")
_MIS_LINE = re.compile(r"^🗺️ Mission complete: \*\*(.+)\*\* \(\+([0-9,]+) " + _CODE + r"\)$")


def reward_fields(newly=(), completed=()) -> list[tuple[str, str]]:
    """(name, value) field pairs for earned achievements / missions,
    one field per kind with every entry from the action batched in."""
    fields = []
    if newly:
        fields.append(("🏆 Achievements unlocked", "\n".join(
            f"**{a['name']}** (+{a['reward']:,} {_CODE})" for a in newly)))
    if completed:
        fields.append(("🗺️ Missions complete", "\n".join(
            f"**{m['name']}** (+{m['reward']:,} {_CODE})" for m in completed)))
    return fields


def split_rewards(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Split a helper result text into (body, reward fields): the 🏆/🗺️
    suffix lines progress.py appends are lifted out of the body and
    returned as batched embed fields. Lines that don't match the suffix
    formats stay in the body, untouched."""
    body, ach, mis = [], [], []
    for line in (text or "").split("\n"):
        m = _ACH_LINE.match(line)
        if m:
            ach.append({"name": m.group(1), "reward": int(m.group(2).replace(",", ""))})
            continue
        m = _MIS_LINE.match(line)
        if m:
            mis.append({"name": m.group(1), "reward": int(m.group(2).replace(",", ""))})
            continue
        body.append(line)
    while body and not body[0].strip():
        body.pop(0)
    while body and not body[-1].strip():
        body.pop()
    return "\n".join(body), reward_fields(ach, mis)


def result(text: str, refused: bool = False, title: str | None = None) -> discord.Embed:
    """A command result as a designed box: the headline text in the
    description, any 🏆/🗺️ reward lines lifted into batched fields,
    error red when the action was refused."""
    body, fields = split_rewards(text)
    e = embed(title=title, description=body or None,
              color=ERROR if refused else ACCENT)
    for name, value in fields:
        e.add_field(name=name, value=value, inline=False)
    return e


def rewards_embed(newly=(), completed=(), title: str = "🎉 Rewards earned") -> discord.Embed | None:
    """The standalone rewards announcement box for callers holding the
    earned lists directly (chat rewards, trade accepts): every unlock
    from one action batched into a single embed. None when the action
    earned nothing, so callers can skip sending entirely."""
    fields = reward_fields(newly, completed)
    if not fields:
        return None
    e = embed(title=title, color=SUCCESS)
    for name, value in fields:
        e.add_field(name=name, value=value, inline=False)
    return e
