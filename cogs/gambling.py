"""Gambling suite. Bets come out of the wallet only — bank money is safe."""
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.settings import cfg_for

CODE = CONFIG["currency_code"]

SLOT_SYMBOLS = ["🍋", "🍒", "🔔", "⭐", "🌙", "💎"]
SLOT_PAYOUTS = {"💎": 10, "🌙": 8, "⭐": 5, "🔔": 4, "🍒": 3, "🍋": 2}  # 3 of a kind, x bet


class Gambling(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_bet: dict[int, float] = {}

    def _place_bet(self, interaction: discord.Interaction, bet: int) -> str | None:
        """Validates and deducts a bet. Returns an error message, or None on success."""
        limits = cfg_for(interaction.guild_id)["gambling"]
        if bet < limits["min_bet"]:
            return f"Minimum bet is **{limits['min_bet']:,}** {CODE}."
        if bet > limits["max_bet"]:
            return f"Maximum bet is **{limits['max_bet']:,}** {CODE}."
        now = time.time()
        if now - self._last_bet.get(interaction.user.id, 0) < limits["cooldown_seconds"]:
            return "Slow down — wait a few seconds between bets."
        user = db.get_user(interaction.guild_id, interaction.user.id)
        if bet > user["wallet"]:
            return "Not enough in your wallet (bank money can't be gambled — withdraw first)."
        self._last_bet[interaction.user.id] = now
        db.add_wallet(interaction.guild_id, interaction.user.id, -bet)
        db.update(interaction.guild_id, interaction.user.id,
                  total_gambled=user["total_gambled"] + bet)
        return None

    def _payout(self, interaction: discord.Interaction, amount: int) -> None:
        if amount <= 0:
            return
        user = db.get_user(interaction.guild_id, interaction.user.id)
        db.add_wallet(interaction.guild_id, interaction.user.id, amount)
        db.update(interaction.guild_id, interaction.user.id,
                  total_won=user["total_won"] + amount)

    async def _reject(self, interaction: discord.Interaction, error: str):
        await interaction.response.send_message(error, ephemeral=True)

    @app_commands.command(name="coinflip", description="Bet on heads or tails — win double")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Heads", value="heads"),
        app_commands.Choice(name="Tails", value="tails"),
    ])
    async def coinflip(self, interaction: discord.Interaction, choice: app_commands.Choice[str], bet: int):
        if err := self._place_bet(interaction, bet):
            return await self._reject(interaction, err)
        result = random.choice(["heads", "tails"])
        if result == choice.value:
            self._payout(interaction, bet * 2)
            await interaction.response.send_message(
                f"🪙 The coin landed on **{result}** — you won **{bet * 2:,}** {CODE}!")
        else:
            await interaction.response.send_message(
                f"🪙 The coin landed on **{result}**. You lost **{bet:,}** {CODE}.")

    @app_commands.command(name="slots", description="Spin the slot machine")
    async def slots(self, interaction: discord.Interaction, bet: int):
        if err := self._place_bet(interaction, bet):
            return await self._reject(interaction, err)
        reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
        display = " | ".join(reels)
        if reels[0] == reels[1] == reels[2]:
            win = bet * SLOT_PAYOUTS[reels[0]]
            self._payout(interaction, win)
            msg = f"🎰 {display}\n**JACKPOT!** Three {reels[0]} — you won **{win:,}** {CODE}!"
        elif reels[0] == reels[1] or reels[1] == reels[2] or reels[0] == reels[2]:
            win = int(bet * 1.2)
            self._payout(interaction, win)
            msg = f"🎰 {display}\nA pair! You won **{win:,}** {CODE}."
        else:
            msg = f"🎰 {display}\nNo match. You lost **{bet:,}** {CODE}."
        await interaction.response.send_message(msg)

    @app_commands.command(name="dice", description="Roll a die against the house — higher roll wins double")
    async def dice(self, interaction: discord.Interaction, bet: int):
        if err := self._place_bet(interaction, bet):
            return await self._reject(interaction, err)
        mine, house = random.randint(1, 6), random.randint(1, 6)
        if mine > house:
            self._payout(interaction, bet * 2)
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}** — you won **{bet * 2:,}** {CODE}!"
        elif mine == house:
            self._payout(interaction, bet)
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}** — tie, bet refunded."
        else:
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}**. You lost **{bet:,}** {CODE}."
        await interaction.response.send_message(msg)

    @app_commands.command(name="highlow", description="A number is drawn (1-100). Guess if the next is higher or lower")
    @app_commands.choices(guess=[
        app_commands.Choice(name="Higher", value="higher"),
        app_commands.Choice(name="Lower", value="lower"),
    ])
    async def highlow(self, interaction: discord.Interaction, guess: app_commands.Choice[str], bet: int):
        if err := self._place_bet(interaction, bet):
            return await self._reject(interaction, err)
        first = random.randint(1, 100)
        second = random.randint(1, 100)
        while second == first:
            second = random.randint(1, 100)
        correct = (second > first) == (guess.value == "higher")
        if correct:
            win = int(bet * 1.9)
            self._payout(interaction, win)
            msg = (f"🔢 First number: **{first}** → next: **{second}**. "
                   f"You guessed right — won **{win:,}** {CODE}!")
        else:
            msg = (f"🔢 First number: **{first}** → next: **{second}**. "
                   f"Wrong call — lost **{bet:,}** {CODE}.")
        await interaction.response.send_message(msg)


async def setup(bot: commands.Bot):
    await bot.add_cog(Gambling(bot))
