"""Translator (Theo's request, Grimm's double-stack call 2026-12-21).

- /translate text [to] — translate typed text, default target English.
- Right-click a message -> Apps -> Translate — translates it to English,
  reply is ephemeral so only the clicker sees it.

Engines live in core/translate.py: Google free endpoint primary, MyMemory
human-memory fallback, cache in front, circuit breaker behind. No keys.
"""
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import translate as engine
from core import ui

LANGS = [
    app_commands.Choice(name="English", value="en"),
    app_commands.Choice(name="Tagalog", value="tl"),
    app_commands.Choice(name="Japanese", value="ja"),
    app_commands.Choice(name="Korean", value="ko"),
    app_commands.Choice(name="Spanish", value="es"),
    app_commands.Choice(name="Indonesian", value="id"),
    app_commands.Choice(name="Chinese (Simplified)", value="zh-CN"),
]
LANG_NAMES = {c.value: c.name for c in LANGS}
# Prefix targets: codes AND whole words both work (Grimm 2026-12-21):
# `ahc translate ja`, `ahc tr japanese`, `ahc translate tagalog`.
LANG_ALIASES = {**{c.value.lower(): c.value for c in LANGS},
                "english": "en", "tagalog": "tl", "japanese": "ja",
                "korean": "ko", "spanish": "es", "indonesian": "id",
                "chinese": "zh-CN", "zh": "zh-CN", "jp": "ja", "kr": "ko"}


COOLDOWN_SECONDS = 20.0  # per member, all entry points (10s 2026-12-21, stricter 20s 2027-01-02 so AI fallback APIs are not throttled)


class Translate(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_use: dict[int, float] = {}
        self.ctx_menu = app_commands.ContextMenu(
            name="Translate", callback=self.translate_message)
        bot.tree.add_command(self.ctx_menu)

    def _cooldown_left(self, user_id: int, text: str, target: str) -> float:
        """Seconds left on the member cooldown. Cache hits are exempt:
        they cost no engine call, so there is nothing to throttle."""
        if engine.cached(text, target) is not None:
            return 0.0
        now = time.monotonic()
        left = COOLDOWN_SECONDS - (now - self._last_use.get(user_id, 0.0))
        if left > 0:
            return left
        self._last_use[user_id] = now
        return 0.0

    async def cog_unload(self):
        self.bot.tree.remove_command(self.ctx_menu.name, type=self.ctx_menu.type)

    async def _run(self, interaction: discord.Interaction, text: str, target: str):
        left = self._cooldown_left(interaction.user.id, text, target)
        if left > 0:
            await interaction.response.send_message(
                f"Slow down a bit, try again in {left:.0f}s.", ephemeral=True)
            return
        await interaction.response.defer(ephemeral=True)
        result = await engine.translate(text, target)
        if result is None:
            await interaction.followup.send(
                embed=ui.result("Translation engines are both down right now. "
                                "Try again in a few minutes.", refused=True),
                ephemeral=True)
            return
        out, detected, via = result
        embed = ui.embed(title="🌐 Translation", description=out)
        await interaction.followup.send(
            embed=embed, ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none())

    @app_commands.command(name="translate",
                          description="Translate text (auto-detects the language)")
    @app_commands.describe(text="Text to translate (500 chars max)",
                           to="Target language (default English)")
    @app_commands.choices(to=LANGS)
    async def translate_cmd(self, interaction: discord.Interaction,
                            text: str | None = None,
                            to: app_commands.Choice[str] | None = None):
        if not text:
            await interaction.response.send_message(
                "Give me text to translate, or right-click a message -> "
                "Apps -> Translate. You can also reply to a message with "
                "`ahc translate`.", ephemeral=True)
            return
        await self._run(interaction, text, to.value if to else "en")

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """Reply-to-translate: reply to any message with `ahc translate`
        (optional target code, e.g. `ahc translate ja`) and the bot
        translates the replied-to message in-channel."""
        if message.author.bot or not message.reference:
            return
        parts = message.content.strip().lower().split()
        if len(parts) < 2 or parts[0] != "ahc" or parts[1] not in ("translate", "tr"):
            return
        target = LANG_ALIASES.get(parts[2], "en") if len(parts) > 2 else "en"
        ref = message.reference.resolved
        if ref is None or not hasattr(ref, "content"):
            try:
                ref = await message.channel.fetch_message(message.reference.message_id)
            except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                return
        if not ref.content.strip():
            return
        left = self._cooldown_left(message.author.id, ref.content, target)
        if left > 0:
            await message.reply(
                f"Slow down a bit, try again in {left:.0f}s.",
                allowed_mentions=discord.AllowedMentions.none())
            return
        result = await engine.translate(ref.content, target)
        if result is None:
            await message.reply("Translation engines are both down right now.",
                                allowed_mentions=discord.AllowedMentions.none())
            return
        out, detected, via = result
        embed = ui.embed(title="🌐 Translation", description=out)
        await message.reply(embed=embed,
                            allowed_mentions=discord.AllowedMentions.none())

    async def translate_message(self, interaction: discord.Interaction,
                                message: discord.Message):
        if not message.content.strip():
            await interaction.response.send_message(
                "That message has no text to translate.", ephemeral=True)
            return
        await self._run(interaction, message.content, "en")

    async def cog_app_command_error(self, interaction: discord.Interaction,
                                    error: app_commands.AppCommandError):
        if isinstance(error, app_commands.CommandOnCooldown):
            msg = f"Slow down a bit, try again in {error.retry_after:.0f}s."
            if interaction.response.is_done():
                await interaction.followup.send(msg, ephemeral=True)
            else:
                await interaction.response.send_message(msg, ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Translate(bot))
