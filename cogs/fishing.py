"""Phase 4 fishing: cast a line on a cooldown, catch config-driven loot.

Catches land in the stackable inventory (core/db.py) and can be sold with
/sell or traded with /trade. The loot table, cooldown and XP range all
live in config.json under "fishing".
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
    "junk": "The lake gives back what the night threw away.",
    "common": "A quiet catch.",
    "uncommon": "Nice — that one fought a little.",
    "rare": "The water went still. Then THIS hit.",
    "epic": "The whole dock just lit up.",
    "legendary": "People will say you made this up. You did not.",
}


class Fishing(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="fish", description="Cast a line and catch something sellable")
    async def fish(self, interaction: discord.Interaction):
        guild_id, user_id = interaction.guild_id, interaction.user.id
        user = db.get_user(guild_id, user_id)
        cfg = cfg_for(guild_id)["fishing"]
        remaining = user["fish_last"] + cfg["cooldown_seconds"] - time.time()
        if remaining > 0:
            mins, secs = int(remaining // 60), int(remaining % 60)
            await interaction.response.send_message(
                f"🎣 Your line is still in the water. Reel again in **{mins}m {secs}s**.", ephemeral=True)
            return
        catch = loot.roll(cfg["catches"])
        gained = random.randint(cfg["xp"]["min"], cfg["xp"]["max"])
        new_level, _, _ = level_progress(user["xp"] + gained)
        db.add_inventory(guild_id, user_id, catch["id"], 1)
        db.update(guild_id, user_id, fish_last=time.time(),
                  fish_caught=user["fish_caught"] + 1,
                  xp=user["xp"] + gained, level=new_level)
        done = bump_missions(guild_id, user_id, "fish")
        newly = check_achievements(guild_id, user_id)
        await interaction.response.send_message(
            f"🎣 You caught a {catch['emoji']} **{catch['name']}** ({catch['rarity']})! "
            f"{QUIPS.get(catch['rarity'], '')}\n"
            f"Worth **{catch['sell_price']:,}** AHC — keep it, /sell it, or /trade it. (+{gained} XP)"
            + mission_suffix(done) + unlock_suffix(newly))


async def setup(bot: commands.Bot):
    await bot.add_cog(Fishing(bot))
