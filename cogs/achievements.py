"""Achievements: permanent milestones that pay out once when earned."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.progress import check_achievements, stat_value

CODE = CONFIG["currency_code"]


class Achievements(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="achievements", description="View your achievements and progress toward the rest")
    async def achievements(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        if member.id == interaction.user.id:
            check_achievements(interaction.guild_id, member.id)  # viewing can unlock
        user = db.get_user(interaction.guild_id, member.id)
        unlocked = db.get_unlocked(interaction.guild_id, member.id)
        embed = discord.Embed(
            title=f"🏆 {member.display_name}'s achievements — {len(unlocked)}/{len(CONFIG['achievements'])}",
            color=discord.Color.gold())
        for ach in CONFIG["achievements"]:
            if ach["id"] in unlocked:
                embed.add_field(name=f"{ach['icon']} {ach['name']} ✅",
                                value=f"{ach['description']} • +{ach['reward']:,} {CODE}", inline=True)
            else:
                now = min(stat_value(user, ach["stat"]), ach["target"])
                embed.add_field(name=f"{ach['icon']} {ach['name']}",
                                value=f"{ach['description']} • {now:,}/{ach['target']:,}", inline=True)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Achievements(bot))
