"""Daily missions: three rotating objectives a day, rewards auto-credit
the moment the target is hit (progress advances inside the economy,
gambling and chat cogs via core.progress.bump_missions)."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.progress import daily_missions, today

CODE = CONFIG["currency_code"]


def bar(progress: int, target: int, width: int = 10) -> str:
    filled = min(width, int(width * progress / max(1, target)))
    return "▰" * filled + "▱" * (width - filled)


class Missions(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def missions_embed(self, guild_id: int, user_id: int) -> discord.Embed:
        """Today's mission board, shared by /missions and the prefix command."""
        day = today()
        rows = db.get_mission_rows(guild_id, user_id, day)
        embed = discord.Embed(title=f"🗺️ Today's missions ({day})", color=discord.Color.blurple(),
                              description="Rewards land automatically the moment you finish one.")
        for mission in daily_missions(day):
            row = rows.get(mission["id"])
            progress = row["progress"] if row else 0
            done = bool(row["done"]) if row else False
            state = "✅ Done" if done else f"{bar(progress, mission['target'])} {min(progress, mission['target'])}/{mission['target']}"
            embed.add_field(name=f"{mission['name']} — +{mission['reward']:,} {CODE}",
                            value=f"{mission['description']}\n{state}", inline=False)
        return embed

    @app_commands.command(name="missions", description="See today's three missions and your progress")
    async def missions(self, interaction: discord.Interaction):
        await interaction.response.send_message(embed=self.missions_embed(interaction.guild_id, interaction.user.id))


async def setup(bot: commands.Bot):
    await bot.add_cog(Missions(bot))
