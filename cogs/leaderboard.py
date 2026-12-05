"""Leaderboards (Phase 3). Lives in its own cog so it stays switched off
until the phase is approved, even though it reads Phase 1 data."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db, ui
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

    def leaderboard_embed(self, guild_id: int, value: str, name: str | None = None,
                          guild=None) -> discord.Embed:
        """One leaderboard board, shared by /leaderboard and the prefix
        command. `value` is a category value; `name` its display label
        (defaults to the slash choice name). Podium treatment: the top
        three get medals and bold, and when `guild` is passed the #1
        member's avatar becomes the embed thumbnail."""
        name = name or CATEGORY_NAMES.get(value, value)
        if value == "richest":
            rows = db.leaderboard_net_worth(guild_id, 10)
            values = [f"**{r['wallet'] + r['bank']:,}** {CFG['currency_code']}" for r in rows]
            title = "🏆 Richest members"
        elif value == "msg_count":
            rows = db.leaderboard(guild_id, "msg_count", 10)
            values = [f"**{r['msg_count']:,}** messages" for r in rows]
            title = "🏆 Most active members"
        else:
            rows = db.leaderboard(guild_id, value, 10)
            unit = CFG["currency_code"] if value in {"total_earned", "total_won"} else ""
            values = [f"**{r[value]:,}** {unit}".rstrip() for r in rows]
            title = f"🏆 Leaderboard: {name}"
        medals = {1: "🥇", 2: "🥈", 3: "🥉"}
        lines = []
        for i, (r, v) in enumerate(zip(rows, values), 1):
            if i in medals:
                lines.append(f"{medals[i]} <@{r['user_id']}> — {v}")
            else:
                lines.append(f"{i}. <@{r['user_id']}> — {v}")
        embed = ui.embed(title=title, description="\n".join(lines) or "No data yet.")
        if guild is not None and rows:
            top = guild.get_member(rows[0]["user_id"])
            if top is not None:
                embed.set_thumbnail(url=top.display_avatar.url)
        return embed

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
        embed = self.leaderboard_embed(interaction.guild_id, category.value, category.name,
                                        guild=interaction.guild)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Leaderboard(bot))
