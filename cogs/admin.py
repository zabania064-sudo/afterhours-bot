"""Staff tools: event payouts, balance adjustments, rank-role setup."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG

CFG = CONFIG
CODE = CFG["currency_code"]


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="give", description="[Staff] Give AH Credits to a member (event rewards etc.)")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def give(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message("Amount must be positive.", ephemeral=True)
            return
        db.add_wallet(interaction.guild_id, member.id, amount)
        await interaction.response.send_message(f"Gave **{amount:,}** {CODE} to {member.mention}.")

    @app_commands.command(name="take", description="[Staff] Remove AH Credits from a member's wallet")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def take(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message("Amount must be positive.", ephemeral=True)
            return
        user = db.get_user(interaction.guild_id, member.id)
        removed = min(amount, user["wallet"])
        db.add_wallet(interaction.guild_id, member.id, -removed)
        await interaction.response.send_message(f"Removed **{removed:,}** {CODE} from {member.mention}.")

    @app_commands.command(name="setupranks", description="[Staff] Create any missing rank roles from the level ladder")
    @app_commands.checks.has_permissions(manage_guild=True)
    async def setupranks(self, interaction: discord.Interaction):
        created, existing = [], []
        for entry in CFG["ranks"]:
            if discord.utils.get(interaction.guild.roles, name=entry["role"]):
                existing.append(entry["role"])
            else:
                await interaction.guild.create_role(name=entry["role"], mentionable=False)
                created.append(entry["role"])
        msg = []
        if created:
            msg.append("Created: " + ", ".join(created))
        if existing:
            msg.append("Already existed: " + ", ".join(existing))
        msg.append("Note: drag the bot's role ABOVE these roles in Server Settings → Roles, "
                   "or it can't assign them on level-up.")
        await interaction.response.send_message("\n".join(msg), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
