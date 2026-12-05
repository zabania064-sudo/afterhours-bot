"""The After Hours house style — every output in a box.

One embed factory for the whole bot: moonlight-violet accent (the
server's night identity), semantic colors ONLY for success / error /
warning states, the 🌙 footer on everything, titles as "emoji Title",
and stat blocks as aligned inline fields with thousands separators.
Gen Z social-server polish: short lines, emoji doing the talking,
numbers always grouped (1,500 not 1500).
"""
import discord

from core.config import CONFIG

ACCENT = discord.Color(0xA78BFA)    # moonlight violet — the signature
SUCCESS = discord.Color(0x57F287)
ERROR = discord.Color(0xED4245)
WARNING = discord.Color(0xFEE75C)
FOOTER_TEXT = "🌙 After Hours"

_EMOJI = CONFIG["currency_emoji"]
_CODE = CONFIG["currency_code"]


def money(amount: int) -> str:
    """The one way money is written anywhere in the bot."""
    return f"{_EMOJI} **{amount:,}** {_CODE}"


def embed(title: str | None = None, description: str | None = None,
          color: discord.Color = ACCENT) -> discord.Embed:
    """A house-style embed: accent color + the standard footer."""
    e = discord.Embed(title=title, description=description, color=color)
    e.set_footer(text=FOOTER_TEXT)
    return e


def stats(e: discord.Embed, pairs, inline: bool = True) -> discord.Embed:
    """Add a block of (name, value) stat fields with one alignment."""
    for name, value in pairs:
        e.add_field(name=name, value=value, inline=inline)
    return e


def result(text: str, refused: bool = False) -> discord.Embed:
    """Wrap a plain-text command result in the box: accent for a normal
    result, error red for a refusal."""
    return embed(description=text, color=ERROR if refused else ACCENT)
