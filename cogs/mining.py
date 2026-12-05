"""Phase 4 mining: swing a pick on a cooldown, haul out config-driven ore.

Ores land in the stackable inventory (core/db.py) and can be sold with
/sell or traded with /trade. The loot table, cooldown and XP range all
live in config.json under "mining". (The command is /mining — /mine is
the gambling game.)
"""
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db, loot
from core.progress import bump_missions, check_achievements, mission_suffix, unlock_suffix
from core.settings import cfg_for
from cogs.levels import level_progress

QUIPS = {
    "common": "Rock dust and honest work.",
    "uncommon": "A decent vein.",
    "rare": "The tunnel went quiet around this one.",
    "epic": "Your pick is still ringing.",
    "legendary": "Miners will tell stories about this shift.",
}


class Mining(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="mining", description="Work the night mine for ores you can sell")
    async def mining(self, interaction: discord.Interaction):
        guild_id, user_id = interaction.guild_id, interaction.user.id
        user = db.get_user(guild_id, user_id)
        cfg = cfg_for(guild_id)["mining"]
        remaining = user["mine_last"] + cfg["cooldown_seconds"] - time.time()
        if remaining > 0:
            mins, secs = int(remaining // 60), int(remaining % 60)
            await interaction.response.send_message(
                f"⛏️ The shift bell hasn't rung yet. Swing again in **{mins}m {secs}s**.", ephemeral=True)
            return
        ore = loot.roll(cfg["ores"])
        gained = random.randint(cfg["xp"]["min"], cfg["xp"]["max"])
        new_level, _, _ = level_progress(user["xp"] + gained)
        db.add_inventory(guild_id, user_id, ore["id"], 1)
        db.update(guild_id, user_id, mine_last=time.time(),
                  ores_mined=user["ores_mined"] + 1,
                  xp=user["xp"] + gained, level=new_level)
        done = bump_missions(guild_id, user_id, "mine")
        newly = check_achievements(guild_id, user_id)
        await interaction.response.send_message(
            f"⛏️ You hauled out a {ore['emoji']} **{ore['name']}** ({ore['rarity']})! "
            f"{QUIPS.get(ore['rarity'], '')}\n"
            f"Worth **{ore['sell_price']:,}** AHC — keep it, /sell it, or /trade it. (+{gained} XP)"
            + mission_suffix(done) + unlock_suffix(newly))


async def setup(bot: commands.Bot):
    await bot.add_cog(Mining(bot))
