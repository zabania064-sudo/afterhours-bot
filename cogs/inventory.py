"""Phase 4 inventory: the stackable goods bag (fish, ores) and selling.

This is the quantity-based store that fishing and mining feed. It sits
beside the Phase 2 shop collectibles (unique items on user_items, shown
on /profile) and never touches them. Sell prices come from the guild's
effective config via core.loot.catalog_for(), so a server's /edit sell
price is the price a sale actually pays — including in the /sell
picker, which autocompletes from the same guild catalog.
"""
import discord
from discord import app_commands
from discord.ext import commands

from core import db, loot, pickaxes, ui
from core.config import CONFIG
from core.progress import check_achievements, unlock_suffix
from core.settings import cfg_for

CODE = CONFIG["currency_code"]


def sell_choices(guild_id: int, current: str) -> list[app_commands.Choice]:
    """The /sell picker: final guild sell prices, capped at 25."""
    needle = current.lower()
    out = []
    for item_id, e in loot.catalog_for(guild_id).items():
        if needle and needle not in e["name"].lower() and needle not in item_id.lower():
            continue
        out.append(app_commands.Choice(
            name=f"{e['emoji']} {e['name']} — {e['sell_price']:,} {CODE}"[:100],
            value=item_id))
        if len(out) >= 25:
            break
    return out


class Inventory(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def inventory_embed(self, guild_id: int, member) -> discord.Embed:
        """The pack as an embed, shared by /inventory and the prefix
        command. `member` only needs .id and .display_name."""
        rows = db.get_inventory(guild_id, member.id)
        catalog = loot.catalog_for(guild_id)
        embed = ui.embed(title=f"🎒 {member.display_name}'s inventory")
        if rows:
            total = 0
            for row in rows:
                entry = catalog.get(row["item_id"])
                if entry is None:
                    continue
                total += entry["sell_price"] * row["qty"]
                embed.add_field(
                    name=f"{entry['emoji']} {entry['name']} ×{row['qty']}",
                    value=f"**{entry['sell_price'] * row['qty']:,}** {CODE} ({entry['sell_price']:,} each)",
                    inline=True)
            embed.set_footer(text=f"Sell value: {total:,} {CODE} • Shop collectibles live on /profile")
        picks = db.get_pickaxes(guild_id, member.id)
        if picks:
            cfg = cfg_for(guild_id)
            best = pickaxes.best_owned(cfg, picks)
            by_id = {row["tier_id"]: row for row in picks}
            lines = []
            for tier in pickaxes.tiers(cfg):
                row = by_id.get(tier["id"])
                if row is None:
                    continue
                swinging = " · now swinging" if best is not None and best["id"] == tier["id"] else ""
                lines.append(f"**{tier['name']}** ×{row['qty']} — active: "
                             f"**{row['active_uses']}** uses left{swinging}")
            embed.add_field(name="⛏️ Pickaxes", value="\n".join(lines), inline=False)
        if not rows and not picks:
            embed.description = "The pack is empty. /fish or /mining to fill it."
        elif not rows:
            embed.description = "No fish or ores yet. /fish or /mining to fill the pack."
        return embed

    def sell_item(self, guild_id: int, user_id: int, item_id: str, quantity: int) -> tuple[str, bool]:
        """Sell `quantity` of one item. Returns (text, refused), shared
        by /sell and the prefix command."""
        entry = loot.catalog_for(guild_id)[item_id]
        if quantity <= 0:
            return "Quantity has to be at least 1.", True
        if not db.remove_inventory(guild_id, user_id, item_id, quantity):
            have = db.inventory_qty(guild_id, user_id, item_id)
            return f"You only have **{have}** × {entry['emoji']} **{entry['name']}**.", True
        amount = entry["sell_price"] * quantity
        db.add_wallet(guild_id, user_id, amount, earned=True)
        newly = check_achievements(guild_id, user_id)
        return (f"Sold {quantity} × {entry['emoji']} **{entry['name']}** for **{amount:,}** {CODE}."
                + unlock_suffix(newly)), False

    def sell_everything(self, guild_id: int, user_id: int) -> tuple[str, bool]:
        """Sell the whole pack at once. Returns (text, refused), shared
        by /sellall and the prefix command."""
        rows = db.get_inventory(guild_id, user_id)
        catalog = loot.catalog_for(guild_id)
        total, sold = 0, 0
        for row in rows:
            entry = catalog.get(row["item_id"])
            if entry is None:
                continue
            if db.remove_inventory(guild_id, user_id, row["item_id"], row["qty"]):
                total += entry["sell_price"] * row["qty"]
                sold += row["qty"]
        if not sold:
            return "Your pack is empty — nothing to sell.", True
        db.add_wallet(guild_id, user_id, total, earned=True)
        newly = check_achievements(guild_id, user_id)
        return (f"Sold **{sold}** item{'s' if sold != 1 else ''} for **{total:,}** {CODE}. Pack's clean."
                + unlock_suffix(newly)), False

    @app_commands.command(name="inventory", description="See the fish, ores and goods in your pack")
    async def inventory(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.send_message(embed=self.inventory_embed(interaction.guild_id, member))

    @app_commands.command(name="sell", description="Sell fish or ores from your inventory for AHC")
    async def sell(self, interaction: discord.Interaction, item: str, quantity: int = 1):
        if item not in loot.catalog_for(interaction.guild_id):
            await interaction.response.send_message(
                embed=ui.result("Pick an item from the list that pops up while you type.",
                                refused=True), ephemeral=True)
            return
        text, refused = self.sell_item(interaction.guild_id, interaction.user.id, item, quantity)
        await interaction.response.send_message(embed=ui.result(text, refused, title="💰 Sold"), ephemeral=refused)

    @sell.autocomplete("item")
    async def _sell_autocomplete(self, interaction: discord.Interaction, current: str):
        return sell_choices(interaction.guild_id, current)

    @app_commands.command(name="sellall", description="Sell everything in your inventory at once")
    async def sellall(self, interaction: discord.Interaction):
        text, refused = self.sell_everything(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=ui.result(text, refused, title="💰 Sold everything"), ephemeral=refused)


async def setup(bot: commands.Bot):
    await bot.add_cog(Inventory(bot))
