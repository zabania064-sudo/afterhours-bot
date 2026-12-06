"""Member profiles and reputation."""
import asyncio
import io
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import cards, db, family, http, ui
from core.config import CONFIG
from core.settings import cfg_for
from cogs.levels import level_progress, rank_for_level

CFG = CONFIG
CODE = CFG["currency_code"]
REP_COOLDOWN = 24 * 3600  # shipped default; the live value is a per-server setting


class Profile(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def profile_data(self, guild, member) -> dict:
        """Everything the drawn profile card shows, as a plain dict.
        The marriage row is fetched once and the bank read off it, so
        a profile costs one marriage query, not three."""
        user = db.get_user(guild.id, member.id)
        level, into, needed = level_progress(user["xp"])
        marriage = db.get_marriage(guild.id, member.id)
        merged = family.is_merged(marriage)
        bank = marriage["joint_bank"] if merged else user["bank"]
        unlocked = db.get_unlocked(guild.id, member.id)

        def name_of(uid: int) -> str:
            get_member = getattr(guild, "get_member", None)
            m = get_member(uid) if get_member is not None else None
            return m.display_name if m is not None else f"User {uid}"

        fam_parts = []
        if marriage is not None:
            fam_parts.append(f"Spouse: {name_of(family.spouse_of(marriage, member.id))}")
        children = db.get_children(guild.id, member.id)
        if children:
            fam_parts.append("Children: " + ", ".join(name_of(r["child_id"]) for r in children))
        parents = db.get_parents(guild.id, member.id)
        if parents is not None:
            ps = [name_of(parents["parent_a"])]
            if parents["parent_b"] is not None:
                ps.append(name_of(parents["parent_b"]))
            fam_parts.append("Parents: " + " & ".join(ps))
        siblings = db.get_siblings(guild.id, member.id)
        if siblings:
            fam_parts.append("Siblings: " + ", ".join(
                name_of(db.sibling_other(r, member.id)) for r in siblings))
        return {
            "name": member.display_name,
            "level": level,
            "rank_title": rank_for_level(level) or "Unranked",
            "rank_pos": db.rank_position(guild.id, member.id),
            "xp_into": into,
            "xp_needed": needed,
            "xp_total": user["xp"],
            "wallet": user["wallet"],
            "bank": bank,
            "bank_label": "Joint bank" if merged else "Bank",
            "net_worth": user["wallet"] + bank,
            "rep": user["rep"],
            "achievements": f"{len(unlocked)}/{len(CONFIG['achievements'])}",
            "family_line": " · ".join(fam_parts) or None,
        }

    async def profile_payload(self, guild, member):
        """(embed, file): the drawn card riding inside the house embed,
        with the deep stats the card doesn't carry as embed fields."""
        data = self.profile_data(guild, member)
        raw = await http.fetch_bytes(str(member.display_avatar.replace(size=256).url), timeout=6)
        loop = asyncio.get_running_loop()
        png = await loop.run_in_executor(None, cards.render_profile_card, data, raw)
        file = discord.File(io.BytesIO(png), filename="profile-card.png")
        embed = self.profile_embed(guild, member)
        embed.set_image(url="attachment://profile-card.png")
        return embed, file

    def profile_embed(self, guild: discord.Guild, member) -> discord.Embed:
        """The deep-stats embed under the profile card, shared by
        /profile and the prefix command: everything the card does not
        already show (streak, messages, lifetime, role, collectibles,
        achievement detail, full family fields)."""
        user = db.get_user(guild.id, member.id)
        embed = ui.embed(title=f"🌙 {member.display_name}")
        ui.portrait(embed, member)
        embed.add_field(name="Daily streak", value=f"{user['daily_streak']} day(s)", inline=True)
        embed.add_field(name="Messages", value=f"{user['msg_count']:,}", inline=True)
        embed.add_field(name="Lifetime earned", value=ui.money(user["total_earned"]), inline=True)
        role_id = db.get_personal_role(guild.id, member.id)
        role = guild.get_role(role_id) if role_id else None
        embed.add_field(name="Personal role", value=role.name if role else "—", inline=True)
        owned = db.get_user_items(guild.id, member.id)
        names = {i["id"]: i["name"] for i in CONFIG["shop"]["items"]}
        parts = [names.get(i, i) for i in owned]
        # Rings are per-instance, not collectibles: each gifted ring is
        # its own entry, labeled with who it came from.
        parts += family.ring_labels(guild.id, member.id)
        collection = ", ".join(parts) if parts else "—"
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
        cooldown = cfg_for(guild_id)["profile"]["rep_cooldown_seconds"]
        if time.time() - giver_row["last_rep_given"] < cooldown:
            return "You already gave rep today. Try again tomorrow.", True
        target_row = db.get_user(guild_id, target.id)
        db.update(guild_id, target.id, rep=target_row["rep"] + 1)
        db.update(guild_id, giver.id, last_rep_given=time.time())
        return f"⭐ {giver.mention} gave a reputation point to {target.mention}!", False

    @app_commands.command(name="profile", description="View a member's After Hours profile")
    async def profile(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.defer()
        embed, file = await self.profile_payload(interaction.guild, member)
        await interaction.followup.send(embed=embed, file=file)

    @app_commands.command(name="rep", description="Give a reputation point to a member (once per day)")
    async def rep(self, interaction: discord.Interaction, member: discord.Member):
        text, refused = self.give_rep(interaction.guild_id, interaction.user, member)
        await interaction.response.send_message(embed=ui.result(text, refused, title="⭐ Reputation"), ephemeral=refused)


async def setup(bot: commands.Bot):
    await bot.add_cog(Profile(bot))
