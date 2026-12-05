"""Leaderboards (Phase 3). Lives in its own cog so it stays switched off
until the phase is approved, even though it reads Phase 1 data."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG

CFG = CONFIG


CATEGORY_NAMES = {
    "richest": "Richest (wallet + bank)",
    "level": "Highest level",
    "total_earned": "Top earners (lifetime)",
    "msg_count": "Most active (messages)",
    "total_won": "Biggest gambling winners",
    "rep": "Most reputation",
}


class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def leaderboard_embed(self, guild_id: int, value: str, name: str | None = None) -> discord.Embed:
        """One leaderboard board, shared by /leaderboard and the prefix
        command. `value` is a category value; `name` its display label
        (defaults to the slash choice name)."""
        name = name or CATEGORY_NAMES.get(value, value)
        if value == "richest":
            rows = db.leaderboard(guild_id, "wallet", 25)
            rows = sorted(rows, key=lambda r: r["wallet"] + r["bank"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['wallet'] + r['bank']:,}** {CFG['currency_code']}"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Richest members"
        elif value == "msg_count":
            conn_rows = db.leaderboard(guild_id, "xp", 25)
            rows = sorted(conn_rows, key=lambda r: r["msg_count"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['msg_count']:,}** messages"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Most active members"
        else:
            rows = db.leaderboard(guild_id, value, 10)
            unit = CFG["currency_code"] if value in {"total_earned", "total_won"} else ""
            lines = [f"{i}. <@{r['user_id']}> — **{r[value]:,}** {unit}".rstrip()
                     for i, r in enumerate(rows, 1)]
            title = f"🏆 Leaderboard: {name}"
        return discord.Embed(title=title, description="\n".join(lines) or "No data yet.", color=discord.Color.gold())

    @app_commands.command(name="leaderboard", description="Server leaderboards")
    @app_commands.choices(category=[
        app_commands.Choice(name="Richest (wallet + bank)", value="richest"),
        app_commands.Choice(name="Highest level", value="level"),
        app_commands.Choice(name="Top earners (lifetime)", value="total_earned"),
        app_commands.Choice(name="Most active (messages)", value="msg_count"),
        app_commands.Choice(name="Biggest gambling winners", value="total_won"),
        app_commands.Choice(name="Most reputation", value="rep"),
    ])
    async def leaderboard(self, interaction: discord.Interaction, category: app_commands.Choice[str]):
        embed = self.leaderboard_embed(interaction.guild_id, category.value, category.name)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leaderboard(bot))
