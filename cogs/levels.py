"""Activity rewards (chat -> XP + AHC), leveling, rank roles, leaderboards."""
import asyncio
import io
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import cards, db, http, ui
from core.config import CONFIG
from core.prefix import is_command
from core.progress import bump_missions, check_achievements
from core.settings import cfg_for

CFG = CONFIG


def xp_for_next(level: int) -> int:
    """XP needed to go from `level` to `level + 1`."""
    return 5 * level * level + 50 * level + 100


def level_progress(total_xp: int) -> tuple[int, int, int]:
    """Returns (level, xp_into_level, xp_needed_for_next_level)."""
    level, remaining = 0, total_xp
    while remaining >= xp_for_next(level):
        remaining -= xp_for_next(level)
        level += 1
    return level, remaining, xp_for_next(level)


def rank_for_level(level: int) -> str | None:
    rank = None
    for entry in CFG["ranks"]:
        if level >= entry["level"]:
            rank = f"Lv {entry['level']} {entry['role']}"
    return rank


def rank_role_names() -> set[str]:
    """Every role name the ladder swap may remove: current Lv-prefixed
    names plus all retired naming schemes."""
    return {f"Lv {e['level']} {e['role']}" for e in CFG["ranks"]} | set(CFG.get("legacy_ranks", []))


class Levels(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_message: dict[int, str] = {}

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        if message.content.startswith("/"):
            return
        # Prefix commands ("ahc cf 200") are invocations, not chat —
        # they earn no chat AHC, no XP and no message count.
        if is_command(message.content):
            return
        content = message.content.strip()
        if len(content) < CFG["chat_reward"]["min_message_length"]:
            return
        # anti-spam: the same message repeated earns nothing
        if self._last_message.get(message.author.id) == content:
            return
        self._last_message[message.author.id] = content

        guild_id, user_id = message.guild.id, message.author.id
        cfg = cfg_for(guild_id)
        user = db.get_user(guild_id, user_id)
        now = time.time()
        fields: dict = {"msg_count": user["msg_count"] + 1}

        if now - user["last_chat"] >= cfg["chat_reward"]["cooldown_seconds"]:
            reward = random.randint(cfg["chat_reward"]["min"], cfg["chat_reward"]["max"])
            fields["last_chat"] = now
            fields["wallet"] = user["wallet"] + reward
            fields["total_earned"] = user["total_earned"] + reward

        leveled_up = False
        if now - user["last_xp"] >= cfg["xp_gain"]["cooldown_seconds"]:
            gained = random.randint(cfg["xp_gain"]["min"], cfg["xp_gain"]["max"])
            new_total = user["xp"] + gained
            old_level, _, _ = level_progress(user["xp"])
            new_level, _, _ = level_progress(new_total)
            fields["last_xp"] = now
            fields["xp"] = new_total
            fields["level"] = new_level
            leveled_up = new_level > old_level
            if leveled_up:
                bonus = new_level * cfg["level_up_bonus_per_level"]
                fields["wallet"] = fields.get("wallet", user["wallet"]) + bonus
                fields["total_earned"] = fields.get("total_earned", user["total_earned"]) + bonus

        db.update(guild_id, user_id, **fields)

        if "last_chat" in fields or leveled_up:
            done = bump_missions(guild_id, user_id, "chat") if "last_chat" in fields else []
            newly = check_achievements(guild_id, user_id)
            rewards = ui.rewards_embed(newly, done)
            if rewards is not None:
                await message.channel.send(content=message.author.mention, embed=rewards)

        if leveled_up:
            await self._handle_level_up(message, old_level, fields["level"])

    async def _handle_level_up(self, message: discord.Message, old_level: int, new_level: int):
        member = message.author
        rank = rank_for_level(new_level)
        note = ""
        if rank:
            role = discord.utils.get(message.guild.roles, name=rank)
            if role is not None:
                ladder = rank_role_names()
                to_remove = [r for r in member.roles if r.name in ladder and r.name != rank]
                try:
                    if to_remove:
                        await member.remove_roles(*to_remove)
                    if role not in member.roles:
                        await member.add_roles(role)
                    note = f" New rank unlocked: **{rank}**"
                except discord.Forbidden:
                    note = ""
        bonus = new_level * cfg_for(message.guild.id)["level_up_bonus_per_level"]
        embed = ui.embed(title="⬆️ Level up!", color=ui.SUCCESS,
                         description=f"**{member.display_name}** reached **Level {new_level}**!")
        pairs = [("Level-up bonus", ui.money(bonus))]
        if note:
            pairs.append(("New rank", f"**{rank}**"))
        ui.stats(embed, pairs)
        await message.channel.send(content=member.mention, embed=embed)

    def rank_data(self, guild_id: int, member) -> dict:
        """Everything the drawn rank card shows, as a plain dict."""
        user = db.get_user(guild_id, member.id)
        level, into, needed = level_progress(user["xp"])
        return {
            "name": member.display_name,
            "level": level,
            "rank_title": rank_for_level(level) or "Unranked",
            "rank_pos": db.rank_position(guild_id, member.id),
            "xp_into": into,
            "xp_needed": needed,
            "xp_total": user["xp"],
        }

    def rank_embed(self, guild_id: int, member) -> discord.Embed:
        """The house embed the drawn rank card rides in, shared by
        /rank and the prefix command (the card image carries the
        numbers now; the old text bar retired with it)."""
        return ui.embed(title=f"⭐ {member.display_name}'s rank")

    async def rank_payload(self, guild_id: int, member):
        """(embed, file): the drawn rank card inside its house embed."""
        data = self.rank_data(guild_id, member)
        raw = await http.fetch_bytes(str(member.display_avatar.replace(size=256).url), timeout=6)
        loop = asyncio.get_running_loop()
        png = await loop.run_in_executor(None, cards.render_rank_card, data, raw)
        file = discord.File(io.BytesIO(png), filename="rank-card.png")
        embed = self.rank_embed(guild_id, member)
        embed.set_image(url="attachment://rank-card.png")
        return embed, file

    @app_commands.command(name="rank", description="Check your level, XP progress and rank")
    async def rank(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.defer()
        embed, file = await self.rank_payload(interaction.guild_id, member)
        await interaction.followup.send(embed=embed, file=file)


async def setup(bot: commands.Bot):
    await bot.add_cog(Levels(bot))
