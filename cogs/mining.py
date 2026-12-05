"""Phase 4 mining: swing a pick on a cooldown, haul out config-driven ore.

Ores land in the stackable inventory (core/db.py) and can be sold with
/sell or traded with /trade. The loot table, cooldown and XP range all
live in config.json under "mining". (The command is /mining — /mine is
the gambling game.)

Pickaxes (the mining.pickaxes tier table, sold in the shop) scale the
shift: your best owned tier swings automatically, with its own
cooldown, XP multiplier and luck (core/pickaxes.py). Each swing costs
the in-hand pickaxe 1 durability; at zero it breaks and the next one
takes over. No pickaxe = bare hands at the base rates, unchanged.
"""
import random
import time

import discord
from discord import app_commands
from discord.ext import commands

from core import db, loot, pickaxes, ui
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

    def do_mining(self, guild_id: int, user_id: int) -> tuple[str, bool]:
        """One shift (cooldown check, roll, inventory, XP, missions),
        shared by /mining and the prefix command. Returns (text,
        cooling): cooling is True when the swing was refused by the
        cooldown, so the slash wrapper can answer ephemerally."""
        user = db.get_user(guild_id, user_id)
        cfg = cfg_for(guild_id)
        mcfg = cfg["mining"]
        rows = db.get_pickaxes(guild_id, user_id)
        tier = pickaxes.best_owned(cfg, rows)
        cooldown, xp_mult, luck = pickaxes.stats(cfg, tier)
        remaining = user["mine_last"] + cooldown - time.time()
        if remaining > 0:
            mins, secs = int(remaining // 60), int(remaining % 60)
            return f"⛏️ The shift bell hasn't rung yet. Swing again in **{mins}m {secs}s**.", True
        ore = loot.roll(mcfg["ores"], weights=pickaxes.ore_weights(mcfg["ores"], luck))
        gained = int(round(random.randint(mcfg["xp"]["min"], mcfg["xp"]["max"]) * xp_mult))
        new_level, _, _ = level_progress(user["xp"] + gained)
        db.add_inventory(guild_id, user_id, ore["id"], 1)
        db.update(guild_id, user_id, mine_last=time.time(),
                  ores_mined=user["ores_mined"] + 1,
                  xp=user["xp"] + gained, level=new_level)
        tool_line, break_line = self._spend_pickaxe(guild_id, user_id, cfg, tier)
        done = bump_missions(guild_id, user_id, "mine")
        newly = check_achievements(guild_id, user_id)
        return (f"⛏️ You hauled out a {ore['emoji']} **{ore['name']}** ({ore['rarity']})! "
                f"{QUIPS.get(ore['rarity'], '')}\n"
                f"Worth **{ore['sell_price']:,}** AHC — keep it, /sell it, or /trade it. (+{gained} XP)"
                + tool_line + break_line
                + mission_suffix(done) + unlock_suffix(newly)), False

    def _spend_pickaxe(self, guild_id: int, user_id: int, cfg: dict,
                       tier: dict | None) -> tuple[str, str]:
        """Spend the swing's durability and phrase the tool lines:
        which pickaxe is in hand now (or bare hands), and — when that
        swing broke it — the break line naming what takes over."""
        if tier is None:
            return "\n🖐️ Bare hands — a pickaxe from /shop digs faster.", ""
        state = db.consume_pickaxe(guild_id, user_id, tier["id"], tier["durability"])
        if not state["broke"]:
            return (f"\n⛏️ **{tier['name']}** · {state['active_uses']} "
                    f"use{'s' if state['active_uses'] != 1 else ''} left"), ""
        nxt = pickaxes.best_owned(cfg, db.get_pickaxes(guild_id, user_id))
        if nxt is None:
            takes = "That was your last pickaxe — bare hands from here."
        elif nxt["id"] == tier["id"]:
            takes = f"Another **{nxt['name']}** takes its place ({nxt['durability']} uses)."
        else:
            takes = f"**{nxt['name']}** takes over ({nxt['durability']} uses)."
        return "", f"\n💥 Your **{tier['name']}** broke! {takes}"

    @app_commands.command(name="mining", description="Work the night mine for ores you can sell")
    async def mining(self, interaction: discord.Interaction):
        text, cooling = self.do_mining(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=ui.result(text, cooling, title="⛏️ Mining"), ephemeral=cooling)


async def setup(bot: commands.Bot):
    await bot.add_cog(Mining(bot))
