"""Phase 5 interact commands: 29 config-driven social actions
(/kiss, /hug, /slap, /dance, ...) with a random anime GIF each and a
running counter per (actor, target, action).

GIF sources live in config.json's interact section: nekos.best for
nearly every action; bully still points at waifu.pics with a nekos
baka fallback (waifu.pics died on 2026-12-06 and took bonk with it —
bonk moved to nekos outright, which has the endpoint). iloveu borrows
the kiss pool. A spec's optional fallback is tried whenever its
primary source returns nothing. choke has no pool on either service,
so its spec is source "static": a small hand-picked list of GIF URLs
the fetcher picks from directly. A dead GIF service is a clean
refusal, never a crash, and the same GIF never repeats twice in a row
for one action in one guild.
"""
import random

import discord
from discord import app_commands
from discord.ext import commands

from core import db, http, ui
from core.config import CONFIG

ACTIONS = CONFIG["interact"]["actions"]
NEKOS_URL = "https://nekos.best/api/v2/"
WAIFU_URL = "https://api.waifu.pics/sfw/"


class Interact(commands.Cog):
    def __init__(self, bot):
        self.bot = bot
        self._last_gif: dict[tuple[int, str], str] = {}
        # One slash command per config action, registered dynamically:
        # discord.py picks up commands appended to __cog_app_commands__
        # during __init__, and a plain-closure callback is invoked as
        # callback(interaction, **params).
        for name, spec in ACTIONS.items():
            self.__cog_app_commands__.append(self._make_command(name, spec))

    # ---------- slash registration ----------

    def _solo_callback(self, name: str):
        async def callback(interaction: discord.Interaction):
            await self._slash(interaction, name, None)
        return callback

    def _targeted_callback(self, name: str):
        async def callback(interaction: discord.Interaction, target: discord.Member):
            await self._slash(interaction, name, target)
        return callback

    def _make_command(self, name: str, spec: dict) -> app_commands.Command:
        emoji = spec.get("emoji", "💞")
        if spec.get("solo"):
            return app_commands.Command(name=name, description=f"{emoji} {name.capitalize()} (solo)",
                                        callback=self._solo_callback(name))
        return app_commands.Command(name=name, description=f"{emoji} {name.capitalize()} someone",
                                    callback=self._targeted_callback(name))

    async def _slash(self, interaction: discord.Interaction, action: str, target):
        embed, error = await self.do_interact(interaction.guild_id, interaction.user, target, action)
        if error is not None:
            await interaction.response.send_message(embed=ui.result(error, refused=True), ephemeral=True)
        else:
            await interaction.response.send_message(embed=embed)

    # ---------- GIF fetching ----------

    @staticmethod
    def extract_url(source: str, payload) -> str | None:
        try:
            if source == "waifu":
                url = payload["url"]
            else:
                url = payload["results"][0]["url"]
        except (KeyError, IndexError, TypeError):
            return None
        return url if isinstance(url, str) and url.startswith("http") else None

    async def _fetch_from(self, source: str, endpoint: str) -> str | None:
        base = WAIFU_URL if source == "waifu" else NEKOS_URL
        payload = await http.fetch_json(base + endpoint, timeout=6)
        if payload is None:
            return None
        return self.extract_url(source, payload)

    async def _fetch_gif(self, action: str, spec: dict,
                         avoid: str | None = None) -> str | None:
        if spec["source"] == "static":
            urls = spec.get("urls") or []
            if avoid is not None and len(urls) > 1:
                fresh = [u for u in urls if u != avoid]
                if fresh:
                    urls = fresh
            return random.choice(urls) if urls else None
        url = await self._fetch_from(spec["source"], spec["endpoint"])
        if url is None and spec.get("fallback"):
            fallback = spec["fallback"]
            url = await self._fetch_from(fallback["source"], fallback["endpoint"])
        return url

    # ---------- the engine (slash + prefix) ----------

    async def do_interact(self, guild_id: int, actor, target, action: str):
        """Run one interact action. Returns (embed, None) on success or
        (None, refusal_text). actor/target only need .id, .display_name,
        .mention and .bot."""
        spec = ACTIONS.get(action)
        if spec is None:
            return None, f"Unknown action `{action}`."
        solo = bool(spec.get("solo"))
        if not solo:
            if target is None:
                return None, f"Mention someone to {action} — `/​{action} @member` or `ahc {action} @member`."
            if target.id == actor.id:
                return None, f"You can't {action} yourself."
            if getattr(target, "bot", False):
                return None, "Bots don't react much — pick a person."
        url = await self._fetch_gif(
            action, spec, avoid=self._last_gif.get((guild_id, action)))
        if url is not None and url == self._last_gif.get((guild_id, action)):
            again = await self._fetch_gif(action, spec)
            if again is not None:
                url = again
        if url is None:
            return None, "🎞️ The GIF service hiccuped — try again in a sec."
        self._last_gif[(guild_id, action)] = url
        emoji = spec.get("emoji", "💞")
        if solo:
            count = db.bump_interact(guild_id, actor.id, actor.id, action)
            caption = (f"{emoji} {actor.mention} {spec['solo_text']}.\n"
                       f"*That's {count} time{'s' if count != 1 else ''} now.*")
        else:
            count = db.bump_interact(guild_id, actor.id, target.id, action)
            caption = (f"{emoji} {actor.mention} has {spec['verb']} {target.mention} "
                       f"**{count} time{'s' if count != 1 else ''}**!")
        embed = ui.embed(description=caption)
        embed.set_image(url=url)
        return embed, None


async def setup(bot):
    await bot.add_cog(Interact(bot))
