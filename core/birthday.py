"""One-time birthday greeting (Grimm, 2026-12-12).

Rie-rie (reirey.milkers) turns 18 on 2026-12-13 Asia/Manila. Ephemeral
messages only exist as interaction replies, so the greeting rides her
first slash-command interaction that day: after the command's own reply
lands, a followup goes out ephemeral (only she sees it) with her ping.
Delivered once, then never again; expires after Dec 13 Manila.
"""
import asyncio
import datetime
import os
from zoneinfo import ZoneInfo

import discord

USER_ID = 1265334321456353443
BIRTHDAY = datetime.date(2026, 12, 13)
MESSAGE = "Happy Birthday Rie-rie i wish you best and for your growth"
GIF_URL = "https://tenor.com/view/anime-dua-lipa-happy-birthday-gif-25008111"
MARKER = os.path.join(os.path.dirname(__file__), "..", "data",
                      "birthday-rie-2026.done")
_scheduled = False


def _due(now=None):
    now = now or datetime.datetime.now(ZoneInfo("Asia/Manila"))
    return now.date() == BIRTHDAY and not os.path.exists(MARKER)


async def _deliver(interaction):
    global _scheduled
    try:
        # Wait for the command's own reply; followup needs it first.
        for _ in range(120):
            if interaction.response.is_done():
                break
            await asyncio.sleep(0.5)
        else:
            return
        await interaction.followup.send(
            content=f"<@{USER_ID}> {MESSAGE}\n{GIF_URL}",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=True, roles=False))
        os.makedirs(os.path.dirname(MARKER), exist_ok=True)
        with open(MARKER, "w") as f:
            f.write(datetime.datetime.now(ZoneInfo("Asia/Manila")).isoformat())
        print("birthday greeting delivered to Rie-rie", flush=True)
    except Exception as exc:
        print(f"birthday greeting failed: {exc!r}", flush=True)
    finally:
        _scheduled = False


def maybe_greet(interaction):
    """Call from on_interaction. No-op unless it's her, on the day,
    on a slash command, and not yet delivered."""
    global _scheduled
    if _scheduled or interaction.user.id != USER_ID:
        return
    if interaction.type is not discord.InteractionType.application_command:
        return
    if not _due():
        return
    _scheduled = True
    asyncio.create_task(_deliver(interaction))
