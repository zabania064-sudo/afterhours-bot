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


def rank_role_plan(level: int, held_role_names) -> tuple[str | None, list[str]]:
    """(rank role to hold, ladder roles to strip) for a member at
    `level` currently holding `held_role_names`. The rank role always
    matches the level, in BOTH directions (Amendment K): a downgrade
    strips the old rank, a downgrade below the ladder strips it and
    grants nothing, and the role returns only when the level is
    reached again. Pure, so the level-up path and /setlevel share one
    source of truth."""
    rank = rank_for_level(level)
    ladder = rank_role_names()
    strip = [name for name in held_role_names if name in ladder and name != rank]
    return rank, strip


def level_up_embed(member, old_level: int, new_level: int, bonus: int,
                   rank: str | None, total_xp: int) -> discord.Embed:
    """The level-up announcement card: gold when a rank changed hands,
    the member's avatar riding along, and a progress bar toward the
    next level so the climb stays visible. Pure, so both the listener
    and the tests share it."""
    _level, into, needed = level_progress(total_xp)
    filled = int(into / needed * 10) if needed else 10
    bar = "█" * filled + "░" * (10 - filled)
    embed = ui.embed(
        title="⬆️ LEVEL UP!",
        color=discord.Color(0xFFD700) if rank else ui.SUCCESS,
        description=f"**{member.display_name}** climbed from "
                    f"**Level {old_level}** to **Level {new_level}**!")
    embed.set_thumbnail(url=member.display_avatar.url)
    pairs = [("Level-up bonus", ui.money(bonus))]
    if rank:
        pairs.append(("New rank", f"★ **{rank}**"))
    pairs.append((f"Next: Level {new_level + 1}",
                  f"{bar}  {into:,} / {needed:,} XP"))
    ui.stats(embed, pairs, inline=False)
    return embed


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
        if len(content) < cfg_for(message.guild.id)["chat_reward"]["min_message_length"]:
            return
        # anti-spam: the same message repeated earns nothing
        if self._last_message.get(message.author.id) == content:
            return
        if len(self._last_message) > 4096:
            self._last_message.clear()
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
        bonus = 0
        new_total = user["xp"]
        if now - user["last_xp"] >= cfg["xp_gain"]["cooldown_seconds"]:
            gained = random.randint(cfg["xp_gain"]["min"], cfg["xp_gain"]["max"])
            new_total = user["xp"] + gained
            # The stored level is written beside xp by every xp grant
            # in the bot, so it IS the old level — no recompute needed.
            old_level = user["level"]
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
                target = self._routed_channel(message, cfg, "notif_channel_id")
                await target.send(content=message.author.mention, embed=rewards)

        if leveled_up:
            await self._handle_level_up(message, old_level, fields["level"],
                                        new_total, bonus, cfg)

    async def _handle_level_up(self, message: discord.Message, old_level: int,
                               new_level: int, total_xp: int, bonus: int, cfg: dict):
        member = message.author
        # A rank is only news when this level actually changed it —
        # the old card announced the Lv 10 rank again at Level 11.
        rank, strip = rank_role_plan(new_level, [r.name for r in member.roles])
        new_rank = rank if rank != rank_for_level(old_level) else None
        role = (discord.utils.get(message.guild.roles, name=rank)
                if rank else None)
        if role is not None or strip:
            try:
                to_remove = [r for r in member.roles if r.name in strip]
                if to_remove:
                    await member.remove_roles(*to_remove)
                if role is not None and role not in member.roles:
                    await member.add_roles(role)
            except discord.Forbidden:
                pass
        burst = ui.embed(title="⬆️ LEVEL UP!", color=ui.SUCCESS,
                         description=f"✦ ✦ ✦\n**{member.display_name}** is leveling up...")
        sent = await self._level_target(message, cfg).send(
            content=member.mention, embed=burst)
        await asyncio.sleep(0.85)
        await sent.edit(embed=level_up_embed(member, old_level, new_level,
                                             bonus, new_rank, total_xp))

    def _routed_channel(self, message: discord.Message, cfg: dict, *keys: str):
        """The first configured channel (by settings key, in order)
        that exists and the bot can post in; otherwise the channel the
        activity happened in. Marriage/family posts never route —
        they stay in their own channels by design."""
        for key in keys:
            chan_id = cfg.get(key)
            if chan_id:
                chan = message.guild.get_channel(int(chan_id))
                if (chan is not None
                        and chan.permissions_for(message.guild.me).send_messages):
                    return chan
        return message.channel

    def _level_target(self, message: discord.Message, cfg: dict):
        """Where a level-up announcement lands: the dedicated level
        channel when set (/edit level_channel_id), else the general
        notification channel (/setup notifications:), else the
        channel where the level was earned."""
        return self._routed_channel(message, cfg, "level_channel_id",
                                    "notif_channel_id")

    # ---- TEMPORARY TEST TOOL — delete after the level-channel test ----
    async def fire_test_level_up(self, message: discord.Message):
        """Fire a fake level-up announcement for the caller through the
        real routing and the real card, without touching XP, levels or
        roles. Exists only so the level_channel_id redirect can be
        tested on demand; the prefix cog gates it to the owner."""
        cfg = cfg_for(message.guild.id)
        user = db.get_user(message.guild.id, message.author.id)
        old_level = user["level"]
        new_level = old_level + 1
        bonus = new_level * cfg["level_up_bonus_per_level"]
        rank = rank_for_level(new_level)
        new_rank = rank if rank != rank_for_level(old_level) else None
        member = message.author
        burst = ui.embed(title="⬆️ LEVEL UP!", color=ui.SUCCESS,
                         description=f"✦ ✦ ✦\n**{member.display_name}** is leveling up...")
        sent = await self._level_target(message, cfg).send(
            content=member.mention, embed=burst)
        await asyncio.sleep(0.85)
        await sent.edit(embed=level_up_embed(member, old_level, new_level,
                                             bonus, new_rank, user["xp"]))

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
