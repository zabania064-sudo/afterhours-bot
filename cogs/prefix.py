"""Prefix commands: "ahc cf 200" typed in chat runs a coinflip — no
slash menu (Theo's request, 2026-12-05). They sit ALONGSIDE the slash
commands and call the same shared helpers on the economy / gambling /
gathering cogs, so every number, cooldown and payout stays
single-sourced. Parsing lives in core/prefix.py.

Rules of the layer:
- Guild messages only, bots ignored. Bare "ahc" and unknown commands
  get NO reply — the layer never spams chat.
- Bad arguments get one short error reply, in the slash style.
- A command whose phase is switched off stays silent: dispatch checks
  the target cog is actually loaded.
- Prefix invocations earn no chat XP (the levels cog skips them).
"""
import asyncio
from pathlib import Path

import discord
from discord.ext import commands

from core.config import CONFIG
from core.prefix import canonical, parse

CODE = CONFIG["currency_code"]
ASSETS = Path(__file__).resolve().parent.parent / "assets"

SIDES = {"heads": "heads", "h": "heads", "tails": "tails", "t": "tails"}
ROULETTE_PICKS = {"red", "black", "even", "odd"}


def parse_bet(args: list[str], usage: str) -> tuple[int | None, str | None]:
    """(bet, error) — exactly one of them is None."""
    if not args:
        return None, f"Give a bet amount — {usage}"
    try:
        return int(args[0]), None
    except ValueError:
        return None, f"That bet isn't a number — {usage}"


class Prefix(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _error(self, message: discord.Message, text: str):
        await message.reply(text, mention_author=False)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        parsed = parse(message.content)
        if parsed is None:
            return
        word, args = parsed
        name = canonical(word)
        if name is None:
            return  # unknown command: silence, never spam
        await getattr(self, f"cmd_{name}")(message, args)

    # ---- gambling (phase 3) ----

    async def cmd_cf(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc cf <bet> [heads|tails]`")
        if err:
            return await self._error(message, err)
        side = "heads"
        if len(args) > 1:
            side = SIDES.get(args[1].lower())
            if side is None:
                return await self._error(message, "Pick a side: `heads` or `tails` — `ahc cf 200 tails`.")
        err, bet, result, text = gambling.flip_coin(message.guild.id, message.author.id, side, bet)
        if err:
            return await self._error(message, err)
        flip_embed = discord.Embed(
            title="🪙 Flipping...",
            description=f"{message.author.mention} called **{side}** for **{bet:,}** {CODE}...",
            color=discord.Color.gold())
        flip_file = discord.File(ASSETS / "coin_flip.gif", filename="coin_flip.gif")
        flip_embed.set_image(url="attachment://coin_flip.gif")
        sent = await message.reply(embed=flip_embed, file=flip_file, mention_author=False)
        await asyncio.sleep(1.4)
        result_embed = discord.Embed(title="🪙 Coinflip", description=text, color=discord.Color.gold())
        result_file = discord.File(ASSETS / f"coin_{result}.png", filename=f"coin_{result}.png")
        result_embed.set_image(url=f"attachment://coin_{result}.png")
        await sent.edit(embed=result_embed, attachments=[result_file])

    async def cmd_bj(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc bj <bet>`")
        if err:
            return await self._error(message, err)
        err, bet, view, text = gambling.start_blackjack(message.guild.id, message.author.id, bet)
        if err:
            return await self._error(message, err)
        if text is not None:
            await message.reply(text, mention_author=False)
            return
        sent = await message.reply(view.table_text(reveal=False), view=view, mention_author=False)
        view.message = sent

    async def cmd_roulette(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        usage = "`ahc roulette <bet> <red|black|even|odd|0-36>`"
        bet, err = parse_bet(args, usage)
        if err:
            return await self._error(message, err)
        if len(args) < 2:
            return await self._error(message, f"What are you betting on? {usage}")
        raw = args[1].lower()
        number = None
        if raw in ROULETTE_PICKS:
            pick = raw
        elif raw == "number" and len(args) > 2 and args[2].lstrip("-").isdigit():
            pick, number = "number", int(args[2])
        elif raw.lstrip("-").isdigit():
            pick, number = "number", int(raw)
        else:
            return await self._error(message, "Pick red, black, even, odd, or a number 0–36 — `ahc roulette 200 red`.")
        err, bet, text = gambling.spin_roulette(message.guild.id, message.author.id, bet, pick, number)
        if err:
            return await self._error(message, err)
        await message.reply(text, mention_author=False)

    # ---- economy (phase 1) ----

    async def cmd_bal(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        await message.reply(embed=economy.balance_embed(message.guild.id, target), mention_author=False)

    async def cmd_daily(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, _ = economy.claim_daily(message.guild.id, message.author.id)
        await message.reply(text, mention_author=False)

    async def cmd_weekly(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, _ = economy.claim_weekly(message.guild.id, message.author.id)
        await message.reply(text, mention_author=False)

    async def cmd_work(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, _ = economy.do_work(message.guild.id, message.author.id)
        await message.reply(text, mention_author=False)

    # ---- gathering + inventory (phase 4) ----

    async def cmd_fish(self, message: discord.Message, args: list[str]):
        fishing = self.bot.get_cog("Fishing")
        if fishing is None:
            return
        text, _ = fishing.do_fish(message.guild.id, message.author.id)
        await message.reply(text, mention_author=False)

    async def cmd_mining(self, message: discord.Message, args: list[str]):
        mining = self.bot.get_cog("Mining")
        if mining is None:
            return
        text, _ = mining.do_mining(message.guild.id, message.author.id)
        await message.reply(text, mention_author=False)

    async def cmd_inv(self, message: discord.Message, args: list[str]):
        inventory = self.bot.get_cog("Inventory")
        if inventory is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        await message.reply(embed=inventory.inventory_embed(message.guild.id, target), mention_author=False)


async def setup(bot: commands.Bot):
    await bot.add_cog(Prefix(bot))
