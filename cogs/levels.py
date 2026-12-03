"""Activity rewards (chat -> XP + AHC), leveling, rank roles, leaderboards."""
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG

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
            rank = entry["role"]
    return rank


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
        content = message.content.strip()
        if len(content) < CFG["chat_reward"]["min_message_length"]:
            return
        # anti-spam: the same message repeated earns nothing
        if self._last_message.get(message.author.id) == content:
            return
        self._last_message[message.author.id] = content

        guild_id, user_id = message.guild.id, message.author.id
        user = db.get_user(guild_id, user_id)
        now = time.time()
        fields: dict = {"msg_count": user["msg_count"] + 1}

        if now - user["last_chat"] >= CFG["chat_reward"]["cooldown_seconds"]:
            reward = random.randint(CFG["chat_reward"]["min"], CFG["chat_reward"]["max"])
            fields["last_chat"] = now
            fields["wallet"] = user["wallet"] + reward
            fields["total_earned"] = user["total_earned"] + reward

        leveled_up = False
        if now - user["last_xp"] >= CFG["xp_gain"]["cooldown_seconds"]:
            gained = random.randint(CFG["xp_gain"]["min"], CFG["xp_gain"]["max"])
            new_total = user["xp"] + gained
            old_level, _, _ = level_progress(user["xp"])
            new_level, _, _ = level_progress(new_total)
            fields["last_xp"] = now
            fields["xp"] = new_total
            fields["level"] = new_level
            leveled_up = new_level > old_level
            if leveled_up:
                bonus = new_level * CFG["level_up_bonus_per_level"]
                fields["wallet"] = fields.get("wallet", user["wallet"]) + bonus
                fields["total_earned"] = fields.get("total_earned", user["total_earned"]) + bonus

        db.update(guild_id, user_id, **fields)

        if leveled_up:
            new_level = fields["level"]
            await self._handle_level_up(message, new_level)

    async def _handle_level_up(self, message: discord.Message, new_level: int):
        member = message.author
        rank = rank_for_level(new_level)
        note = ""
        if rank:
            role = discord.utils.get(message.guild.roles, name=rank)
            if role is not None:
                ladder = {r["role"] for r in CFG["ranks"]}
                to_remove = [r for r in member.roles if r.name in ladder and r.name != rank]
                try:
                    if to_remove:
                        await member.remove_roles(*to_remove)
                    if role not in member.roles:
                        await member.add_roles(role)
                    note = f" New rank unlocked: **{rank}**"
                except discord.Forbidden:
                    note = ""
        bonus = new_level * CFG["level_up_bonus_per_level"]
        await message.channel.send(
            f"🌙 {member.mention} reached **Level {new_level}**! "
            f"Level-up bonus: **{bonus:,}** {CFG['currency_code']}.{note}"
        )

    @app_commands.command(name="rank", description="Check your level, XP progress and rank")
    async def rank(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        user = db.get_user(interaction.guild_id, member.id)
        level, into, needed = level_progress(user["xp"])
        bar_filled = int(10 * into / needed) if needed else 10
        bar = "█" * bar_filled + "░" * (10 - bar_filled)
        rank = rank_for_level(level) or "Unranked"
        embed = discord.Embed(title=f"{member.display_name}'s rank", color=discord.Color.blurple())
        embed.add_field(name="Level", value=str(level), inline=True)
        embed.add_field(name="Rank", value=rank, inline=True)
        embed.add_field(name="XP", value=f"{into:,} / {needed:,}\n{bar}", inline=True)
        await interaction.response.send_message(embed=embed)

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
        if category.value == "richest":
            rows = db.leaderboard(interaction.guild_id, "wallet", 25)
            rows = sorted(rows, key=lambda r: r["wallet"] + r["bank"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['wallet'] + r['bank']:,}** {CFG['currency_code']}"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Richest members"
        elif category.value == "msg_count":
            conn_rows = db.leaderboard(interaction.guild_id, "xp", 25)
            rows = sorted(conn_rows, key=lambda r: r["msg_count"], reverse=True)[:10]
            lines = [f"{i}. <@{r['user_id']}> — **{r['msg_count']:,}** messages"
                     for i, r in enumerate(rows, 1)]
            title = "🏆 Most active members"
        else:
            rows = db.leaderboard(interaction.guild_id, category.value, 10)
            unit = CFG["currency_code"] if category.value in {"total_earned", "total_won"} else ""
            lines = [f"{i}. <@{r['user_id']}> — **{r[category.value]:,}** {unit}".rstrip()
                     for i, r in enumerate(rows, 1)]
            title = f"🏆 Leaderboard: {category.name}"
        embed = discord.Embed(title=title, description="\n".join(lines) or "No data yet.", color=discord.Color.gold())
        await interaction.response.send_message(embed=embed)


async def setup(bot: commands.Bot):
    await bot.add_cog(Levels(bot))
