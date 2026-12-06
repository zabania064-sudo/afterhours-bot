"""Achievements: permanent milestones that pay out once when earned."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db, ui
from core.config import CONFIG
from core.progress import check_achievements, stat_value
from core.settings import cfg_for

CODE = CONFIG["currency_code"]


class Achievements(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def achievements_embed(self, guild_id: int, member, viewer_id: int) -> discord.Embed:
        """The achievements board, shared by /achievements and the
        prefix command. Viewing your own board can unlock new ones."""
        if member.id == viewer_id:
            check_achievements(guild_id, member.id)  # viewing can unlock
        user = db.get_user(guild_id, member.id)
        unlocked = db.get_unlocked(guild_id, member.id)
        achievements = cfg_for(guild_id)["achievements"]
        embed = ui.embed(
            title=f"🏆 {member.display_name}'s achievements — {len(unlocked)}/{len(achievements)}")
        for ach in achievements:
            if ach["id"] in unlocked:
                embed.add_field(name=f"{ach['icon']} {ach['name']} ✅",
                                value=f"{ach['description']} • +{ach['reward']:,} {CODE}", inline=True)
            else:
                now = min(stat_value(user, ach["stat"]), ach["target"])
                embed.add_field(name=f"{ach['icon']} {ach['name']}",
                                value=f"{ach['description']} • {now:,}/{ach['target']:,}", inline=True)
        return embed

    @app_commands.command(name="achievements", description="View your achievements and progress toward the rest")
    async def achievements(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        embed = self.achievements_embed(interaction.guild_id, member, interaction.user.id)
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Achievements(bot))
