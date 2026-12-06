"""Phase 4 trading: member-to-member offers with an accept/decline step.

The proposer names both sides up front (items and/or AHC). Nothing moves
when the offer is posted — on Accept, core.db.execute_trade re-validates
both wallets and both item stacks and moves everything in ONE
transaction, so a stale or double-clicked accept can't duplicate goods
or push a balance negative. Only stackable inventory goods (fish, ores)
and wallet AHC can be traded; shop collectibles stay soulbound.
"""
import re

import discord
from discord import app_commands
from discord.ext import commands

from core import db, loot, ui
from core import rpg as rpg_logic
from core.config import CONFIG
from core.progress import check_achievements

CODE = CONFIG["currency_code"]
CATALOG = loot.catalog()
# RPG gear and specials are soulbound: they never change hands, so a
# trade naming one is refused before any parsing happens (parse_items
# would reject the id as unknown and mask the real reason).
RPG_ITEM_IDS = set(rpg_logic.GEAR) | set(rpg_logic.SPECIAL_ITEMS)


def _contains_rpg_item(spec) -> bool:
    """True when a trade side — a raw spec string ('rpg_iron_sword x2')
    or an already-parsed {item_id: qty} dict — names an RPG item."""
    if spec is None:
        return False
    if isinstance(spec, dict):
        return any(item_id in RPG_ITEM_IDS for item_id in spec)
    tokens = re.split(r"[,\s]+", str(spec).lower())
    return any(tok in RPG_ITEM_IDS for tok in tokens if tok)
TRADE_TIMEOUT = 120  # seconds the other side has to answer


def parse_items(spec: str | None) -> dict[str, int] | None:
    """Parse 'moonfish x2, coal x5' into {item_id: qty}. None = malformed."""
    out: dict[str, int] = {}
    if not spec:
        return out
    for part in spec.split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split()
        if len(bits) > 2:
            return None
        item_id = bits[0].lower()
        qty = 1
        if len(bits) == 2:
            raw = bits[1].lower().lstrip("x")
            if not raw.isdigit():
                return None
            qty = int(raw)
        if item_id not in CATALOG or qty <= 0:
            return None
        out[item_id] = out.get(item_id, 0) + qty
    return out


def parse_side(text: str | None) -> dict | None:
    """One side of a text trade spec: 'moonfish x2, 500 ahc' ->
    {"items": {"moonfish": 2}, "ahc": 500}. A bare number (with or
    without the word ahc) is AHC; everything else goes through
    parse_items. None = malformed."""
    items_spec: list[str] = []
    ahc = 0
    for part in (text or "").split(","):
        part = part.strip()
        if not part:
            continue
        bits = part.split()
        if bits[0].isdigit() and (len(bits) == 1 or (len(bits) == 2 and bits[1].lower() == "ahc")):
            ahc += int(bits[0])
        else:
            items_spec.append(part)
    items = parse_items(", ".join(items_spec))
    if items is None:
        return None
    return {"items": items, "ahc": ahc}


def parse_trade_spec(text: str | None) -> tuple[dict, dict] | None:
    """A full text trade: 'moonfish x2, 500 ahc for coal x5' ->
    (offer, request), each a parse_side dict. Without 'for', the whole
    text is the offer side and the request side is empty (a gift).
    None = malformed."""
    parts = re.split(r"\bfor\b", text or "", flags=re.IGNORECASE)
    if len(parts) > 2:
        return None
    offer = parse_side(parts[0])
    request = parse_side(parts[1]) if len(parts) == 2 else {"items": {}, "ahc": 0}
    if offer is None or request is None:
        return None
    return offer, request


def _side(items: dict[str, int], ahc: int) -> str:
    parts = []
    for item_id, qty in items.items():
        entry = CATALOG[item_id]
        parts.append(f"{entry['emoji']} **{entry['name']}** ×{qty}")
    if ahc:
        parts.append(f"**{ahc:,}** {CODE}")
    return ", ".join(parts) if parts else "nothing"


class TradeView(discord.ui.View):
    def __init__(self, guild_id: int, proposer, target, offer: dict, request: dict):
        super().__init__(timeout=TRADE_TIMEOUT)
        self.guild_id = guild_id
        self.proposer = proposer
        self.target = target
        self.offer = offer      # {"items": {...}, "ahc": int} — what the proposer gives
        self.request = request  # {"items": {...}, "ahc": int} — what the target gives
        self.settled = False
        self.message: discord.Message | None = None

    def embed(self, result: str = "", newly=()) -> discord.Embed:
        """The offer as a house embed: the two sides as labeled fields
        side by side, the outcome as a Status field, and any
        achievements the accept unlocked batched in as reward fields."""
        embed = ui.embed(title="🤝 Trade offer")
        ui.stats(embed, [
            (f"{self.proposer.display_name} gives", _side(self.offer["items"], self.offer["ahc"])),
            (f"{self.target.display_name} gives", _side(self.request["items"], self.request["ahc"])),
        ])
        if result:
            embed.add_field(name="Status", value=result, inline=False)
        for name, value in ui.reward_fields(newly):
            embed.add_field(name=name, value=value, inline=False)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(
                embed=ui.result("Only the member this trade is offered to can answer it.", refused=True),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Accept trade", style=discord.ButtonStyle.success)
    async def accept(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        self.stop()
        ok, why = db.execute_trade(
            self.guild_id, self.proposer.id, self.target.id,
            giver_items=self.offer["items"], receiver_items=self.request["items"],
            giver_ahc=self.offer["ahc"], receiver_ahc=self.request["ahc"])
        if not ok:
            await interaction.response.edit_message(
                embed=self.embed(f"❌ Trade failed — {why} Nothing moved."), view=self)
            return
        newly = (check_achievements(self.guild_id, self.proposer.id)
                 + check_achievements(self.guild_id, self.target.id))
        await interaction.response.edit_message(
            embed=self.embed("✅ **Trade complete.** Everything swapped hands.", newly), view=self)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            embed=self.embed(f"❌ {self.target.mention} declined the trade. Nothing moved."), view=self)

    async def on_timeout(self):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        if self.message is not None:
            try:
                await self.message.edit(embed=self.embed("⏰ The trade offer expired unanswered. Nothing moved."), view=self)
            except discord.HTTPException:
                pass


class Trading(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    def make_offer(self, guild_id: int, proposer, target,
                   your_ahc: int = 0, their_ahc: int = 0,
                   your_items=None, their_items=None):
        """Validate a trade offer and build its view, shared by /trade
        and the prefix command. Item sides accept a spec string
        ('moonfish x2, coal x5') or an already-parsed {item_id: qty}
        dict. Returns (error, view); nothing moves until the target
        accepts (db.execute_trade re-validates at that point)."""
        if target.id == proposer.id:
            return "You can't trade with yourself.", None
        if target.bot:
            return "Bots don't trade. Offer a human.", None
        if _contains_rpg_item(your_items) or _contains_rpg_item(their_items):
            return "That item is soulbound — RPG gear can't be traded.", None
        offer_items = your_items if isinstance(your_items, dict) else parse_items(your_items)
        request_items = their_items if isinstance(their_items, dict) else parse_items(their_items)
        if offer_items is None or request_items is None:
            return ("I can't read that item list. Use item ids like `moonfish x2, coal x5` — "
                    "see /inventory for what exists."), None
        if your_ahc < 0 or their_ahc < 0:
            return "AHC amounts can't be negative.", None
        if not offer_items and not request_items and your_ahc == 0 and their_ahc == 0:
            return "That trade is empty — offer something.", None
        # early check on the proposer's side so dead offers never post;
        # execute_trade re-validates everything again at accept time
        user = db.get_user(guild_id, proposer.id)
        if user["wallet"] < your_ahc:
            return f"You don't have **{your_ahc:,}** {CODE} in your wallet.", None
        for item_id, qty in offer_items.items():
            if db.inventory_qty(guild_id, proposer.id, item_id) < qty:
                entry = CATALOG[item_id]
                return f"You don't hold {qty} × {entry['emoji']} **{entry['name']}**.", None
        view = TradeView(guild_id, proposer, target,
                         {"items": offer_items, "ahc": your_ahc},
                         {"items": request_items, "ahc": their_ahc})
        return None, view

    @app_commands.command(name="trade", description="Offer a trade: your items/AHC for a member's items/AHC")
    async def trade(self, interaction: discord.Interaction, member: discord.Member,
                    your_ahc: int = 0, their_ahc: int = 0,
                    your_items: str | None = None, their_items: str | None = None):
        err, view = self.make_offer(interaction.guild_id, interaction.user, member,
                                    your_ahc, their_ahc, your_items, their_items)
        if err:
            await interaction.response.send_message(embed=ui.result(err, refused=True), ephemeral=True)
            return
        await interaction.response.send_message(content=member.mention, embed=view.embed(), view=view)
        view.message = await interaction.original_response()


async def setup(bot: commands.Bot):
    await bot.add_cog(Trading(bot))
