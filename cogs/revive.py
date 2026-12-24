"""Chat revive: one ping, then a server-wide lock that only the key breaks.

- /chatrevive — MODS AND THE OWNER ONLY (Grimm, 2026-12-24: members
  firing it was a bug). Staff tier (staff_check: owner, Key Role,
  Staff Role) can fire it when it is not locked. It pings the revive
  role set with /setreviverole and starts the cooldown. Exempt from
  the staff-channel gate (bot.py): reviving chat is a public act in
  the channel being revived, not desk work.
- The lock is SERVER-WIDE: while it runs, mods are locked out too.
  Only the server owner or the Key Role holder can fire through it
  (firing through resets the timer).
- /revivecooldown — the cooldown length, editable ONLY by the owner or
  the Key Role holder. It is deliberately NOT part of /edit's settings,
  so plain staff cannot touch it.
State lives in the settings table (db overrides), so a restart keeps it.
"""
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ui
from core.config import CONFIG
from core.settings import cfg_for
from core.staff import STAFF_CHECKS, is_staff_member, key_check, key_role_ids, staff_check

DEFAULT_MINUTES = CONFIG.get("chatrevive", {}).get("cooldown_minutes", 60)


def _cooldown_minutes(guild_id: int) -> int:
    raw = db.get_overrides(guild_id).get("chatrevive_cooldown_minutes")
    try:
        return int(raw) if raw is not None else DEFAULT_MINUTES
    except ValueError:
        return DEFAULT_MINUTES


def _role_id(guild_id: int) -> int | None:
    raw = db.get_overrides(guild_id).get("chatrevive_role_id")
    return int(raw) if raw and raw.isdigit() else None


def _last_used(guild_id: int) -> float:
    raw = db.get_overrides(guild_id).get("chatrevive_last_used")
    try:
        return float(raw) if raw else 0.0
    except ValueError:
        return 0.0


def _is_key_or_owner(guild: discord.Guild, member) -> bool:
    if guild is not None and member.id == guild.owner_id:
        return True
    if guild is None:
        return False
    ids = key_role_ids(cfg_for(guild.id))
    return any(r.id in ids for r in getattr(member, "roles", []))


def revive_edit_check(interaction: discord.Interaction) -> bool:
    """Cooldown editing gate: owner or Key Role holder ONLY — not staff."""
    if interaction.guild is None or interaction.guild_id is None:
        return False
    return _is_key_or_owner(interaction.guild, interaction.user)


# The cooldown editor is a staff tool too: it joins the registry the
# staff-channel gate (bot.py) reads.
STAFF_CHECKS.append(revive_edit_check)


def _fmt_left(seconds: float) -> str:
    minutes = int(seconds + 59) // 60  # ceil, so "1 min left" never means 3 seconds
    if minutes < 60:
        return f"{minutes} min"
    hours, mins = divmod(minutes, 60)
    return f"{hours}h {mins:02d}m" if mins else f"{hours}h"


class Revive(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="chatrevive", description="[Staff] Ping the Chat Revive role — then it locks server-wide until the cooldown ends")
    @app_commands.check(staff_check)
    async def chatrevive(self, interaction: discord.Interaction):
        guild_id = interaction.guild_id
        role_id = _role_id(guild_id)
        role = interaction.guild.get_role(role_id) if role_id else None
        if role is None:
            await interaction.response.send_message(
                embed=ui.result("No revive role is set yet — a staff member can set one with /setreviverole.",
                                refused=True, title="💬 Chat revive"), ephemeral=True)
            return
        cooldown = _cooldown_minutes(guild_id) * 60
        remaining = _last_used(guild_id) + cooldown - time.time()
        if remaining > 0 and not _is_key_or_owner(interaction.guild, interaction.user):
            await interaction.response.send_message(
                embed=ui.result(
                    f"🔒 Chat revive is on cooldown — **{_fmt_left(remaining)}** left. "
                    "Nobody can fire it during the lock except the server owner or the Key Role holder.",
                    refused=True, title="💬 Chat revive"),
                ephemeral=True)
            return
        db.set_override(guild_id, "chatrevive_last_used", str(time.time()))
        await interaction.response.send_message(
            f"💬 {role.mention} **Chat revive!** {interaction.user.mention} is calling the chat back to life.",
            allowed_mentions=discord.AllowedMentions(roles=True, users=True))

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        """The server's native style: @-mentioning the role in chat.
        Mods/owner only, same as /chatrevive (Grimm, 2026-12-24): a
        non-staff mention is deleted with a short-lived notice. For
        staff the bot polices the SAME timer as the command: a mention
        while unlocked starts the lock; a mention while locked (from
        anyone but the owner / Key Role holder) gets deleted. Owner/Key
        mentions always stand and reset the timer."""
        if message.author.bot or message.guild is None:
            return
        role_id = _role_id(message.guild.id)
        if not role_id or not any(r.id == role_id for r in message.role_mentions):
            return
        if not is_staff_member(message.guild, message.author):
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            await message.channel.send(
                f"🔒 {message.author.mention} Chat revive is mods and the owner only.",
                delete_after=10)
            return
        cooldown = _cooldown_minutes(message.guild.id) * 60
        remaining = _last_used(message.guild.id) + cooldown - time.time()
        if remaining > 0 and not _is_key_or_owner(message.guild, message.author):
            try:
                await message.delete()
            except discord.HTTPException:
                pass
            await message.channel.send(
                f"🔒 {message.author.mention} Chat revive is on cooldown — **{_fmt_left(remaining)}** left. "
                "Only the owner or the Key Role holder can revive during a lock.",
                delete_after=10)
            return
        db.set_override(message.guild.id, "chatrevive_last_used", str(time.time()))

    @app_commands.command(name="setreviverole", description="[Staff] Set which role /chatrevive pings")
    @app_commands.check(key_check)
    async def setreviverole(self, interaction: discord.Interaction, role: discord.Role):
        db.set_override(interaction.guild_id, "chatrevive_role_id", str(role.id))
        if not role.mentionable:
            try:
                await role.edit(mentionable=True, reason="Chat Revive role must be pingable")
            except discord.HTTPException:
                pass
        await interaction.response.send_message(
            embed=ui.result(
                f"💬 /chatrevive will now ping {role.mention}. Cooldown is currently "
                f"**{_cooldown_minutes(interaction.guild_id)} min** (owner / Key Role can change it with /revivecooldown).",
                title="💬 Revive role set"),
            ephemeral=True)

    @app_commands.command(name="revivecooldown", description="[Owner/Key] View or set the /chatrevive cooldown in minutes")
    @app_commands.check(revive_edit_check)
    async def revivecooldown(self, interaction: discord.Interaction, minutes: int | None = None):
        if minutes is None:
            await interaction.response.send_message(
                embed=ui.result(
                    f"💬 Chat revive cooldown is **{_cooldown_minutes(interaction.guild_id)} min**. "
                    "Run /revivecooldown with a number of minutes to change it — only the server "
                    "owner and the Key Role holder can.", title="💬 Revive cooldown"), ephemeral=True)
            return
        if minutes < 1 or minutes > 1440:
            await interaction.response.send_message(
                embed=ui.result("Cooldown must be between 1 and 1440 minutes (24h).", refused=True),
                ephemeral=True)
            return
        db.set_override(interaction.guild_id, "chatrevive_cooldown_minutes", str(minutes))
        await interaction.response.send_message(
            embed=ui.result(f"💬 Chat revive cooldown set to **{minutes} min**. It applies from the next revive.",
                            title="💬 Revive cooldown"), ephemeral=True)


async def setup(bot: commands.Bot):
    await bot.add_cog(Revive(bot))
