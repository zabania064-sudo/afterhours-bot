"""One-time birthday greeting (Grimm, 2026-12-12).

Rie-rie (reirey.milkers) turns 18 on 2026-12-13. Fires 07:00 Asia/Manila.
Ephemeral messages only exist as interaction replies and cannot be
scheduled, so the 7am delivery is a DM (private to her, ping included).
Backup: if the DM has not landed, her first slash-command interaction
after 7am that day gets the greeting as an ephemeral followup instead.
One shared marker = delivered once total, never again; dead after Dec 13.
"""
import asyncio
import datetime
import os
from zoneinfo import ZoneInfo

import discord

USER_ID = 1265334321456353443
TZ = ZoneInfo("Asia/Manila")
FIRE_AT = datetime.datetime(2026, 12, 13, 7, 0, tzinfo=TZ)
EXPIRES = datetime.datetime(2026, 12, 14, 0, 0, tzinfo=TZ)
MESSAGE = "Happy Birthday Rie-rie i wish you best and for your growth"
GIF_URL = "https://tenor.com/view/anime-dua-lipa-happy-birthday-gif-25008111"
MARKER = os.path.join(os.path.dirname(__file__), "..", "data",
                      "birthday-rie-2026.done")
_scheduled = False
_task = None


def _due(now=None):
    now = now or datetime.datetime.now(TZ)
    return FIRE_AT <= now < EXPIRES and not os.path.exists(MARKER)


def _mark():
    os.makedirs(os.path.dirname(MARKER), exist_ok=True)
    with open(MARKER, "w") as f:
        f.write(datetime.datetime.now(TZ).isoformat())


def _content():
    return f"<@{USER_ID}> {MESSAGE}\n{GIF_URL}"


async def _send_dm(bot):
    user = bot.get_user(USER_ID) or await bot.fetch_user(USER_ID)
    await user.send(content=_content(),
                    allowed_mentions=discord.AllowedMentions(
                        everyone=False, users=True, roles=False))
    _mark()
    print("birthday greeting DM delivered to Rie-rie", flush=True)


async def _scheduler(bot):
    """Wait until 07:00 Manila Dec 13, then DM. Retries until expiry;
    the ephemeral backup covers a closed-DM failure."""
    while True:
        now = datetime.datetime.now(TZ)
        if now >= EXPIRES or os.path.exists(MARKER):
            return
        if now >= FIRE_AT:
            try:
                await _send_dm(bot)
                return
            except Exception as exc:
                print(f"birthday DM failed, will retry: {exc!r}", flush=True)
                await asyncio.sleep(300)
        else:
            await asyncio.sleep(min(60, (FIRE_AT - now).total_seconds()))


def start(bot):
    global _task
    if _task is None and datetime.datetime.now(TZ) < EXPIRES \
            and not os.path.exists(MARKER):
        _task = asyncio.create_task(_scheduler(bot))


async def _deliver_ephemeral(interaction):
    global _scheduled
    try:
        if os.path.exists(MARKER):
            return
        for _ in range(120):
            if interaction.response.is_done():
                break
            await asyncio.sleep(0.5)
        else:
            return
        if os.path.exists(MARKER):
            return
        await interaction.followup.send(
            content=_content(), ephemeral=True,
            allowed_mentions=discord.AllowedMentions(
                everyone=False, users=True, roles=False))
        _mark()
        print("birthday greeting ephemeral delivered to Rie-rie", flush=True)
    except Exception as exc:
        print(f"birthday ephemeral failed: {exc!r}", flush=True)
    finally:
        _scheduled = False


def maybe_greet(interaction):
    global _scheduled
    if _scheduled or interaction.user.id != USER_ID:
        return
    if interaction.type is not discord.InteractionType.application_command:
        return
    if not _due():
        return
    _scheduled = True
    asyncio.create_task(_deliver_ephemeral(interaction))
