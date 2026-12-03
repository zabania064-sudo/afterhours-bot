"""Leaderboards (Phase 3). Lives in its own cog so it stays switched off
until the phase is approved, even though it reads Phase 1 data."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG

CFG = CONFIG


class Leaderboard(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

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
        if category.value == "richest":
            rows = db.leaderboard(interaction.guild_id, "wallet", 25)
            rows = sorted(rows, key=lambda r: r["wallet"] + r["bank"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['wallet'] + r['bank']:,}** {CFG['currency_code']}"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Richest members"
        elif category.value == "msg_count":
            conn_rows = db.leaderboard(interaction.guild_id, "xp", 25)
            rows = sorted(conn_rows, key=lambda r: r["msg_count"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['msg_count']:,}** messages"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Most active members"
        else:
            rows = db.leaderboard(interaction.guild_id, category.value, 10)
            unit = CFG["currency_code"] if category.value in {"total_earned", "total_won"} else ""
            lines = [f"{i}. <@{r['user_id']}> — **{r[category.value]:,}** {unit}".rstrip()
                     for i, r in enumerate(rows, 1)]
            title = f"🏆 Leaderboard: {category.name}"
        embed = discord.Embed(title=title, description="\n".join(lines) or "No data yet.", color=discord.Color.gold())
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leaderboard(bot))
