"""Member profiles and reputation."""
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db, family
from core.config import CONFIG
from cogs.levels import level_progress, rank_for_level

CFG = CONFIG
CODE = CFG["currency_code"]
REP_COOLDOWN = 24 * 3600


class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def profile_embed(self, guild: discord.Guild, member) -> discord.Embed:
        """The profile card, shared by /profile and the prefix command.
        `member` needs .id, .display_name and .display_avatar."""
        user = db.get_user(guild.id, member.id)
        level, into, needed = level_progress(user["xp"])
        rank = rank_for_level(level) or "Unranked"
        embed = discord.Embed(title=f"🌙 {member.display_name}", color=discord.Color.dark_purple())
        embed.set_thumbnail(url=member.display_avatar.url)
        bank = family.effective_bank(guild.id, member.id)
        merged = family.is_merged(db.get_marriage(guild.id, member.id))
        embed.add_field(name="Wallet", value=f"{user['wallet']:,} {CODE}", inline=True)
        embed.add_field(name="Joint bank" if merged else "Bank", value=f"{bank:,} {CODE}", inline=True)
        embed.add_field(name="Net worth", value=f"{user['wallet'] + bank:,} {CODE}", inline=True)
        embed.add_field(name="Level", value=f"{level} ({rank})", inline=True)
        embed.add_field(name="XP", value=f"{into:,} / {needed:,} to next level", inline=True)
        embed.add_field(name="Daily streak", value=f"{user['daily_streak']} day(s)", inline=True)
        embed.add_field(name="Messages", value=f"{user['msg_count']:,}", inline=True)
        embed.add_field(name="Lifetime earned", value=f"{user['total_earned']:,} {CODE}", inline=True)
        embed.add_field(name="Reputation", value=f"⭐ {user['rep']}", inline=True)
        role_id = db.get_personal_role(guild.id, member.id)
        role = guild.get_role(role_id) if role_id else None
        embed.add_field(name="Personal role", value=role.name if role else "—", inline=True)
        owned = db.get_user_items(guild.id, member.id)
        names = {i["id"]: i["name"] for i in CONFIG["shop"]["items"]}
        collection = ", ".join(names.get(i, i) for i in owned) if owned else "—"
        embed.add_field(name="Collectibles", value=collection, inline=True)
        unlocked = db.get_unlocked(guild.id, member.id)
        by_id = {a["id"]: a for a in CONFIG["achievements"]}
        recent = [by_id[aid] for aid in list(unlocked)[:3] if aid in by_id]
        ach_text = f"{len(unlocked)}/{len(CONFIG['achievements'])} unlocked"
        if recent:
            ach_text += ": " + ", ".join(f"{a['icon']} {a['name']}" for a in recent)
        embed.add_field(name="Achievements", value=ach_text, inline=False)
        for name, value in family.family_fields(guild.id, member.id):
            embed.add_field(name=name, value=value, inline=False)
        return embed

    def give_rep(self, guild_id: int, giver, target) -> tuple[str, bool]:
        """Give one reputation point (once per day per giver). giver and
        target only need .id (and target .bot / .mention). Returns
        (text, refused), shared by /rep and the prefix command."""
        if target.bot or target.id == giver.id:
            return "You can't give rep to that member.", True
        giver_row = db.get_user(guild_id, giver.id)
        if time.time() - giver_row["last_rep_given"] < REP_COOLDOWN:
            return "You already gave rep today. Try again tomorrow.", True
        target_row = db.get_user(guild_id, target.id)
        db.update(guild_id, target.id, rep=target_row["rep"] + 1)
        db.update(guild_id, giver.id, last_rep_given=time.time())
        return f"⭐ {giver.mention} gave a reputation point to {target.mention}!", False

    @app_commands.command(name="profile", description="View a member's After Hours profile")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.send_message(embed=self.profile_embed(interaction.guild, member))

    @app_commands.command(name="rep", description="Give a reputation point to a member (once per day)")
    async def rep(self, interaction: discord.Interaction, member: discord.Member):
        text, refused = self.give_rep(interaction.guild_id, interaction.user, member)
        await interaction.response.send_message(text, ephemeral=refused)


async def setup(bot: commands.Bot):
    await bot.add_cog(Profile(bot))
