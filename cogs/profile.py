"""Member profiles and reputation."""
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from cogs.levels import level_progress, rank_for_level

CFG = CONFIG
CODE = CFG["currency_code"]
REP_COOLDOWN = 24 * 3600


class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="profile", description="View a member's After Hours profile")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        user = db.get_user(interaction.guild_id, member.id)
        level, into, needed = level_progress(user["xp"])
        rank = rank_for_level(level) or "Unranked"
        embed = discord.Embed(title=f"🌙 {member.display_name}", color=discord.Color.dark_purple())
        embed.set_thumbnail(url=member.display_avatar.url)
        embed.add_field(name="Wallet", value=f"{user['wallet']:,} {CODE}", inline=True)
        embed.add_field(name="Bank", value=f"{user['bank']:,} {CODE}", inline=True)
        embed.add_field(name="Net worth", value=f"{user['wallet'] + user['bank']:,} {CODE}", inline=True)
        embed.add_field(name="Level", value=f"{level} ({rank})", inline=True)
        embed.add_field(name="XP", value=f"{into:,} / {needed:,} to next level", inline=True)
        embed.add_field(name="Daily streak", value=f"{user['daily_streak']} day(s)", inline=True)
        embed.add_field(name="Messages", value=f"{user['msg_count']:,}", inline=True)
        embed.add_field(name="Lifetime earned", value=f"{user['total_earned']:,} {CODE}", inline=True)
        embed.add_field(name="Reputation", value=f"⭐ {user['rep']}", inline=True)
        role_id = db.get_personal_role(interaction.guild_id, member.id)
        role = interaction.guild.get_role(role_id) if role_id else None
        embed.add_field(name="Personal role", value=role.name if role else "—", inline=True)
        owned = db.get_user_items(interaction.guild_id, member.id)
        names = {i["id"]: i["name"] for i in CONFIG["shop"]["items"]}
        collection = ", ".join(names.get(i, i) for i in owned) if owned else "—"
        embed.add_field(name="Collectibles", value=collection, inline=True)
        unlocked = db.get_unlocked(interaction.guild_id, member.id)
        by_id = {a["id"]: a for a in CONFIG["achievements"]}
        recent = [by_id[aid] for aid in list(unlocked)[:3] if aid in by_id]
        ach_text = f"{len(unlocked)}/{len(CONFIG['achievements'])} unlocked"
        if recent:
            ach_text += ": " + ", ".join(f"{a['icon']} {a['name']}" for a in recent)
        embed.add_field(name="Achievements", value=ach_text, inline=False)
        badges = db.get_level_badges(interaction.guild_id, member.id)
        badge_text = " · ".join(f"🏅 Lv {b}" for b in badges) if badges else "—"
        embed.add_field(name="Level badges", value=badge_text, inline=False)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="rep", description="Give a reputation point to a member (once per day)")
    async def rep(self, interaction: discord.Interaction, member: discord.Member):
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("You can't give rep to that member.", ephemeral=True)
            return
        giver = db.get_user(interaction.guild_id, interaction.user.id)
        if time.time() - giver["last_rep_given"] < REP_COOLDOWN:
            await interaction.response.send_message("You already gave rep today. Try again tomorrow.", ephemeral=True)
            return
        target = db.get_user(interaction.guild_id, member.id)
        db.update(interaction.guild_id, member.id, rep=target["rep"] + 1)
        db.update(interaction.guild_id, interaction.user.id, last_rep_given=time.time())
        await interaction.response.send_message(f"⭐ {interaction.user.mention} gave a reputation point to {member.mention}!")


async def setup(bot: commands.Bot):
    await bot.add_cog(Profile(bot))
