"""Phase 6 RPG: the Discord-facing half of the After Hours RPG add-on.

The game math lives in core/rpg.py (pure logic) and core/rpg_battle.py
(the instant auto-battle engine); the records live in core/db.py's RPG
tables. This cog is only the presentation and the flow: slash commands
under one /rpg group plus shared helpers the prefix layer calls, in the
house pattern (like Shop.purchase / Inventory.inventory_embed) so both
surfaces run exactly the same numbers. The one shared surface with the
rest of the bot is the AHC wallet.
"""
import datetime
import math
import random
import time
from pathlib import Path

import discord
from discord import app_commands
from discord.ext import commands, tasks
from zoneinfo import ZoneInfo

from core import db, ui
from core import rpg as rpg_logic
from core import rpg_battle
from core.config import CONFIG
from core.settings import cfg_for, gate_channel_id, log_gate_bounce

CODE = CONFIG["currency_code"]
CFG = rpg_logic.CFG
ASSETS = Path(__file__).resolve().parent.parent / "assets"
QUEST_RANKS = ["E", "D", "C", "B", "A", "S"]   # S+ is reached through its boss, not a quest


def _now() -> float:
    return time.time()


def _remaining(seconds: float) -> str:
    """A cooldown remainder in house shorthand: 2d 4h, 3h 20m, 5m, 40s."""
    seconds = max(0, int(math.ceil(seconds)))
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    if days:
        return f"{days}d {hours}h"
    if hours:
        return f"{hours}h {minutes}m"
    if minutes:
        return f"{minutes}m"
    return f"{secs}s"


def _char_name(row, owner_name: str | None = None) -> str:
    """A character's display name. The main character carries no roster
    entry (roster_id "main") — it wears its owner's display name, which
    is why callers pass it in; recruited characters take the roster's."""
    if row["is_main"] or row["roster_id"] == "main":
        return owner_name or "Main character"
    entry = rpg_logic.ROSTER.get(row["roster_id"])
    return entry["name"] if entry else row["roster_id"]


def _stat_note(entry: dict) -> str:
    """The short stat line for a gear entry: "+35 ATK", a potion's heal,
    a strength draught's buff — the same wording everywhere it shows."""
    stats = entry.get("stats", {})
    if stats:
        parts = []
        for key, value in stats.items():
            if key == "dmg_pct":
                parts.append(f"+{value}% damage")
            elif key == "crit":
                parts.append(f"+{value}% CRIT")
            else:
                parts.append(f"+{value} {key.upper()}")
        return ", ".join(parts)
    if entry.get("heal"):
        return f"Restores {entry['heal']} HP"
    if entry.get("atk_buff_pct"):
        return f"+{entry['atk_buff_pct']}% ATK for one battle"
    return entry.get("description", "")


def _active_batch(guild_id: int) -> int:
    """The guild's active monster batch: the test override when one is
    set (0 means automatic), else the monthly rotation."""
    raw = db.rpg_server_get(guild_id, "batch_override")
    override = None
    if raw:
        try:
            override = int(raw) or None
        except ValueError:
            override = None
    return rpg_logic.batch_for(override=override)


def _boss_kills(guild_id: int, user_id: int) -> set[str]:
    """The set of boss ids this player has beaten at least once — the
    unlock currency rank_unlocked reads."""
    out = set()
    for boss_id in rpg_logic.BOSSES:
        record = db.rpg_boss_record(guild_id, user_id, boss_id)
        if record is not None and record["count"] > 0:
            out.add(boss_id)
    return out



def _hp_bar(current: float, maximum: float, width: int = 10) -> str:
    """A text HP bar for the system-style embeds: pure block glyphs,
    no emoji (Grimm, 2026-12-06)."""
    if maximum <= 0:
        return "░" * width
    filled = int(round(width * max(0.0, min(1.0, current / maximum))))
    return "█" * filled + "░" * (width - filled)


def _side_power(combatants) -> float:
    """One side's strength for the quest fortune gate: attack leads,
    defense and health back it up."""
    return sum(c.atk * 5 + c.defense * 3 + c.spd + c.max_hp / 10 for c in combatants)


PROFILE_RANKS = ["Novice", "Adventurer", "Veteran", "Elite", "Master", "Legend"]
PROFILE_TIER_COLORS = {1: 0x4C9BE8, 2: 0x7C5CFF, 3: 0xE08A3C,
                       4: 0xC19A3D, 5: 0xFFD700}


def _profile_tier(level: int) -> int:
    """The adventure screen's flash tier (Grimm, 2026-12-06): the
    higher the main character's level, the flashier the profile.
    0: Lv 1-9, 1: 10-19, 2: 20-29, 3: 30-39, 4: 40-49, 5: Lv 50."""
    return min(5, level // 10)


def _sprite_filename(main) -> str:
    """The class sprite file for a main character: plain at low
    levels, silver-framed from tier 2, gold-framed from tier 4."""
    tier = _profile_tier(main["level"])
    suffix = "_gold" if tier >= 4 else "_silver" if tier >= 2 else ""
    return f"{main['class_id']}{suffix}.png"


class StartView(discord.ui.View):
    """The class pick for a brand-new adventurer: three buttons, one
    main character. Only the member who ran /rpg start can pick."""

    def __init__(self, cog, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's beginning — run /rpg start to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    async def _pick(self, interaction: discord.Interaction, class_id: str):
        guild_id, user = interaction.guild_id, interaction.user
        if db.rpg_main_character(guild_id, user.id) is not None:
            await self.cog._ensure_adventurer(interaction.guild, user)
            embeds, _ = self.cog.profile_embeds(guild_id, user)
            await interaction.response.edit_message(
                embeds=embeds, view=None,
                attachments=self.cog.profile_files(guild_id, user.id))
            return
        base_hp = rpg_logic.base_stats(class_id, "common")["hp"]
        db.rpg_create_character(guild_id, user.id, "main", class_id, "common",
                                float(base_hp), is_main=True)
        # Registration grants the Adventurer role (Amendment J).
        await self.cog._ensure_adventurer(interaction.guild, user)
        self.stop()
        embeds, _ = self.cog.profile_embeds(guild_id, user)
        await interaction.response.edit_message(
            embeds=embeds, view=None,
            attachments=self.cog.profile_files(guild_id, user.id))
        await interaction.followup.send(
            embed=self.cog.registration_embed(),
            file=discord.File(ASSETS / "guildmaster.png", filename="guildmaster.png"),
            ephemeral=True)

    @discord.ui.button(label="Warrior", style=discord.ButtonStyle.primary)
    async def warrior(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "warrior")

    @discord.ui.button(label="Assassin", style=discord.ButtonStyle.primary)
    async def assassin(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "assassin")

    @discord.ui.button(label="Mage", style=discord.ButtonStyle.primary)
    async def mage(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._pick(interaction, "mage")


class RecruitView(discord.ui.View):
    """The recruit result's "again" button: one more pull, same price,
    charged and resolved through the cog's shared recruit flow."""

    def __init__(self, cog, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's recruitment — run /rpg recruit to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Recruit again", style=discord.ButtonStyle.primary)
    async def again(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, refused = self.cog.do_recruit(interaction.guild_id, interaction.user)
        if refused:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        await interaction.response.send_message(embed=embed, view=RecruitView(self.cog, self.author_id))


class TitlesView(discord.ui.View):
    """The worn-title picker: one title's buffs run at a time, so the
    select holds every owned title plus a "wear none" row."""

    def __init__(self, cog, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id
        owned = db.rpg_get_titles(guild_id, author_id)
        options = [discord.SelectOption(label="No title worn", value="")]
        for title_id in owned:
            options.append(discord.SelectOption(
                label=rpg_logic.TITLES[title_id]["name"][:100], value=title_id))
        select = discord.ui.Select(placeholder="Pick the title to wear…", options=options[:25])
        select.callback = self._picked
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("These are someone else's titles — run /rpg titles to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    async def _picked(self, interaction: discord.Interaction):
        value = interaction.data["values"][0]
        db.rpg_update_state(interaction.guild_id, interaction.user.id,
                            worn_title=value or None)
        name = rpg_logic.TITLES[value]["name"] if value else None
        text = (f"You now wear the title **{name}**." if name
                else "No title worn. Your party fights unadorned.")
        await interaction.response.edit_message(
            embed=ui.result(text, title="❖ Titles"), view=None)
        self.stop()


class ShopBuyView(discord.ui.View):
    """The shop's buy picker (ephemeral): the open shop's gear in one
    select, priced at today's market. Picking one runs the shared
    purchase, and a vendor aside owed at that lifetime count rides
    along in the same private reply."""

    def __init__(self, cog, guild_id: int, author_id: int, vendor: str = "shopkeeper"):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = author_id
        market = cog._market(guild_id)
        options = []
        for item in cog._gear(guild_id).values():
            if item["vendor"] != vendor:
                continue
            price = rpg_logic.market_price(item["price"], item["category"], market)
            options.append(discord.SelectOption(
                label=f"{item['name']} — {price:,} AHC"[:100], value=item["id"],
                description=_stat_note(item)[:100] or None))
        select = discord.ui.Select(placeholder="Pick an item to buy…", options=options[:25])
        select.callback = self._picked
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's shopping — run /rpg shop to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    async def _picked(self, interaction: discord.Interaction):
        item_id = interaction.data["values"][0]
        text, refused, hint = self.cog.buy_gear(interaction.guild_id, interaction.user.id, item_id)
        if hint is not None:
            line, vendor_name = hint
            text += f"\n\n*{vendor_name} leans in: “{line}”*"
        await interaction.response.edit_message(
            embed=ui.result(text, refused, title="❖ Purchase"), view=None)
        self.stop()


class ShopView(discord.ui.View):
    """Marlow's storefront buttons. The opening embed is public; every
    step after it (buying, the pack) answers privately."""

    def __init__(self, cog, guild_id: int, author_id: int):
        super().__init__(timeout=300)
        self.cog = cog
        self.guild_id = guild_id
        self.author_id = author_id
        self.forge_first = False

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's shopping — run /rpg shop to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Buy", style=discord.ButtonStyle.primary)
    async def buy(self, interaction: discord.Interaction, button: discord.ui.Button):
        vendor = "blacksmith" if self.forge_first else "shopkeeper"
        keeper = "Bram" if self.forge_first else "Marlow"
        await interaction.response.send_message(
            embed=ui.embed(title="❖ What'll it be?",
                           description=f"Pick from {keeper}'s shelves. "
                                       "Prices are today's market prices."),
            view=ShopBuyView(self.cog, interaction.guild_id, interaction.user.id,
                             vendor=vendor),
            ephemeral=True)

    @discord.ui.button(label="The Forge", style=discord.ButtonStyle.secondary)
    async def forge(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.forge_first = not self.forge_first
        button.label = "Shopkeeper" if self.forge_first else "The Forge"
        embed = self.cog.shop_embed(interaction.guild_id, interaction.user.id,
                                    forge_first=self.forge_first)
        await interaction.response.edit_message(
            embed=embed, view=self,
            attachments=self.cog.shop_files(self.forge_first))

    @discord.ui.button(label="Inventory", style=discord.ButtonStyle.secondary)
    async def inventory(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.send_message(
            embed=self.cog.rpg_inventory_embed(interaction.guild_id, interaction.user.id),
            ephemeral=True)

    @discord.ui.button(label="Leave", style=discord.ButtonStyle.danger)
    async def leave(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.stop()
        await interaction.response.edit_message(
            embed=ui.embed(title="❖ Marlow's General Store",
                           description="Marlow nods as you head out. “Mind the road.”"),
            view=None)


class PartyView(discord.ui.View):
    """The party board's slot pickers: one select per unlocked slot.
    Picking a name fills the slot (db keeps a character in one slot
    only); picking "Empty" clears it."""

    def __init__(self, cog, guild_id: int, member):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = member.id
        main = db.rpg_main_character(guild_id, member.id)
        unlocked = rpg_logic.party_slots(main["level"]) if main else 1
        chars = [c for c in db.rpg_get_characters(guild_id, member.id) if not c["is_main"]]
        for slot in (2, 3):
            if slot > unlocked:
                continue
            options = [discord.SelectOption(label="Empty slot", value="0")]
            for c in chars:
                options.append(discord.SelectOption(
                    label=f"{_char_name(c)} — Lv {c['level']} "
                          f"{rpg_logic.CLASSES[c['class_id']]['name']}"[:100],
                    value=str(c["id"])))
            select = discord.ui.Select(
                placeholder=f"Slot {slot} — pick a teammate…", options=options[:25],
                custom_id=f"rpg_party_slot_{slot}")
            select.callback = self._make_callback(slot)
            self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's party — run /rpg party to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    def _make_callback(self, slot: int):
        async def _picked(interaction: discord.Interaction):
            value = interaction.data["values"][0]
            if value == "0":
                db.rpg_clear_party_slot(interaction.guild_id, interaction.user.id, slot)
            else:
                db.rpg_set_party_slot(interaction.guild_id, interaction.user.id,
                                      slot, int(value))
            embed, _ = self.cog.party_embed(interaction.guild_id, interaction.user)
            await interaction.response.edit_message(embed=embed, view=self)
        return _picked


class ProfileView(discord.ui.View):
    """The profile's shortcuts: the roster, the titles, and — for a
    player carrying a certain worn book — the book itself. The book
    button exists only on that player's own profile view; there is no
    other door to it."""

    def __init__(self, cog, guild_id: int, member, diary_owned: bool):
        super().__init__(timeout=300)
        self.cog = cog
        self.author_id = member.id
        if diary_owned:
            book = discord.ui.Button(label="A worn book", style=discord.ButtonStyle.secondary)
            book.callback = self._open_book
            self.add_item(book)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's profile — run /rpg profile to open your own.",
                                refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="Characters", style=discord.ButtonStyle.secondary)
    async def characters(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, _ = self.cog.characters_embed(interaction.guild_id, interaction.user)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @discord.ui.button(label="Titles", style=discord.ButtonStyle.secondary)
    async def titles(self, interaction: discord.Interaction, button: discord.ui.Button):
        embed, refused = self.cog.titles_embed(interaction.guild_id, interaction.user)
        view = None if refused else TitlesView(self.cog, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)

    async def _open_book(self, interaction: discord.Interaction):
        guild_id, user = interaction.guild_id, interaction.user
        state = db.rpg_get_state(guild_id, user.id)
        if not state["diary_owned"] and db.inventory_qty(guild_id, user.id, rpg_logic.DIARY_ITEM) <= 0:
            await interaction.response.send_message(
                embed=ui.result("There is no book here.", refused=True), ephemeral=True)
            return
        db.rpg_update_state(guild_id, user.id, diary_read=1)
        view = DiaryView(self.cog, guild_id, user, interaction.guild, interaction.channel)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)


class DiaryView(discord.ui.View):
    """The worn book, paged privately. Each page renders for THIS
    reader: a passage they have already lived through shows sealed,
    because the tracking was always running, book or no book. The
    last page offers its one action, and the action is whatever the
    reader's road has reached (Amendments D/E/F): a reader who is
    not prepared may venture to the ruins and feed what sleeps
    there; a prepared reader asks the master to open the way (once,
    for the whole server), opens their own gate through the way he
    left, or goes through it to the challenge. Every press re-checks
    everything."""

    GATE_LABELS = {
        "opening": "Ask him to open the way",
        "open_gate": "Open your gate",
        "challenge": "Face what waits below",
    }

    def __init__(self, cog, guild_id: int, member, guild, channel):
        super().__init__(timeout=600)
        self.cog = cog
        self.guild_id = guild_id
        self.member = member
        self.author_id = member.id
        self.guild = guild
        self.channel = channel
        self.pages = rpg_logic.render_diary(cog.diary_snapshot(guild_id, member.id))
        self.action = cog.diary_action(guild_id, member.id)
        self.page = 0
        self._sync_buttons()

    def _sync_buttons(self):
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= len(self.pages) - 1
        on_last = self.page == len(self.pages) - 1
        self.gate_button.label = self.GATE_LABELS.get(self.action, "…")
        show_gate = on_last and self.action in self.GATE_LABELS
        show_ruins = on_last and self.action == "ruins"
        if show_gate and self.gate_button not in self.children:
            self.add_item(self.gate_button)
        elif not show_gate and self.gate_button in self.children:
            self.remove_item(self.gate_button)
        if show_ruins and self.ruins_button not in self.children:
            self.add_item(self.ruins_button)
        elif not show_ruins and self.ruins_button in self.children:
            self.remove_item(self.ruins_button)

    def _refresh(self):
        """Re-read the book and the road after an action changed them."""
        self.pages = rpg_logic.render_diary(
            self.cog.diary_snapshot(self.guild_id, self.member.id))
        self.action = self.cog.diary_action(self.guild_id, self.member.id)
        self.page = min(self.page, len(self.pages) - 1)
        self._sync_buttons()

    def embed(self) -> discord.Embed:
        page = self.pages[self.page]
        embed = ui.embed(title=f"❖ {page['title']}", description=page["body"])
        embed.set_footer(text=f"Page {self.page + 1} of {len(self.pages)} • After Hours")
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("The book does not open for you.", refused=True), ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        self._sync_buttons()
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="…", style=discord.ButtonStyle.danger)
    async def gate_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._gate(interaction)

    @discord.ui.button(label="Venture to the ruins", style=discord.ButtonStyle.secondary)
    async def ruins_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._ruins(interaction)

    def _reader_ok(self) -> bool:
        state = db.rpg_get_state(self.guild_id, self.member.id)
        owned = state["diary_owned"] or db.inventory_qty(
            self.guild_id, self.member.id, rpg_logic.DIARY_ITEM) > 0
        return bool(owned and state["diary_read"])

    async def _gate(self, interaction: discord.Interaction):
        guild_id, user = self.guild_id, self.member
        if not self._reader_ok():
            await interaction.response.send_message(
                embed=ui.result("The words are not yours to speak.", refused=True), ephemeral=True)
            return
        if not self.cog._prepared(guild_id, user.id):
            await interaction.response.send_message(
                embed=ui.result("The circle weighs what you have actually done, and it is not enough yet.",
                                refused=True), ephemeral=True)
            return
        state = db.rpg_get_state(guild_id, user.id)
        if not state["gate_open"]:
            first = db.rpg_server_get(guild_id, "opening_done") is None
            if first:
                db.rpg_server_set(guild_id, "opening_done", "1")
            db.rpg_update_state(guild_id, user.id, gate_open=1)
            self._refresh()
            await interaction.response.edit_message(embed=self.embed(), view=self)
            if first:
                await self.cog._announce_endgame(
                    self.guild, self.channel, None,
                    ui.embed(title="☽ The desk stands empty",
                             description=("The Guild Master rose from his desk, walked down "
                                          "beneath the hall, and opened the sealed way for "
                                          f"{user.mention}. He did not come back up. The way "
                                          "he opened stands open now, for anyone whose book "
                                          "has earned it. No one has taken his chair."),
                             color=ui.ERROR))
                await interaction.followup.send(
                    embed=ui.embed(title="☽ The Opening",
                                   description=("He read your book the way only its writer "
                                                "could, nodded once, and went down. You "
                                                "understand, now, what his soul was the "
                                                "lock of — and what it cost him to turn it. "
                                                "Your gate stands open. When you are ready, "
                                                "face what waits below.")),
                    ephemeral=True)
            else:
                await interaction.followup.send(
                    embed=ui.embed(title="☽ Your gate opens",
                                   description=("The way he left stands open. Your book's "
                                                "rite turns a lock that no longer needs a "
                                                "soul to hold it, and your gate swings "
                                                "wide. When you are ready, face what waits "
                                                "below.")),
                    ephemeral=True)
            return
        await self._challenge(interaction)

    async def _ruins(self, interaction: discord.Interaction):
        guild_id, user = self.guild_id, self.member
        if not self._reader_ok():
            await interaction.response.send_message(
                embed=ui.result("The words are not yours to speak.", refused=True), ephemeral=True)
            return
        if self.cog._prepared(guild_id, user.id):
            await interaction.response.send_message(
                embed=ui.result("You have no need of the ruins' edge — your way is prepared.",
                                refused=True), ephemeral=True)
            return
        now = _now()
        if db.rpg_cooldown_until(guild_id, user.id, "ruins") > now:
            await interaction.response.send_message(
                embed=ui.result("The ruins have had enough of you today. Come back tomorrow.",
                                refused=True), ephemeral=True)
            return
        tomorrow = (datetime.datetime.now(datetime.timezone.utc)
                    + datetime.timedelta(days=1)).replace(
                        hour=0, minute=0, second=0, microsecond=0)
        db.rpg_set_cooldown(guild_id, user.id, "ruins", tomorrow.timestamp())
        self.cog._set_fury(guild_id, self.cog._fury(guild_id) + 1)
        await interaction.response.send_message(
            embed=ui.embed(title="☽ The ruins",
                           description=("You pick your way down without the book's full "
                                        "rite, and the dark lets you come — that is the "
                                        "worst of it. Somewhere below, something vast "
                                        "turns in its sleep, and the quiet that follows "
                                        "you home is heavier than the one you left. You "
                                        "bring back nothing but the feeling of being "
                                        "noticed.")),
            ephemeral=True)

    async def _challenge(self, interaction: discord.Interaction):
        guild_id, user = self.guild_id, self.member
        state = db.rpg_get_state(guild_id, user.id)
        now = _now()
        purged = db.rpg_server_get(guild_id, "dk_first_clear") is not None
        window_note = ""
        if purged:
            cooldown = CFG["dk"]["cooldown_seconds"]
            last = state["dk_last_clear"]
            if last and now - last < cooldown:
                days = math.ceil((last + cooldown - now) / 86400)
                await interaction.response.send_message(
                    embed=ui.result(f"The ground is still closed. It opens again in **{days}** day"
                                    f"{'s' if days != 1 else ''}.", refused=True), ephemeral=True)
                return
        else:
            status, seconds = rpg_logic.window_status(
                state["dk_window_start"], state["dk_lockout_until"], now)
            if status == "locked":
                await interaction.response.send_message(
                    embed=ui.result(f"The way is shut to you. It opens again in "
                                    f"**{_remaining(seconds)}**.", refused=True),
                    ephemeral=True)
                return
            if status == "open":
                window_note = (f"\n\nYour window stands open for "
                               f"**{_remaining(seconds)}** more.")
        fighters, refusal = self.cog.assemble_party(guild_id, user)
        if refusal:
            await interaction.response.send_message(
                embed=ui.result(refusal, refused=True), ephemeral=True)
            return
        if not purged and status == "ready":
            # The window opens with the first real attempt, not before.
            db.rpg_update_state(guild_id, user.id, dk_window_start=now,
                                dk_lockout_until=0)
            window_note = ("\n\nYour window has opened: three days, as many "
                           "attempts as you can stand.")
        await interaction.response.defer(ephemeral=True)
        party = [f["combatant"] for f in fighters]
        rng = random.Random()
        result = rpg_battle.run_battle(party, [rpg_battle.boss_combatant("dk")], rng)
        self.cog.persist_battle(guild_id, user.id, fighters, result)
        self.cog.record_kills(guild_id, user.id, result)
        deaths = self.cog._roll_deaths(guild_id, user.id, fighters, result, rng,
                                       "The Demon King")
        death_text = "\n".join(deaths)
        log_text = "\n".join(result["log"][:8]) or "The dark said nothing."
        if result["winner"] != "party":
            body = (f"You went through your gate, and something answered. It was not "
                    f"a fight you walked away from.\n\n{log_text}{window_note}")
            if death_text:
                body += f"\n\n{death_text}"
            await interaction.followup.send(
                embed=ui.embed(title="☽ The floor closes", description=body),
                ephemeral=True)
            return
        reward = CFG["dk"]["reward_ahc"]
        db.add_wallet(guild_id, user.id, reward, earned=True)
        first = not purged
        if first:
            db.rpg_server_set(guild_id, "dk_first_clear", str(user.id))
            self.cog._set_fury(guild_id, 0)
            db.rpg_close_all_windows(guild_id)
            db.add_inventory(guild_id, user.id, rpg_logic.FRUIT_ITEM)
            db.add_inventory(guild_id, user.id, rpg_logic.CROWN_ITEM)
            db.add_inventory(guild_id, user.id, rpg_logic.SWORD_ITEM)
            for title_id in ("title_hero", "title_dk_slayer"):
                await self.cog.grant_title(self.guild, user, title_id)
        db.rpg_update_state(guild_id, user.id, dk_last_clear=now,
                            dk_window_start=0, dk_lockout_until=0)
        if first:
            announce = ui.embed(
                title="✦ A king has fallen",
                description=(f"{user.mention} went down through their gate to the drowned "
                             f"chapel, and came back. What was banished two hundred years "
                             f"ago has been met again, and beaten — and the attacks end "
                             f"with it, for everyone.\n\n"
                             f"**{rpg_logic.TITLES['title_hero']['name']}** and "
                             f"**{rpg_logic.TITLES['title_dk_slayer']['name']}** are theirs "
                             f"now, the first in this server's history, along with "
                             f"{ui.money(reward)}, the Fruit, the Crown, and a black sword "
                             f"— each of them the only one that will ever exist."),
                color=ui.SUCCESS)
            extra = ("\n\nSomething was left behind in the circle, and it is yours now. "
                     "Some of it will never exist again for anyone else.")
        else:
            announce = ui.embed(
                title="☽ The King has been beaten again",
                description=(f"{user.mention} went down through their gate and "
                             f"prevailed, claiming {ui.money(reward)}."),
                color=ui.SUCCESS)
            extra = ""
        await self.cog._announce_endgame(self.guild, self.channel, user, announce)
        body = (f"You went down, and the floor of the world closed behind him.\n\n"
                f"{log_text}\n\nReward: {ui.money(reward)}.{extra}")
        if death_text:
            body += f"\n\n{death_text}"
        await interaction.followup.send(
            embed=ui.embed(title="☽ It is done", description=body, color=ui.SUCCESS),
            ephemeral=True)


class RPG(commands.GroupCog, group_name="rpg", group_description="Adventure, quests, party and gear"):
    def __init__(self, bot: commands.Bot):
        super().__init__()
        self.bot = bot

    async def cog_load(self):
        self._king_event_loop.start()

    def cog_unload(self):
        self._king_event_loop.cancel()

    # ---------- Amendment J: the RPG channel + the Adventurer role ----------

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """The group gate. Once a guild names an RPG channel, every
        /rpg command runs only there; anywhere else earns a private
        pointer at the channel. Unset means the adventure runs
        anywhere, as it always has. A registered adventurer who
        passes the gate picks up the Adventurer role here — that is
        also the backfill for everyone who registered before the
        role existed."""
        guild = interaction.guild
        if guild is None:
            return True
        channel_id = cfg_for(guild.id).get("rpg_channel_id")
        here = (gate_channel_id(interaction.channel)
                if interaction.channel is not None else interaction.channel_id)
        if channel_id and here != channel_id:
            log_gate_bounce("rpg", guild.id, here, channel_id)
            await interaction.response.send_message(
                embed=ui.result(f"The guild's adventure runs in <#{channel_id}> — "
                                "your quests, party and gear wait for you there.",
                                refused=True), ephemeral=True)
            return False
        await self._ensure_adventurer(guild, interaction.user)
        return True

    async def _ensure_adventurer(self, guild, member) -> None:
        """Grant the Adventurer role to a registered player who does
        not hold it yet. Silent and best-effort: no role configured,
        an unregistered member, or a Discord refusal never breaks
        the command that triggered it."""
        role_id = cfg_for(guild.id).get("rpg_role_id")
        if not role_id or not isinstance(member, discord.Member):
            return
        if any(r.id == role_id for r in member.roles):
            return
        if db.rpg_main_character(guild.id, member.id) is None:
            return
        role = guild.get_role(role_id)
        if role is None:
            return
        try:
            await member.add_roles(role, reason="RPG registration")
        except discord.HTTPException:
            pass

    # ---------- shared helpers: party assembly, battle bookkeeping ----------

    def _rcfg(self, guild_id: int) -> dict:
        """The guild's effective RPG config: the public economy
        (prices, payouts, cooldowns, market, regen) resolves through
        here so /edit overrides apply. Game definitions that are not
        economy values keep coming from rpg_logic's shipped tables."""
        return cfg_for(guild_id)["rpg"]

    def _king_phase_today(self, guild_id: int) -> str:
        """The King's calendar phase for this guild, on the same
        local date the rest of the cog runs on. The attack's clock
        time is Manila's; the phase is the world's, and it is the
        same for every guild until one of them purges him."""
        purged = db.rpg_server_get(guild_id, "dk_first_clear") is not None
        return rpg_logic.king_phase(datetime.date.today(), purged)

    def _market(self, guild_id: int) -> dict:
        market_cfg = self._rcfg(guild_id)["market"]
        if self._king_phase_today(guild_id) == "omen":
            # The omen week: the market swings hard (Amendment F).
            return rpg_logic.market_today(swing_min=rpg_logic.OMEN_SWING[0],
                                          swing_max=rpg_logic.OMEN_SWING[1])
        return rpg_logic.market_today(swing_min=market_cfg["swing_min"],
                                      swing_max=market_cfg["swing_max"])

    def _rank_spec(self, guild_id: int, rank: str) -> dict:
        return self._rcfg(guild_id)["ranks"][rank]

    def _gear(self, guild_id: int) -> dict:
        """The guild's gear table by id: shipped entries with that
        server's base prices applied."""
        return {g["id"]: g for g in self._rcfg(guild_id)["gear"]}

    def _stats(self, guild_id: int, user_id: int, row, worn_title: str | None) -> dict:
        equipment = db.rpg_get_equipment(guild_id, user_id, row["id"])
        char = {"class_id": row["class_id"], "rarity": row["rarity"],
                "level": row["level"], "fruit": row["fruit"]}
        return rpg_logic.character_stats(char, equipment, worn_title)

    def _current_hp(self, guild_id: int, row, max_hp: int, now: float) -> float:
        regen = self._rcfg(guild_id)["regen_pct_per_minute"] / 100
        return rpg_logic.effective_hp(row["hp"], row["hp_at"], max_hp, now, regen)

    def assemble_party(self, guild_id: int, member):
        """Build the fighting party: (fighters, refusal). Each fighter is
        {row, name, stats, combatant} with the combatant's HP set to the
        character's CURRENT hp (regen folded in) — the battle factory
        starts everyone full, so the cog overrides it here. A character
        at 0 effective HP sits the fight out; if that is the MAIN
        character, the fight itself is refused. Sat-out rows are never
        written back (see persist_battle)."""
        user_id = member.id
        main = db.rpg_main_character(guild_id, user_id)
        if main is None:
            return None, "You have no main character yet. Start with /rpg start."
        dead = self._revive_due(guild_id, user_id)
        main = db.rpg_main_character(guild_id, user_id)
        if main["id"] in dead:
            return None, (f"**{_char_name(main, member.display_name)}** is dead. "
                          f"They return in **{_remaining(dead[main['id']])}**.")
        state = db.rpg_get_state(guild_id, user_id)
        worn = state["worn_title"]
        now = _now()
        slots = rpg_logic.party_slots(main["level"])
        party_map = db.rpg_get_party(guild_id, user_id)
        rows = [main]
        for slot in (2, 3):
            if slot <= slots and slot in party_map:
                row = db.rpg_get_character(party_map[slot])
                if row is not None and row["guild_id"] == guild_id and row["user_id"] == user_id:
                    rows.append(row)
        fighters = []
        for row in rows:
            if row["id"] in dead:
                continue  # the dead do not fight, and do not regen
            stats = self._stats(guild_id, user_id, row, worn)
            current = self._current_hp(guild_id, row, stats["hp"], now)
            if current <= 0:
                if row["is_main"]:
                    return None, (f"**{_char_name(row, member.display_name)}** is too hurt to fight. "
                                  f"Rest a while (HP returns over time) or use a potion with /rpg use.")
                continue
            combatant = rpg_battle.party_combatant(
                _char_name(row, member.display_name), row["class_id"], stats,
                row["id"], atk_buff_pct=row["atk_buff"])
            combatant.hp = float(current)
            # Death's Drain rides on the one sword that carries it:
            # the wielder heals for a cut of every wound they deal.
            equipment = db.rpg_get_equipment(guild_id, user_id, row["id"])
            if equipment.get("weapon") == rpg_logic.SWORD_ITEM:
                combatant.effects.append(
                    rpg_battle.LifeDrain(rpg_logic.SWORD_DRAIN_PCT))
            fighters.append({"row": row, "name": combatant.name, "stats": stats,
                             "combatant": combatant})
        return fighters, None

    def persist_battle(self, guild_id: int, user_id: int, fighters, result) -> None:
        """Write a finished battle back: fighters keep the HP the engine
        left them with (hp_at restarts their regen clock) and their
        strength buff is spent. Characters who sat out are not in
        `fighters`, so their stored rows stay exactly as they were."""
        now = _now()
        for fighter in fighters:
            char_id = fighter["row"]["id"]
            hp = result["party_hp"].get(char_id)
            if hp is None:
                continue
            db.rpg_update_character(char_id, hp=float(hp), hp_at=now, atk_buff=0)

    # ---------- death & resurrection (Amendments G/H/I) ----------

    def _revive_due(self, guild_id: int, user_id: int) -> dict[int, float]:
        """Bring back every character whose five hours have passed
        (full health, exactly as promised) and report the rest:
        {char_id: seconds until they return}. Death needs no
        scheduler — wherever the game next touches the roster, the
        due returns happen and the still-dead are known. While dead
        a character does not regen: their stored HP stays 0 and this
        map is what every reader checks before trusting it."""
        now = _now()
        state = db.rpg_get_state(guild_id, user_id)
        still_dead = {}
        for row in db.rpg_get_characters(guild_id, user_id):
            if not row["died_at"]:
                continue
            remaining = rpg_logic.death_returns_in(row["died_at"], now)
            if remaining > 0:
                still_dead[row["id"]] = remaining
                continue
            stats = self._stats(guild_id, user_id, row, state["worn_title"])
            db.rpg_update_character(row["id"], hp=float(stats["hp"]),
                                    hp_at=now, died_at=0)
        return still_dead

    def _roll_deaths(self, guild_id, user_id, fighters, result, rng,
                     lead_enemy: str) -> list[str]:
        """The death die for everyone who ended the fight at 0 HP,
        win or lose: the bottom face takes the character (died_at
        stamps, the five-hour clock starts), anything else is an
        ordinary knockout. Returns the report lines — who died, how,
        and by whom (Amendment I). The roll itself is never shown."""
        now = _now()
        downed_by = result.get("downed_by", {})
        lines = []
        for fighter in fighters:
            char_id = fighter["row"]["id"]
            if result["party_hp"].get(char_id, 1) > 0:
                continue
            if not rpg_logic.death_roll_kills(
                    rng.randint(1, rpg_logic.DEATH_DIE_FACES)):
                continue
            db.rpg_update_character(char_id, hp=0.0, hp_at=now, died_at=now)
            killer = downed_by.get(char_id) or lead_enemy
            cause = rpg_logic.quest_death_cause(rng, killer)
            lines.append(f"☠ **{fighter['name']}** {cause} "
                         f"They return in **{_remaining(rpg_logic.RESURRECT_SECONDS)}**.")
        return lines

    def record_kills(self, guild_id: int, user_id: int, result) -> None:
        """Count the fallen: only plain monsters carry an (int slot, int
        batch) ref; boss refs are strings and summoned adds have none,
        so both are skipped here (boss kills have their own table)."""
        for enemy in result["enemies"]:
            if not enemy["dead"]:
                continue
            ref = enemy["ref"]
            if isinstance(ref, (tuple, list)) and len(ref) == 2 \
                    and isinstance(ref[0], int) and isinstance(ref[1], int):
                db.rpg_add_kill(guild_id, user_id, batch=ref[1], slot=ref[0])

    # ---------- the endgame: gates, windows, the King (Amendments D/E/F) ----------

    def _fury(self, guild_id: int) -> int:
        raw = db.rpg_server_get(guild_id, "fury")
        return int(raw) if raw and raw.lstrip("-").isdigit() else 0

    def _set_fury(self, guild_id: int, value: int) -> None:
        db.rpg_server_set(guild_id, "fury",
                          str(max(0, min(rpg_logic.FURY_MAX, value))))

    def _prepared(self, guild_id: int, user_id: int) -> bool:
        """All six gates sealed for this player — the book's own
        readiness flag, checked fresh at every endgame action."""
        return all(rpg_logic.gate_status(
            self.diary_snapshot(guild_id, user_id)).values())

    def _endgame_channel(self, guild, fallback):
        """Where endgame announcements land: the guild's RPG channel
        when one is set (Amendment J), else the channel at hand."""
        if guild is not None:
            channel_id = cfg_for(guild.id).get("rpg_channel_id")
            if channel_id:
                channel = guild.get_channel(channel_id)
                if channel is not None:
                    return channel
        return fallback

    async def _announce_endgame(self, guild, fallback, member, embed) -> None:
        channel = self._endgame_channel(guild, fallback)
        if channel is None:
            return
        try:
            await channel.send(content=member.mention if member else None,
                               embed=embed)
        except discord.HTTPException:
            pass

    def diary_action(self, guild_id: int, user_id: int) -> str:
        """What the book's last page offers this reader right now:
        "opening" (prepared, no gate yet, and the master still
        lives), "open_gate" (prepared, no gate, the way already
        stands open), "challenge" (their gate is open), or "ruins"
        (not prepared — the ruins will have them instead)."""
        state = db.rpg_get_state(guild_id, user_id)
        if not self._prepared(guild_id, user_id):
            return "ruins"
        if state["gate_open"]:
            return "challenge"
        if db.rpg_server_get(guild_id, "opening_done"):
            return "open_gate"
        return "opening"

    # ---------- the attack event: omen, waves, withdrawal (Amendments F/G/I/J) ----------

    WAVE_LINES = [
        "The ground opens beneath the town, and he comes with the dark.",
        "He comes again, closer. The hall's candles lean away from the doors.",
        "Halfway through his anger now, and the strikes have stopped pretending to be weather.",
        "The fourth wave. The guild hall is a triage of the lucky.",
        "The last wave. Whatever is still standing, he means to finish.",
    ]

    def _strike_wave(self, guild_id: int, wave: int, rng):
        """Resolve one attack wave against every adventurer in the
        guild. Returns (fallen, stats): fallen maps user_id ->
        [(char_id, class_id, cause)] for the players who lost
        someone; the deaths are written as they land (died_at
        stamps, so a later wave cannot strike the already dead).
        Pure bookkeeping — the caller posts the news."""
        now = _now()
        fury = self._fury(guild_id)
        plans = {}
        standing = 0
        for user_id in db.rpg_players(guild_id):
            self._revive_due(guild_id, user_id)
            main = db.rpg_main_character(guild_id, user_id)
            if main is None:
                continue
            slots = rpg_logic.party_slots(main["level"])
            party_map = db.rpg_get_party(guild_id, user_id)
            rows = [main]
            for slot in (2, 3):
                if slot <= slots and slot in party_map:
                    row = db.rpg_get_character(party_map[slot])
                    if row is not None:
                        rows.append(row)
            alive = [r for r in rows if not r["died_at"]]
            if not alive:
                continue
            standing += 1
            take = rpg_logic.strike_outcome(rng, wave, fury)
            if take == 0:
                continue
            victims = alive if take < 0 else rng.sample(
                alive, min(take, len(alive)))
            plans[user_id] = (victims, len(alive))
        total = sum(len(v) for v, _ in plans.values())
        causes = iter(rpg_logic.king_death_causes(rng, total)) if total else iter(())
        fallen = {}
        for user_id, (victims, _) in plans.items():
            entries = []
            for row in victims:
                db.rpg_update_character(row["id"], hp=0.0, hp_at=now, died_at=now)
                entries.append((row["id"], row["class_id"], next(causes)))
            fallen[user_id] = entries
        # A wipe: everyone who stood was struck, and no one who was
        # struck kept a single character standing.
        wiped = bool(plans) and standing == len(plans) and all(
            len(victims) == alive_count
            for victims, alive_count in plans.values())
        stats = {"players_hit": len(plans), "deaths": total,
                 "standing": standing, "wiped": wiped}
        return fallen, stats

    async def _post_wave(self, guild, channel, wave: int, fallen, stats) -> None:
        """One wave's news in the RPG channel: the wave message (the
        Adventurer role is pinged on the first wave only), then one
        death card per victim, player mentioned, corpse sprites
        attached (Amendments I + J)."""
        role_id = cfg_for(guild.id).get("rpg_role_id")
        role = guild.get_role(role_id) if role_id else None
        if stats["deaths"] == 0:
            report = "The wave breaks over the guild, and no one falls. This time."
        elif stats["wiped"]:
            report = (f"**{stats['deaths']}** adventurers fall, and every party in "
                      "the guild is down. The server stands wiped.")
        else:
            report = (f"**{stats['deaths']}** adventurer"
                      f"{'s' if stats['deaths'] != 1 else ''} fall.")
            if stats["players_hit"] > 1:
                report = (report[:-1]
                          + f" across {stats['players_hit']} parties.")
        embed = ui.embed(title=f"☽ The Demon King strikes — wave {wave} of 5",
                         description=f"{self.WAVE_LINES[wave - 1]}\n\n{report}",
                         color=ui.ERROR)
        try:
            await channel.send(content=role.mention if (wave == 1 and role) else None,
                               embed=embed)
        except discord.HTTPException:
            pass
        for user_id, entries in fallen.items():
            member = guild.get_member(user_id)
            lines, files = [], []
            for char_id, class_id, cause in entries:
                row = db.rpg_get_character(char_id)
                name = _char_name(row, member.display_name if member else None)
                lines.append(f"☠ **{name}** {cause}\n"
                             f"*Slain by the Demon King. They return in "
                             f"{_remaining(rpg_logic.RESURRECT_SECONDS)}.*")
                fname = f"{class_id}_corpse.png"
                files.append(discord.File(ASSETS / fname, filename=fname))
            card = ui.embed(title="☽ The wave found you",
                            description="\n\n".join(lines)[:4000], color=ui.ERROR)
            if files:
                card.set_image(url=f"attachment://{files[0].filename}")
            try:
                await channel.send(content=member.mention if member else None,
                                   embed=card, files=files)
            except discord.HTTPException:
                pass

    @tasks.loop(minutes=1)
    async def _king_event_loop(self):
        now_m = datetime.datetime.now(ZoneInfo("Asia/Manila"))
        day = now_m.date()
        for guild in list(self.bot.guilds):
            try:
                await self._king_event_tick(guild, day, now_m)
            except Exception:
                import traceback
                traceback.print_exc()

    @_king_event_loop.before_loop
    async def _king_event_wait(self):
        await self.bot.wait_until_ready()

    async def _king_event_tick(self, guild, day, now_m) -> None:
        """One scheduler pass for one guild. Everything lands in the
        RPG channel (Amendment J); a guild with none set simply does
        not hold the event. Every firing is marked in rpg_server
        BEFORE it posts, so a restart can never double-fire a wave —
        a lost message is the cheap failure, a doubled one is not."""
        channel_id = cfg_for(guild.id).get("rpg_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if channel is None:
            return
        purged = db.rpg_server_get(guild.id, "dk_first_clear") is not None
        phase = rpg_logic.king_phase(day, purged)
        if phase == "omen":
            omen_start = rpg_logic.next_attack_day(day) - datetime.timedelta(days=7)
            key = f"omen:{omen_start.isoformat()}"
            if db.rpg_server_get(guild.id, key) is None:
                db.rpg_server_set(guild.id, key, "1")
                await channel.send(embed=ui.embed(
                    title="☽ An omen week",
                    description=("The market has gone strange, and the monsters on "
                                 "the board are wrong: stronger than they should "
                                 "be, and carrying more than they should. The "
                                 "guild has a word for a week like this, and the "
                                 "word is a warning. He is coming."),
                    color=ui.ERROR))
            return
        if phase != "attack":
            return
        minutes = now_m.hour * 60 + now_m.minute
        start = rpg_logic.ATTACK_HOUR_MANILA * 60
        for wave in range(1, rpg_logic.ATTACK_WAVES + 1):
            key = f"attack:{day.isoformat()}:w{wave}"
            if minutes >= start + (wave - 1) * 2 \
                    and db.rpg_server_get(guild.id, key) is None:
                db.rpg_server_set(guild.id, key, "1")
                fallen, stats = self._strike_wave(guild.id, wave, random.Random())
                await self._post_wave(guild, channel, wave, fallen, stats)
        close_key = f"attack:{day.isoformat()}:closed"
        if minutes >= start + 2 * rpg_logic.ATTACK_WAVES \
                and db.rpg_server_get(guild.id, close_key) is None:
            db.rpg_server_set(guild.id, close_key, "1")
            role_id = cfg_for(guild.id).get("rpg_role_id")
            role = guild.get_role(role_id) if role_id else None
            content = "The Demon King has returned to his realm."
            if role is not None:
                content = f"{role.mention}\n{content}"
            await channel.send(content=content)

    def grant_exp(self, guild_id: int, user_id: int, fighters, amount: int) -> list[str]:
        """Give every fighter the same EXP, with the worn title's EXP
        bonus folded in. A level-up heals that character to its new
        max — growth is the one free heal in the game. Returns the
        level-up lines for the result embed."""
        state = db.rpg_get_state(guild_id, user_id)
        buff = rpg_logic.title_buff(state["worn_title"])
        exp_pct = buff.get("exp_pct", 0)
        if exp_pct:
            amount = round(amount * (1 + exp_pct / 100))
        lines = []
        for fighter in fighters:
            row = db.rpg_get_character(fighter["row"]["id"])
            if row is None:
                continue
            new_level, new_xp, gained = rpg_logic.add_xp(row["level"], row["xp"], amount)
            fields = {"level": new_level, "xp": new_xp}
            if gained:
                char = {"class_id": row["class_id"], "rarity": row["rarity"],
                        "level": new_level, "fruit": row["fruit"]}
                equipment = db.rpg_get_equipment(guild_id, user_id, row["id"])
                stats = rpg_logic.character_stats(char, equipment, state["worn_title"])
                fields["hp"] = float(stats["hp"])
                fields["hp_at"] = _now()
                lines.append(f"✦ **{fighter['name']}** reached level **{new_level}** (healed to full).")
            db.rpg_update_character(row["id"], **fields)
        return lines

    async def grant_title(self, guild, member, title_id: str) -> bool:
        """Record a title and hand out its Discord role: a role named
        exactly the title, found or created on the spot (the levels
        cog's role-by-name pattern). Returns True only when the title
        is newly earned; a missing permission is swallowed — the title
        itself is already recorded either way."""
        newly = db.rpg_add_title(guild.id, member.id, title_id)
        if not newly or guild is None:
            return newly
        try:
            name = rpg_logic.TITLES[title_id]["name"]
            role = discord.utils.get(guild.roles, name=name)
            if role is None:
                role = await guild.create_role(name=name, reason="RPG title earned")
            if role not in getattr(member, "roles", []):
                await member.add_roles(role)
        except (discord.Forbidden, discord.HTTPException, AttributeError):
            pass
        return newly

    def _battle_embed(self, title: str, result, fighters, reward_lines) -> discord.Embed:
        """The one battle report shape: outcome, rounds, the key log
        lines, the rewards, and where the party's HP landed."""
        won = result["winner"] == "party"
        embed = ui.embed(title=title, color=ui.SUCCESS if won else ui.ERROR)
        log = result["log"][:8]
        if log:
            embed.add_field(name="WHAT HAPPENED", value="\n".join(log)[:1024], inline=False)
        embed.add_field(name="ROUNDS", value=f"**{result['rounds']}**", inline=True)
        hp_lines = []
        for fighter in fighters:
            hp = result["party_hp"].get(fighter["row"]["id"], 0)
            mark = " — **DOWN**" if hp <= 0 else ""
            hp_lines.append(f"**{fighter['name']}** `{_hp_bar(hp, fighter['stats']['hp'])}` "
                            f"{int(round(hp)):,} / {fighter['stats']['hp']:,} HP{mark}")
        embed.add_field(name="PARTY STATUS", value="\n".join(hp_lines)[:1024], inline=False)
        if reward_lines:
            embed.add_field(name="REWARDS", value="\n".join(f"▸ {line}" for line in reward_lines)[:1024], inline=False)
        return embed

    def diary_snapshot(self, guild_id: int, user_id: int) -> dict:
        """The progress snapshot the worn book renders from. Kills were
        tracked silently from the start, so a reader can find passages
        already sealed on their first opening."""
        dragon = db.rpg_boss_record(guild_id, user_id, "dragon")
        chars = db.rpg_get_characters(guild_id, user_id)
        equipped = set()
        for char in chars:
            equipped.update(db.rpg_get_equipment(guild_id, user_id, char["id"]).values())

        def owns(item_id):
            return db.inventory_qty(guild_id, user_id, item_id) > 0 or item_id in equipped

        return {
            "slime_kills": db.rpg_kill_count(guild_id, user_id, batch=1, slot=1),
            "batch2_kills": db.rpg_kill_count(guild_id, user_id, batch=2),
            "batch3_kills": db.rpg_kill_count(guild_id, user_id, batch=3),
            "dragon_kills": int(dragon["count"]) if dragon else 0,
            "knight_sword": owns(rpg_logic.KNIGHT_SWORD),
            "knight_armor": owns(rpg_logic.KNIGHT_ARMOR),
            "epic_companion": any(c["rarity"] in ("epic", "legendary") for c in chars),
        }

    # ---------- shared flows: start / profile / roster / party ----------

    def start_payload(self, guild_id: int, member):
        """(embeds, view): an existing adventurer gets their two-card
        profile; a new one gets the class pick."""
        if db.rpg_main_character(guild_id, member.id) is not None:
            embeds, _ = self.profile_embeds(guild_id, member)
            state = db.rpg_get_state(guild_id, member.id)
            return embeds, ProfileView(self, guild_id, member, bool(state["diary_owned"]))
        embed = ui.embed(title="✦ Begin your adventure",
                         description="Every legend in the guild starts as one of three. "
                                     "Pick the class your main character will carry.")
        for class_id, spec in rpg_logic.CLASSES.items():
            embed.add_field(
                name=spec["name"],
                value=(f"HP **{spec['hp']}** · ATK **{spec['atk']}** · DEF **{spec['def']}** · "
                       f"SPD **{spec['spd']}** · CRIT **{spec['crit']}%**"),
                inline=True)
        return [embed], StartView(self, member.id)

    def profile_embed(self, guild_id: int, member):
        """(embed, refused): the adventure screen, system-style
        (Grimm, 2026-12-06): the main character's class sprite as the
        thumbnail, class/level/title as the head line, a monospace
        STATUS block (HP and XP as bars, combat stats in one row), a
        ===== rule, then the fighting party with HP bars. Shared by
        /rpg profile, /rpg start (returning players) and the prefix
        command; callers attach both pictures (profile_files())."""
        main = db.rpg_main_character(guild_id, member.id)
        if main is None:
            return ui.result("You have no main character yet. Start with /rpg start.",
                             refused=True), True
        state = db.rpg_get_state(guild_id, member.id)
        worn = state["worn_title"]
        now = _now()
        dead = self._revive_due(guild_id, member.id)
        main = db.rpg_main_character(guild_id, member.id)
        stats = self._stats(guild_id, member.id, main, worn)
        current = 0.0 if main["id"] in dead else self._current_hp(
            guild_id, main, stats["hp"], now)
        user = db.get_user(guild_id, member.id)
        tier = _profile_tier(main["level"])
        glyph = "★" if tier >= 4 else "❖" if tier >= 2 else "✦"
        embed = ui.embed(title=f"{glyph} {member.display_name}'s adventure")
        if tier >= 1:
            embed.color = discord.Color(PROFILE_TIER_COLORS[tier])
        embed.set_thumbnail(url=f"attachment://{_sprite_filename(main)}")
        title_name = rpg_logic.TITLES[worn]["name"] if worn and worn in rpg_logic.TITLES else None
        head = (f"**{rpg_logic.CLASSES[main['class_id']]['name']}** · "
                f"Lv **{main['level']}** · {PROFILE_RANKS[tier]}")
        if title_name:
            head += f" · ❖ {title_name}"
        embed.description = head
        xp_need = rpg_logic.xp_to_next(main["level"])
        status_lines = [
            f"HP {_hp_bar(current, stats['hp'], 6)} {int(round(current)):,}/{stats['hp']:,}",
            f"XP {_hp_bar(main['xp'], xp_need, 6)} {main['xp']:,}/{xp_need:,}",
            f"ATK {stats['atk']} · DEF {stats['def']}",
            f"SPD {stats['spd']} · CRIT {stats['crit']}%",
        ]
        if tier >= 3:
            power = stats["atk"] + stats["def"] + stats["spd"] \
                + stats["crit"] * 5 + stats["hp"] // 10
            status_lines.append(f"PWR {power:,}")
        if main["id"] in dead:
            status_lines.append(f"☠ DEAD — returns in {_remaining(dead[main['id']])}")
        status = "\n".join(status_lines)
        embed.add_field(name="★ STATUS" if tier >= 4 else "❖ STATUS",
                        value=f"```\n{status}\n```", inline=False)
        divider = ("★ ════════════ ★" if tier >= 4 else
                   "❖ ════════════ ❖" if tier >= 2 else "════════════════")
        embed.add_field(name=divider, value="​", inline=False)
        if tier >= 5:
            embed.set_footer(text="★ MAX LEVEL · LEGEND ★ • After Hours")
        fighters, refusal = self.assemble_party(guild_id, member)
        lines = []
        if fighters:
            for fighter in fighters:
                row = fighter["row"]
                hp = fighter["combatant"].hp
                lines.append(f"**{fighter['name']}** — Lv {row['level']} "
                             f"{rpg_logic.CLASSES[row['class_id']]['name']}\n"
                             f"`{_hp_bar(hp, fighter['stats']['hp'], 6)}` "
                             f"{int(round(hp)):,}/{fighter['stats']['hp']:,} HP")
        party_map = db.rpg_get_party(guild_id, member.id)
        slots = rpg_logic.party_slots(main["level"])
        has_empty = False
        for slot in (2, 3):
            if slot > slots:
                lines.append(f"Slot {slot} — locked · Lv "
                             f"{20 if slot == 2 else 40}")
            elif slot not in party_map:
                has_empty = True
                lines.append(f"Slot {slot} — empty")
        if has_empty:
            lines.append("Party setup: /rpg party")
        if lines:
            embed.add_field(name="★ PARTY" if tier >= 4 else "❖ PARTY",
                            value="\n".join(lines)[:1024], inline=False)
        embed.add_field(name="❖ WALLET", value=ui.money(user["wallet"]), inline=False)
        return embed, False

    def characters_embed(self, guild_id: int, member):
        """(embed, refused): the whole roster with levels and gear."""
        chars = db.rpg_get_characters(guild_id, member.id)
        if not chars:
            return ui.result("You have no characters yet. Start with /rpg start.",
                             refused=True), True
        state = db.rpg_get_state(guild_id, member.id)
        dead = self._revive_due(guild_id, member.id)
        chars = db.rpg_get_characters(guild_id, member.id)
        now = _now()
        embed = ui.embed(title=f"❖ {member.display_name}'s characters")
        for row in chars:
            stats = self._stats(guild_id, member.id, row, state["worn_title"])
            equipment = db.rpg_get_equipment(guild_id, member.id, row["id"])
            gear_text = ", ".join(
                (rpg_logic.GEAR.get(i) or rpg_logic.SPECIAL_ITEMS.get(i) or {}).get("name", i)
                for i in equipment.values()) or "no gear"
            tag = " ★ main" if row["is_main"] else ""
            if row["id"] in dead:
                hp_line = f"☠ **Dead** — returns in **{_remaining(dead[row['id']])}**"
            else:
                current = self._current_hp(guild_id, row, stats["hp"], now)
                hp_line = (f"HP `{_hp_bar(current, stats['hp'])}` "
                           f"**{int(round(current)):,}** / {stats['hp']:,}")
            embed.add_field(
                name=f"{_char_name(row, member.display_name)}{tag}",
                value=(f"{rpg_logic.CLASSES[row['class_id']]['name']} · "
                       f"{row['rarity'].capitalize()} · Lv **{row['level']}**\n"
                       f"{hp_line} · {gear_text}"),
                inline=False)
        return embed, False

    def party_embed(self, guild_id: int, member):
        """(embed, refused): who fights, and which slots are still
        locked or empty."""
        main = db.rpg_main_character(guild_id, member.id)
        if main is None:
            return ui.result("You have no main character yet. Start with /rpg start.",
                             refused=True), True
        dead = self._revive_due(guild_id, member.id)
        main = db.rpg_main_character(guild_id, member.id)
        slots = rpg_logic.party_slots(main["level"])
        party_map = db.rpg_get_party(guild_id, member.id)
        embed = ui.embed(title="❖ Your party",
                         description=f"Main level **{main['level']}** — **{slots}** party slot"
                                     f"{'s' if slots != 1 else ''} unlocked "
                                     f"(slot 2 at level 20, slot 3 at level 40).")
        main_value = f"**{_char_name(main, member.display_name)}** — Lv {main['level']}"
        if main["id"] in dead:
            main_value += f" · ☠ dead, returns in **{_remaining(dead[main['id']])}**"
        embed.add_field(name="Main", value=main_value, inline=False)
        for slot in (2, 3):
            if slot > slots:
                value = f"Locked until main level {20 if slot == 2 else 40}."
            elif slot in party_map:
                row = db.rpg_get_character(party_map[slot])
                value = (f"**{_char_name(row, member.display_name)}** — Lv {row['level']} "
                         f"{rpg_logic.CLASSES[row['class_id']]['name']}"
                         + (f" · ☠ dead, returns in **{_remaining(dead[row['id']])}**"
                            if row["id"] in dead else "")
                         if row is not None else "Empty.")
            else:
                value = "Empty. Pick a teammate below, or recruit one with /rpg recruit."
            embed.add_field(name=f"Slot {slot}", value=value, inline=False)
        return embed, False

    # ---------- shared flows: recruit / quest / boss ----------

    def do_recruit(self, guild_id: int, member):
        """(embed, refused): one recruitment pull. The pity counter in
        rpg_state is the pull's memory; a duplicate does not mint a
        second copy, it feeds the original EXP instead."""
        user_id = member.id
        if db.rpg_main_character(guild_id, user_id) is None:
            return ui.result("Start your adventure first with /rpg start.", refused=True), True
        rcfg = self._rcfg(guild_id)
        cost = rcfg["recruit_cost"]
        user = db.get_user(guild_id, user_id)
        if user["wallet"] < cost:
            return ui.result(f"Recruitment costs {ui.money(cost)} — you have "
                             f"**{user['wallet']:,}** {CODE}.", refused=True), True
        db.add_wallet(guild_id, user_id, -cost)
        state = db.rpg_get_state(guild_id, user_id)
        entry, new_pity, forced = rpg_logic.roll_recruit(
            random.Random(), state["pity"],
            pity_pulls=rcfg["recruit_pity_pulls"], rarities=rcfg["rarities"])
        db.rpg_update_state(guild_id, user_id, pity=new_pity)
        existing = db.rpg_find_character(guild_id, user_id, entry["id"])
        embed = ui.embed(title="❖ Recruitment")
        if existing is not None:
            amount = rpg_logic.dup_exp(entry["rarity"], rcfg["rarities"])
            new_level, new_xp, gained = rpg_logic.add_xp(existing["level"], existing["xp"], amount)
            fields = {"level": new_level, "xp": new_xp}
            if gained:
                stats = self._stats(guild_id, user_id,
                                    {**dict(existing), "level": new_level}, state["worn_title"])
                fields["hp"] = float(stats["hp"])
                fields["hp_at"] = _now()
            db.rpg_update_character(existing["id"], **fields)
            embed.description = (f"The guild sends **{entry['name']}** again — a familiar face. "
                                 f"No second copy joins; instead they train, gaining "
                                 f"**{amount:,}** EXP (now level **{new_level}**).")
        else:
            base_hp = rpg_logic.base_stats(entry["class"], entry["rarity"])["hp"]
            db.rpg_create_character(guild_id, user_id, entry["id"], entry["class"],
                                    entry["rarity"], float(base_hp))
            embed.description = (f"**{entry['name']}** joins your roster — a "
                                 f"**{entry['rarity'].capitalize()}** "
                                 f"{rpg_logic.CLASSES[entry['class']]['name']} at level 1. "
                                 f"Field them with /rpg party once a slot is open.")
        if forced:
            embed.add_field(name="The guildmaster's word",
                            value="Enough dry pulls. This one was guaranteed to be worth it.",
                            inline=False)
        embed.add_field(name="Cost", value=ui.money(cost), inline=True)
        embed.add_field(name="Wallet", value=ui.money(db.get_user(guild_id, user_id)["wallet"]),
                        inline=True)
        return embed, False

    def do_quest(self, guild_id: int, member, rank: str):
        """(embed, refused): one guild quest. The attempt stamps the
        rank cooldown up front; a defeat rewrites it to half and pays
        a quarter of the EXP as consolation, with no AHC. A won fight
        still faces the fortune gate (quests only, never bosses): a
        hidden d6 weighted by the strength matchup, and every defeat
        at the rank adds a face to the next roll until the clear is
        guaranteed."""
        user_id = member.id
        main = db.rpg_main_character(guild_id, user_id)
        if main is None:
            return ui.result("You have no main character yet. Start with /rpg start.",
                             refused=True), True
        spec = self._rank_spec(guild_id, rank)
        unlocked, why = rpg_logic.rank_unlocked(main["level"], rank, _boss_kills(guild_id, user_id))
        if not unlocked:
            return ui.result(f"Rank {rank} is locked: {why}.", refused=True), True
        now = _now()
        key = f"quest:{rank}"
        until = db.rpg_cooldown_until(guild_id, user_id, key)
        if until > now:
            return ui.result(f"Rank {rank} quests are recharging. Back in **{_remaining(until - now)}**.",
                             refused=True), True
        fighters, refusal = self.assemble_party(guild_id, member)
        if refusal:
            return ui.result(refusal, refused=True), True
        db.rpg_set_cooldown(guild_id, user_id, key, now + spec["cooldown"])
        rng = random.Random()
        batch = _active_batch(guild_id)
        size = rng.randint(spec["size"][0], spec["size"][1])
        specs = [rpg_logic.enemy_for(batch, rng.choice(spec["slots"]))
                 for _ in range(size)]
        omen = self._king_phase_today(guild_id) == "omen"
        if omen:
            # Omen week: the monsters spawn wrong — stronger, and
            # (in the win branch below) richer (Amendment F).
            mult = rpg_logic.omen_stat_multiplier(self._fury(guild_id))
            specs = [dict(e, hp=round(e["hp"] * mult), atk=round(e["atk"] * mult))
                     for e in specs]
        enemies = [rpg_battle.enemy_combatant(e) for e in specs]
        result = rpg_battle.run_battle([f["combatant"] for f in fighters], enemies, rng)
        if result["winner"] == "party":
            faces = rpg_logic.quest_win_faces(
                _side_power([f["combatant"] for f in fighters]), _side_power(enemies),
                db.rpg_quest_losses(guild_id, user_id, rank))
            if rng.randint(1, 6) > faces:
                result = dict(result, winner="enemy", log=[
                    "✦ Victory was in hand — then the fight turned, "
                    "and the party was driven back."])
        self.persist_battle(guild_id, user_id, fighters, result)
        self.record_kills(guild_id, user_id, result)
        enemy_names = ", ".join(e["name"] for e in result["enemies"])
        if result["winner"] == "party":
            payout = int(round(rng.randint(spec["pay"][0], spec["pay"][1])
                               * self._market(guild_id)["index"]))
            if omen:
                payout = int(round(payout * rpg_logic.OMEN_PAY_MULTIPLIER))
            db.add_wallet(guild_id, user_id, payout, earned=True)
            db.rpg_set_quest_losses(guild_id, user_id, rank, 0)
            level_lines = self.grant_exp(guild_id, user_id, fighters, spec["exp"])
            rewards = [f"+{ui.money(payout)}", f"+**{spec['exp']:,}** EXP to each fighter"]
            rewards += level_lines
            title = f"✦ QUEST CLEARED — RANK {rank}"
        else:
            db.rpg_set_cooldown(guild_id, user_id, key, now + spec["cooldown"] // 2)
            db.rpg_set_quest_losses(guild_id, user_id, rank,
                                    db.rpg_quest_losses(guild_id, user_id, rank) + 1)
            consolation = int(spec["exp"] * 0.25)
            level_lines = self.grant_exp(guild_id, user_id, fighters, consolation)
            rewards = [f"+**{consolation:,}** EXP to each fighter (consolation, no AHC)"]
            rewards += level_lines
            title = f"✦ QUEST FAILED — RANK {rank}"
        embed = self._battle_embed(title, result, fighters, rewards)
        embed.description = f"Your party faced: **{enemy_names}**."
        if omen:
            embed.description += (" The monsters are wrong this week — stronger "
                                  "than they should be, and richer.")
        deaths = self._roll_deaths(guild_id, user_id, fighters, result, rng,
                                   result["enemies"][0]["name"])
        if deaths:
            embed.add_field(name="☠ FALLEN", value="\n".join(deaths)[:1024],
                            inline=False)
        return embed, False

    def boss_list_embed(self, guild_id: int, member):
        """(embed, refused): every tier boss with its availability.
        One boss only walks the rotation in the third month; outside
        that month it is simply not listed."""
        user_id = member.id
        main = db.rpg_main_character(guild_id, user_id)
        if main is None:
            return ui.result("You have no main character yet. Start with /rpg start.",
                             refused=True), True
        kills = _boss_kills(guild_id, user_id)
        batch = _active_batch(guild_id)
        now = _now()
        embed = ui.embed(title="❖ Bosses",
                         description="One attempt per boss per day. A kill grants its title.")
        for boss_id, spec in rpg_logic.BOSSES.items():
            if boss_id == "archivist" and batch != 3:
                continue
            unlocked, why = rpg_logic.rank_unlocked(main["level"], spec["rank"], kills)
            until = db.rpg_cooldown_until(guild_id, user_id, f"boss:{boss_id}")
            record = db.rpg_boss_record(guild_id, user_id, boss_id)
            count = int(record["count"]) if record else 0
            if not unlocked:
                status = f"Locked: {why}"
            elif until > now:
                status = f"Fought today. Back in **{_remaining(until - now)}**"
            else:
                status = "Ready"
            title_name = (rpg_logic.TITLES[spec["title"]]["name"] if spec.get("title") else "None")
            embed.add_field(
                name=f"{spec['name']} — Rank {spec['rank']}",
                value=f"Title: **{title_name}** · Kills: **{count}** · {status}",
                inline=False)
        return embed, False

    async def do_boss(self, guild_id: int, guild, member, boss_id: str):
        """(embed, refused): one boss attempt. The daily cooldown stamps
        at the attempt; a kill pays the boss rank's band scaled by the
        market, double that rank's EXP, and the boss's title (with its
        Discord role) the first time."""
        user_id = member.id
        main = db.rpg_main_character(guild_id, user_id)
        if main is None:
            return ui.result("You have no main character yet. Start with /rpg start.",
                             refused=True), True
        spec = rpg_logic.BOSSES.get(boss_id)
        if spec is None:
            return ui.result("No boss by that name on the board.", refused=True), True
        if boss_id == "archivist" and _active_batch(guild_id) != 3:
            return ui.result("That one is not around this month.", refused=True), True
        unlocked, why = rpg_logic.rank_unlocked(main["level"], spec["rank"],
                                                _boss_kills(guild_id, user_id))
        if not unlocked:
            return ui.result(f"**{spec['name']}** is locked: {why}.", refused=True), True
        now = _now()
        key = f"boss:{boss_id}"
        until = db.rpg_cooldown_until(guild_id, user_id, key)
        if until > now:
            return ui.result(f"You have fought **{spec['name']}** today. "
                             f"Back in **{_remaining(until - now)}**.", refused=True), True
        fighters, refusal = self.assemble_party(guild_id, member)
        if refusal:
            return ui.result(refusal, refused=True), True
        db.rpg_set_cooldown(guild_id, user_id, key,
                            now + self._rcfg(guild_id)["boss_cooldown_seconds"])
        rng = random.Random()
        result = rpg_battle.run_battle([f["combatant"] for f in fighters],
                                       [rpg_battle.boss_combatant(boss_id)], rng)
        self.persist_battle(guild_id, user_id, fighters, result)
        self.record_kills(guild_id, user_id, result)
        if result["winner"] != "party":
            embed = self._battle_embed(f"✦ {spec['name']} stands", result, fighters, [])
            embed.description = f"**{spec['name']}** was not beaten today."
            deaths = self._roll_deaths(guild_id, user_id, fighters, result, rng,
                                       spec["name"])
            if deaths:
                embed.add_field(name="☠ FALLEN", value="\n".join(deaths)[:1024],
                                inline=False)
            return embed, False
        db.rpg_record_boss_kill(guild_id, user_id, boss_id)
        rank_spec = self._rank_spec(guild_id, spec["rank"])
        payout = int(round(rng.randint(rank_spec["pay"][0], rank_spec["pay"][1])
                           * self._market(guild_id)["index"]))
        exp = rank_spec["exp"] * 2
        db.add_wallet(guild_id, user_id, payout, earned=True)
        rewards = [f"+{ui.money(payout)}", f"+**{exp:,}** EXP to each fighter"]
        rewards += self.grant_exp(guild_id, user_id, fighters, exp)
        if spec.get("title"):
            newly = await self.grant_title(guild, member, spec["title"])
            title_name = rpg_logic.TITLES[spec["title"]]["name"]
            rewards.append(f"❖ Title earned: **{title_name}**" if newly
                           else f"❖ Title held: **{title_name}**")
        if boss_id == "archivist":
            state = db.rpg_get_state(guild_id, user_id)
            if not state["diary_owned"] and db.inventory_qty(
                    guild_id, user_id, rpg_logic.DIARY_ITEM) <= 0:
                db.add_inventory(guild_id, user_id, rpg_logic.DIARY_ITEM)
                db.rpg_update_state(guild_id, user_id, diary_owned=1)
                rewards.append("It was carrying a worn, heavy book. You take it.")
        embed = self._battle_embed(f"✦ {spec['name']} defeated", result, fighters, rewards)
        embed.description = f"Congratulations, you've defeated **{spec['name']}**."
        deaths = self._roll_deaths(guild_id, user_id, fighters, result, rng,
                                   spec["name"])
        if deaths:
            embed.add_field(name="☠ FALLEN", value="\n".join(deaths)[:1024],
                            inline=False)
        return embed, False

    # ---------- shared flows: the RPG shop ----------

    def shop_files(self, forge_first: bool = False) -> list:
        """The open shop's portrait as the message's ONLY attachment:
        the embed references it as its thumbnail, which absorbs it
        into the embed. A second, unreferenced portrait renders as a
        giant standalone picture above the embed (Grimm's screenshot,
        2026-12-06), so the Forge button swaps the attachment when it
        swaps the shop."""
        name = "blacksmith.png" if forge_first else "shopkeeper.png"
        return [discord.File(ASSETS / name, filename=name)]

    def _guild_hall(self, guild_id: int, user_id: int) -> tuple[str, str, str]:
        """(speaker, portrait, line) for the Guild Hall card: the same
        day-seeded draw profile_files() makes, so the embed and its
        attachment always agree. A diary owner always finds the master
        on duty, and his line reads how much of their book has already
        turned to runes."""
        if db.rpg_server_get(guild_id, "opening_done"):
            # After the Opening the desk stands empty (Amendment D):
            # no speaker, no rotation, just the hall he left.
            return ("empty", rpg_logic.GUILD_HALL_PORTRAITS["guildmaster"],
                    rpg_logic.EMPTY_DESK_LINE)
        state = db.rpg_get_state(guild_id, user_id)
        sealed = None
        if state["diary_owned"]:
            snap = self.diary_snapshot(guild_id, user_id)
            sealed = sum(1 for done in rpg_logic.gate_status(snap).values() if done)
        # While the King is loose there are no more clerk days.
        loose = (datetime.date.today() >= rpg_logic.BREAKOUT_DAY
                 and db.rpg_server_get(guild_id, "dk_first_clear") is None)
        return rpg_logic.guild_hall_for(datetime.date.today(), sealed,
                                        master_only=loose)

    def registration_embed(self) -> discord.Embed:
        """The one-time welcome a new adventurer gets after picking a
        class: Rank E, the party slots, the board, the market, the
        vendors, and the master's one quiet line about the board."""
        embed = ui.embed(
            title="❖ Registered — The Guild Hall",
            description=(
                "You are in the ledger now, adventurer. Rank E, fresh ink, a whole life "
                "ahead of you.\n\n"
                "▸ Your party grows as you do: a second slot at level 20, a third at level 40.\n"
                "▸ Quests wait on the board, ranked E to S, with the great wyrm above them all.\n"
                "▸ The market moves every day, so buy when it is kind and sell when it is not.\n"
                "▸ The vendors talk, and their talk is worth hearing.\n\n"
                f"> *\"{rpg_logic.REGISTRATION_LINE}\"*"))
        embed.set_thumbnail(url="attachment://guildmaster.png")
        embed.set_footer(text="The Guild Master")
        return embed

    def guild_hall_embed(self, guild_id: int, user_id: int) -> discord.Embed:
        """The Guild Hall card (Grimm, 2026-12-06): its own card in the
        same message as the adventure, so the speaker's narrative gets
        the full width to breathe and the adventure's sprite can sit
        at the adventure's own title line. The portrait rides as the
        small author icon; the line is a blockquote under the
        speaker's name."""
        speaker, portrait, line = self._guild_hall(guild_id, user_id)
        speaker_name = {"guildmaster": "The Guild Master",
                        "clerk": "The Desk Clerk",
                        "empty": "The Guild Master's Desk"}[speaker]
        embed = ui.embed(
            description=f"**{speaker_name}**\n> *\"{line}\"*",
            color=0xC19A3D)
        embed.set_author(name="❖ The Guild Hall",
                         icon_url=f"attachment://{portrait}")
        return embed

    def profile_embeds(self, guild_id: int, member):
        """([guild hall embed, adventure embed], refused): two cards,
        one message (Grimm, 2026-12-06): the hall on top with its
        narrative at full width, the adventure below with the sprite
        at its title line. Callers attach profile_files() (both
        pictures)."""
        embed, refused = self.profile_embed(guild_id, member)
        if refused:
            return [embed], True
        return [self.guild_hall_embed(guild_id, member.id), embed], False

    def profile_files(self, guild_id: int, user_id: int) -> list:
        """Both pictures the one-card profile needs: the hall speaker's
        portrait for the author icon, and the main character's class
        sprite for the thumbnail. Empty when there is no character
        yet."""
        main = db.rpg_main_character(guild_id, user_id)
        if main is None:
            return []
        _, portrait, _ = self._guild_hall(guild_id, user_id)
        sprite = _sprite_filename(main)
        return [discord.File(ASSETS / portrait, filename=portrait),
                discord.File(ASSETS / sprite, filename=sprite)]

    def shop_embed(self, guild_id: int, user_id: int, forge_first: bool = False) -> discord.Embed:
        """One vendor at a time, system-style (Grimm, 2026-12-06): the
        vendor's pixel portrait rides as the embed thumbnail, his spoken
        line is the description, the market board is a monospace table,
        ===== rules split the sections, and his stock is one aligned
        table per category: item and stat on the left, today's final
        price right-aligned, one short line per item so a phone
        screen never wraps a row in half. Marlow sells potions and general goods; Bram sells
        weapons and armor. The Forge button flips which shop this is,
        and Buy only ever lists the wares of the shop you stand in.
        The caller attaches the one portrait file (shop_files())."""
        market = self._market(guild_id)
        batch = _active_batch(guild_id)
        state = db.rpg_get_state(guild_id, user_id)
        today = datetime.date.today()
        if forge_first:
            w_mult, a_mult = market["Weapons"], market["Armor"]
            if w_mult == a_mult:
                line = "Fair prices at the forge today. The market is in a rare good mood."
            else:
                dear, cheap = ("Steel", "armor") if w_mult > a_mult else ("Armor", "steel")
                line = f"{dear} is dear today, and {cheap} is cheap. The market's mood, not mine."
            title, portrait = "❖ Bram's Forge", "blacksmith.png"
            vendor, categories = "blacksmith", ["Weapons", "Armor"]
        else:
            line = rpg_logic.shopkeeper_lore(batch, bool(state["diary_owned"]),
                                             today.timetuple().tm_yday)
            title, portrait = "❖ Marlow's General Store", "shopkeeper.png"
            vendor, categories = "shopkeeper", ["Accessories", "Consumables"]
        embed = ui.embed(title=title, description=f"> *\"{line}\"*")
        embed.set_thumbnail(url=f"attachment://{portrait}")
        market_rows = []
        for cat in rpg_logic.MARKET_CATEGORIES:
            mult = market[cat]
            marker = "▲" if mult > 1 else "▼" if mult < 1 else "="
            market_rows.append(f"{cat.ljust(13)}x{mult:.2f} {marker}")
        embed.add_field(name="❖ Today's Market",
                        value="```\n" + "\n".join(market_rows) + "\n```", inline=False)
        embed.add_field(name="════════════════", value="​", inline=False)
        for cat in categories:
            rows = []
            for item in self._gear(guild_id).values():
                if item["vendor"] != vendor or item["category"] != cat:
                    continue
                price = rpg_logic.market_price(item["price"], cat, market)
                stat = _stat_note(item).replace("Restores ", "+").replace(" for one battle", "")
                rows.append((f"{item['name']} {stat}", f"{price:,}"))
            if not rows:
                continue
            w_left = max(len(r[0]) for r in rows)
            w_price = max(len(r[1]) for r in rows)
            body = "\n".join(
                f"{left.ljust(w_left)}  {p.rjust(w_price)}"
                for left, p in rows)
            embed.add_field(name=f"❖ {cat}", value=f"```\n{body}\n```", inline=False)
        wallet = db.get_user(guild_id, user_id)["wallet"]
        embed.set_footer(text=f"Your balance: {wallet:,} {CODE} • Prices in {CODE} • After Hours")
        return embed

    def buy_gear(self, guild_id: int, user_id: int, item_id: str):
        """(text, refused, hint): one RPG shop purchase at today's
        market price. The vendor's lifetime counter climbs with every
        buy, and when a new hint stage is crossed the aside comes back
        with the result — (line, vendor name) — for the caller to
        deliver in the vendor's voice."""
        item = self._gear(guild_id).get(item_id)
        if item is None:
            return "That is not on these shelves.", True, None
        market = self._market(guild_id)
        price = rpg_logic.market_price(item["price"], item["category"], market)
        user = db.get_user(guild_id, user_id)
        if user["wallet"] < price:
            return (f"Not enough in your wallet — **{item['name']}** costs "
                    f"**{price:,}** {CODE} today, you have **{user['wallet']:,}**."), True, None
        db.add_wallet(guild_id, user_id, -price)
        db.add_inventory(guild_id, user_id, item_id)
        vendor = item["vendor"]
        state = db.rpg_get_state(guild_id, user_id)
        counter_key = f"vendor_{vendor}"
        new_count = state[counter_key] + 1
        db.rpg_update_state(guild_id, user_id, **{counter_key: new_count})
        line, new_stage = rpg_logic.hint_line(vendor, new_count, state[f"hint_{vendor}"])
        hint = None
        if line is not None:
            db.rpg_update_state(guild_id, user_id, **{f"hint_{vendor}": new_stage})
            hint = (line, rpg_logic.VENDOR_NAMES[vendor])
        text = (f"**{item['name']}** is yours for **{price:,}** {CODE} "
                f"({_stat_note(item)}). It waits in your pack — equip it with /rpg equip.")
        return text, False, hint

    def rpg_inventory_embed(self, guild_id: int, user_id: int) -> discord.Embed:
        """The player's RPG goods: what sits in the pack, and what each
        character is already wearing."""
        embed = ui.embed(title="❖ Your RPG gear")
        rows = db.get_inventory(guild_id, user_id)
        pack = []
        for row in rows:
            item_id = row["item_id"]
            if item_id in rpg_logic.GEAR:
                entry = rpg_logic.GEAR[item_id]
                pack.append(f"**{entry['name']}** ×{row['qty']} ({_stat_note(entry)})")
            elif item_id in rpg_logic.SPECIAL_ITEMS:
                entry = rpg_logic.SPECIAL_ITEMS[item_id]
                pack.append(f"**{entry['name']}** ×{row['qty']}")
        embed.add_field(name="In the pack", value="\n".join(pack)[:1024] or "Nothing yet.",
                        inline=False)
        worn_lines = []
        member_name = None
        for char in db.rpg_get_characters(guild_id, user_id):
            equipment = db.rpg_get_equipment(guild_id, user_id, char["id"])
            if not equipment:
                continue
            names = ", ".join(
                (rpg_logic.GEAR.get(i) or rpg_logic.SPECIAL_ITEMS.get(i) or {}).get("name", i)
                for i in equipment.values())
            worn_lines.append(f"**{_char_name(char, member_name)}**: {names}")
        if worn_lines:
            embed.add_field(name="Equipped", value="\n".join(worn_lines)[:1024], inline=False)
        return embed

    # ---------- shared flows: equip / use / titles / leaderboard ----------

    def do_equip(self, guild_id: int, user_id: int, character_id: int, item_id: str):
        """(text, refused): put one pack item on one character. A slot
        already filled sends its old item back to the pack."""
        row = db.rpg_get_character(character_id)
        if row is None or row["guild_id"] != guild_id or row["user_id"] != user_id:
            return "That character is not yours.", True
        entry = rpg_logic.GEAR.get(item_id) or rpg_logic.SPECIAL_ITEMS.get(item_id)
        if entry is None:
            return "That is not RPG gear.", True
        slot = entry.get("slot")
        if not slot or slot == "consumable":
            return f"**{entry['name']}** can't be equipped — it is used, not worn.", True
        if db.inventory_qty(guild_id, user_id, item_id) <= 0:
            return f"You don't hold a **{entry['name']}** in your pack.", True
        equipment = db.rpg_get_equipment(guild_id, user_id, character_id)
        old = equipment.get(slot)
        if not db.remove_inventory(guild_id, user_id, item_id, 1):
            return f"You don't hold a **{entry['name']}** in your pack.", True
        if old:
            db.add_inventory(guild_id, user_id, old)
        db.rpg_set_equipment(guild_id, user_id, character_id, slot, item_id)
        text = f"**{entry['name']}** equipped ({_stat_note(entry)})."
        if old:
            old_name = (rpg_logic.GEAR.get(old) or rpg_logic.SPECIAL_ITEMS.get(old) or {}).get(
                "name", old)
            text += f" The **{old_name}** went back to your pack."
        return text, False

    def do_unequip(self, guild_id: int, user_id: int, character_id: int, slot: str):
        """(text, refused): take one worn item back into the pack."""
        row = db.rpg_get_character(character_id)
        if row is None or row["guild_id"] != guild_id or row["user_id"] != user_id:
            return "That character is not yours.", True
        equipment = db.rpg_get_equipment(guild_id, user_id, character_id)
        item_id = equipment.get(slot)
        if not item_id:
            return f"Nothing is worn in the {slot} slot.", True
        db.rpg_set_equipment(guild_id, user_id, character_id, slot, None)
        db.add_inventory(guild_id, user_id, item_id)
        name = (rpg_logic.GEAR.get(item_id) or rpg_logic.SPECIAL_ITEMS.get(item_id) or {}).get(
            "name", item_id)
        return f"**{name}** is back in your pack.", False

    def do_use(self, guild_id: int, user_id: int, item_id: str, character_id: int | None):
        """(text, refused): drink a potion, or eat the one fruit that
        matters. Anything else is refused — gear is equipped, not used."""
        if character_id is None:
            main = db.rpg_main_character(guild_id, user_id)
            if main is None:
                return "You have no main character yet. Start with /rpg start.", True
            character_id = main["id"]
        row = db.rpg_get_character(character_id)
        if row is None or row["guild_id"] != guild_id or row["user_id"] != user_id:
            return "That character is not yours.", True
        if db.inventory_qty(guild_id, user_id, item_id) <= 0:
            return "You don't hold that in your pack.", True
        state = db.rpg_get_state(guild_id, user_id)
        name = _char_name(row)
        now = _now()
        dead = self._revive_due(guild_id, user_id)
        if character_id in dead:
            return (f"**{name}** is dead — nothing in the pack reaches them. "
                    f"They return in **{_remaining(dead[character_id])}**."), True
        if item_id == rpg_logic.FRUIT_ITEM:
            new_fruit = round(row["fruit"] * 1.2, 3)
            stats = self._stats(guild_id, user_id, {**dict(row), "fruit": new_fruit},
                                state["worn_title"])
            if not db.remove_inventory(guild_id, user_id, item_id, 1):
                return "You don't hold that in your pack.", True
            db.rpg_update_character(character_id, fruit=new_fruit,
                                    hp=float(stats["hp"]), hp_at=now)
            return (f"**{name}** eats the fruit. It is done, and it cannot be undone: their "
                    f"base strength is permanently raised, and they stand fully healed."), False
        entry = rpg_logic.GEAR.get(item_id)
        if entry is None:
            return "That is not something you use from the pack.", True
        if entry.get("heal"):
            stats = self._stats(guild_id, user_id, row, state["worn_title"])
            current = self._current_hp(guild_id, row, stats["hp"], now)
            healed = min(float(stats["hp"]), current + entry["heal"])
            if not db.remove_inventory(guild_id, user_id, item_id, 1):
                return "You don't hold that in your pack.", True
            db.rpg_update_character(character_id, hp=healed, hp_at=now)
            return (f"**{name}** drinks the **{entry['name']}** and recovers to "
                    f"**{int(round(healed)):,}** / {stats['hp']:,} HP."), False
        if entry.get("atk_buff_pct"):
            if not db.remove_inventory(guild_id, user_id, item_id, 1):
                return "You don't hold that in your pack.", True
            db.rpg_update_character(character_id, atk_buff=entry["atk_buff_pct"])
            return (f"**{name}** drinks the **{entry['name']}**: "
                    f"+{entry['atk_buff_pct']}% ATK for their next battle."), False
        return f"**{entry['name']}** is not used that way — equip it with /rpg equip.", True

    def titles_embed(self, guild_id: int, member):
        """(embed, refused): owned titles, the worn one marked, and
        what the worn one's buff does."""
        owned = db.rpg_get_titles(guild_id, member.id)
        if not owned:
            return ui.result("No titles yet. Bosses grant them — see /rpg boss.",
                             refused=True), True
        state = db.rpg_get_state(guild_id, member.id)
        worn = state["worn_title"]
        embed = ui.embed(title=f"❖ {member.display_name}'s titles")
        lines = []
        for title_id in owned:
            spec = rpg_logic.TITLES[title_id]
            buff = spec.get("buff", {})
            buff_bits = []
            if buff.get("stat_pct"):
                buff_bits.append(f"+{buff['stat_pct']}% all stats")
            if buff.get("exp_pct"):
                buff_bits.append(f"+{buff['exp_pct']}% EXP")
            if buff.get("dmg_pct"):
                buff_bits.append(f"+{buff['dmg_pct']}% damage")
            note = f" ({', '.join(buff_bits)})" if buff_bits else ""
            mark = " — **worn**" if title_id == worn else ""
            lines.append(f"**{spec['name']}**{note}{mark}")
        embed.description = "\n".join(lines)
        embed.add_field(name="Wear one", value="Pick from the menu below. One title's buffs "
                                               "run at a time.", inline=False)
        return embed, False

    def leaderboard_embed(self, guild_id: int, guild=None) -> discord.Embed:
        """The RPG board: top main characters by level, names resolved
        through the guild where it can be."""
        rows = db.rpg_leaderboard(guild_id, 10)
        embed = ui.embed(title="✦ RPG LEADERBOARD")
        if not rows:
            embed.description = "No adventurers yet. /rpg start is open."
            return embed
        medals = {1: "✦", 2: "✧", 3: "❖"}
        lines = []
        for i, row in enumerate(rows, 1):
            name = f"User {row['user_id']}"
            if guild is not None:
                member = guild.get_member(row["user_id"])
                if member is not None:
                    name = member.display_name
            cls = rpg_logic.CLASSES[row["class_id"]]["name"]
            lines.append(f"{medals.get(i, f'{i}.')} **{name}** — Lv **{row['level']}** {cls} "
                         f"({row['xp']:,} XP)")
        embed.description = "\n".join(lines)
        return embed

    # ---------- autocomplete ----------

    async def _character_choices(self, interaction: discord.Interaction, current: str):
        if interaction.guild_id is None:
            return []
        out = []
        for row in db.rpg_get_characters(interaction.guild_id, interaction.user.id):
            label = (f"{_char_name(row, interaction.user.display_name)} — Lv {row['level']} "
                     f"{rpg_logic.CLASSES[row['class_id']]['name']}")
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=str(row["id"])))
        return out[:25]

    async def _equip_choices(self, interaction: discord.Interaction, current: str):
        if interaction.guild_id is None:
            return []
        out = []
        for row in db.get_inventory(interaction.guild_id, interaction.user.id):
            entry = rpg_logic.GEAR.get(row["item_id"]) or rpg_logic.SPECIAL_ITEMS.get(
                row["item_id"])
            if entry is None or not entry.get("slot") or entry.get("slot") == "consumable":
                continue
            label = f"{entry['name']} ×{row['qty']}"
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=row["item_id"]))
        return out[:25]

    async def _use_choices(self, interaction: discord.Interaction, current: str):
        if interaction.guild_id is None:
            return []
        out = []
        for row in db.get_inventory(interaction.guild_id, interaction.user.id):
            item_id = row["item_id"]
            entry = rpg_logic.GEAR.get(item_id)
            usable = item_id == rpg_logic.FRUIT_ITEM or (
                entry is not None and entry.get("slot") == "consumable")
            if not usable:
                continue
            name = entry["name"] if entry else rpg_logic.SPECIAL_ITEMS[item_id]["name"]
            label = f"{name} ×{row['qty']}"
            if current.lower() in label.lower():
                out.append(app_commands.Choice(name=label[:100], value=item_id))
        return out[:25]

    # ---------- slash commands ----------

    @app_commands.command(name="start", description="Start your adventure, or see your profile")
    async def start(self, interaction: discord.Interaction):
        embeds, view = self.start_payload(interaction.guild_id, interaction.user)
        await interaction.response.send_message(
            embeds=embeds, view=view,
            files=self.profile_files(interaction.guild_id, interaction.user.id))

    @app_commands.command(name="profile", description="Your main character, party and wallet")
    async def profile(self, interaction: discord.Interaction):
        embeds, refused = self.profile_embeds(interaction.guild_id, interaction.user)
        if refused:
            await interaction.response.send_message(embed=embeds[0], ephemeral=True)
            return
        state = db.rpg_get_state(interaction.guild_id, interaction.user.id)
        view = ProfileView(self, interaction.guild_id, interaction.user,
                           bool(state["diary_owned"]))
        await interaction.response.send_message(
            embeds=embeds, view=view,
            files=self.profile_files(interaction.guild_id, interaction.user.id))

    @app_commands.command(name="characters", description="Every character you have recruited")
    async def characters(self, interaction: discord.Interaction):
        embed, refused = self.characters_embed(interaction.guild_id, interaction.user)
        await interaction.response.send_message(embed=embed, ephemeral=refused)

    @app_commands.command(name="party", description="See and set your fighting party")
    async def party(self, interaction: discord.Interaction):
        embed, refused = self.party_embed(interaction.guild_id, interaction.user)
        if refused:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        view = PartyView(self, interaction.guild_id, interaction.user)
        await interaction.response.send_message(embed=embed, view=view if view.children else None)

    @app_commands.command(name="recruit", description="Recruit a new character for your roster")
    async def recruit(self, interaction: discord.Interaction):
        embed, refused = self.do_recruit(interaction.guild_id, interaction.user)
        if refused:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        await interaction.response.send_message(
            embed=embed, view=RecruitView(self, interaction.user.id))

    @app_commands.command(name="quest", description="Take a guild quest and fight")
    @app_commands.choices(rank=[app_commands.Choice(name=r, value=r) for r in QUEST_RANKS])
    async def quest(self, interaction: discord.Interaction, rank: app_commands.Choice[str]):
        embed, refused = self.do_quest(interaction.guild_id, interaction.user, rank.value)
        await interaction.response.send_message(embed=embed, ephemeral=refused)

    @app_commands.command(name="boss", description="Boss fights: the board, or one boss by name")
    @app_commands.choices(boss=[app_commands.Choice(name=spec["name"], value=bid)
                                for bid, spec in rpg_logic.BOSSES.items()])
    async def boss(self, interaction: discord.Interaction,
                   boss: app_commands.Choice[str] | None = None):
        if boss is None:
            embed, refused = self.boss_list_embed(interaction.guild_id, interaction.user)
        else:
            embed, refused = await self.do_boss(interaction.guild_id, interaction.guild,
                                                interaction.user, boss.value)
        await interaction.response.send_message(embed=embed, ephemeral=refused)

    @app_commands.command(name="shop", description="The RPG shop: gear, potions and today's market")
    async def shop(self, interaction: discord.Interaction):
        if db.rpg_main_character(interaction.guild_id, interaction.user.id) is None:
            await interaction.response.send_message(
                embed=ui.result("Start your adventure first with /rpg start.", refused=True),
                ephemeral=True)
            return
        embed = self.shop_embed(interaction.guild_id, interaction.user.id)
        view = ShopView(self, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view,
                                                files=self.shop_files())

    @app_commands.command(name="equip", description="Equip a gear item on one of your characters")
    async def equip(self, interaction: discord.Interaction, character: str, item: str):
        try:
            character_id = int(character)
        except ValueError:
            await interaction.response.send_message(
                embed=ui.result("Pick a character from the suggestions.", refused=True),
                ephemeral=True)
            return
        text, refused = self.do_equip(interaction.guild_id, interaction.user.id,
                                      character_id, item)
        await interaction.response.send_message(
            embed=ui.result(text, refused, title="❖ Equip"), ephemeral=refused)

    @equip.autocomplete("character")
    async def equip_character_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._character_choices(interaction, current)

    @equip.autocomplete("item")
    async def equip_item_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._equip_choices(interaction, current)

    @app_commands.command(name="unequip", description="Take a worn item back into your pack")
    @app_commands.choices(slot=[app_commands.Choice(name="Weapon", value="weapon"),
                                app_commands.Choice(name="Armor", value="armor"),
                                app_commands.Choice(name="Accessory", value="accessory")])
    async def unequip(self, interaction: discord.Interaction, character: str,
                      slot: app_commands.Choice[str]):
        try:
            character_id = int(character)
        except ValueError:
            await interaction.response.send_message(
                embed=ui.result("Pick a character from the suggestions.", refused=True),
                ephemeral=True)
            return
        text, refused = self.do_unequip(interaction.guild_id, interaction.user.id,
                                        character_id, slot.value)
        await interaction.response.send_message(
            embed=ui.result(text, refused, title="❖ Unequip"), ephemeral=refused)

    @unequip.autocomplete("character")
    async def unequip_character_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._character_choices(interaction, current)

    @app_commands.command(name="use", description="Use a potion or other consumable from your pack")
    async def use(self, interaction: discord.Interaction, item: str,
                  character: str | None = None):
        character_id = None
        if character is not None:
            try:
                character_id = int(character)
            except ValueError:
                await interaction.response.send_message(
                    embed=ui.result("Pick a character from the suggestions.", refused=True),
                    ephemeral=True)
                return
        text, refused = self.do_use(interaction.guild_id, interaction.user.id,
                                    item, character_id)
        await interaction.response.send_message(
            embed=ui.result(text, refused, title="❖ Use item"), ephemeral=refused)

    @use.autocomplete("item")
    async def use_item_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._use_choices(interaction, current)

    @use.autocomplete("character")
    async def use_character_autocomplete(self, interaction: discord.Interaction, current: str):
        return await self._character_choices(interaction, current)

    @app_commands.command(name="titles", description="Your earned titles, and the one you wear")
    async def titles(self, interaction: discord.Interaction):
        embed, refused = self.titles_embed(interaction.guild_id, interaction.user)
        if refused:
            await interaction.response.send_message(embed=embed, ephemeral=True)
            return
        view = TitlesView(self, interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=embed, view=view)

    @app_commands.command(name="leaderboard", description="The RPG leaderboard: top main characters")
    async def leaderboard(self, interaction: discord.Interaction):
        embed = self.leaderboard_embed(interaction.guild_id, interaction.guild)
        await interaction.response.send_message(embed=embed)

    # ===== TEMPORARY TEST TOOLS (Grimm, 2026-12-06) — delete this whole block before launch =====

    async def _test_gate(self, interaction: discord.Interaction) -> bool:
        """The test tools answer to the configured test owner (by user id
        OR by username — nobody memorizes their numeric id), or to the
        bot's application owner."""
        owner_id = CFG.get("test_owner_id") or 0
        if owner_id and interaction.user.id == owner_id:
            return True
        owner_name = (CFG.get("test_owner_username") or "").strip().lower()
        if owner_name and interaction.user.name.lower() == owner_name:
            return True
        if self.bot is not None:
            try:
                return await self.bot.is_owner(interaction.user)
            except Exception:
                return False
        return False

    @app_commands.command(name="testreq", description="Owner test tool: the RPG requirement sheet")
    async def testreq(self, interaction: discord.Interaction):
        if not await self._test_gate(interaction):
            await interaction.response.send_message("Owner only.", ephemeral=True)
            return
        rcfg = self._rcfg(interaction.guild_id)
        embed = ui.embed(title="❖ RPG requirements (test sheet)")
        embed.add_field(
            name="Party slots",
            value=(f"Slot 2 unlocks at main level **{rpg_logic.SLOT2_LEVEL}**, slot 3 at "
                   f"main level **{rpg_logic.SLOT3_LEVEL}**. Level cap **{rpg_logic.LEVEL_CAP}**."),
            inline=False)
        rank_lines = []
        for i, rank in enumerate(rpg_logic.RANK_ORDER):
            spec = rcfg["ranks"][rank]
            if i == 0:
                unlock = "level only"
            else:
                prev = rpg_logic.RANK_ORDER[i - 1]
                unlock = (f"level {spec['min_level']}+ and beat the {prev} boss "
                          f"({rpg_logic.BOSSES[rpg_logic.RANK_BOSS[prev]]['name']})")
            rank_lines.append(
                f"**{rank}** — levels {spec['min_level']}–{spec['max_level']} · {unlock} · "
                f"cooldown {_remaining(spec['cooldown'])} · pay "
                f"{spec['pay'][0]:,}–{spec['pay'][1]:,} {CODE} · EXP {spec['exp']:,}")
        embed.add_field(name="Quest ranks", value="\n".join(rank_lines)[:1024], inline=False)
        boss_lines = []
        for rank in rpg_logic.RANK_ORDER[:-1]:   # the dragon gets its own line below
            boss_id = rpg_logic.RANK_BOSS[rank]
            spec = rpg_logic.BOSSES[boss_id]
            title = (rpg_logic.TITLES[spec["title"]]["name"] if spec.get("title") else "none")
            boss_lines.append(f"**{spec['name']}** — rank {spec['rank']} · title: **{title}**")
        dragon = rpg_logic.BOSSES["dragon"]
        boss_lines.append(
            f"**{dragon['name']}** — rank S+ · needs level "
            f"{rcfg['ranks']['S+']['min_level']}+ and the S-rank boss beaten · daily cooldown · "
            f"pays the S+ band ({rcfg['ranks']['S+']['pay'][0]:,}–"
            f"{rcfg['ranks']['S+']['pay'][1]:,} {CODE}) · EXP "
            f"{rcfg['ranks']['S+']['exp'] * 2:,} per kill · title: "
            f"**{rpg_logic.TITLES[dragon['title']]['name']}**")
        archivist = rpg_logic.BOSSES["archivist"]
        boss_lines.append(
            f"**{archivist['name']}** — rank {archivist['rank']} · appears only in rotation "
            f"month 3 · daily cooldown · no title")
        embed.add_field(name="Bosses", value="\n".join(boss_lines)[:1024], inline=False)
        odds = " · ".join(f"{name.capitalize()} {rcfg['rarities'][name]['odds']}%"
                          for name in ("common", "uncommon", "rare", "epic", "legendary"))
        dup = " · ".join(f"{name.capitalize()} {rpg_logic.dup_exp(name, rcfg['rarities']):,}"
                         for name in ("common", "uncommon", "rare", "epic", "legendary"))
        embed.add_field(
            name="Recruitment",
            value=(f"Cost **{rcfg['recruit_cost']:,}** {CODE} per pull.\nOdds: {odds}.\n"
                   f"Pity: a Rare or better is guaranteed within **{rcfg['recruit_pity_pulls']}** pulls.\n"
                   f"Duplicate EXP by rarity: {dup}."),
            inline=False)
        title_lines = []
        seen_titles = []
        for rank in rpg_logic.RANK_ORDER:
            title_id = rpg_logic.BOSSES[rpg_logic.RANK_BOSS[rank]].get("title")
            if title_id and title_id not in seen_titles:
                seen_titles.append(title_id)
        for title_id in seen_titles:
            spec = rpg_logic.TITLES[title_id]
            buff = spec.get("buff", {})
            bits = []
            if buff.get("stat_pct"):
                bits.append(f"+{buff['stat_pct']}% all stats")
            if buff.get("exp_pct"):
                bits.append(f"+{buff['exp_pct']}% EXP")
            if buff.get("dmg_pct"):
                bits.append(f"+{buff['dmg_pct']}% damage")
            title_lines.append(f"**{spec['name']}** — {', '.join(bits) if bits else 'cosmetic'}")
        embed.add_field(name="Titles (boss-granted)", value="\n".join(title_lines)[:1024],
                        inline=False)
        embed.add_field(
            name="Daily market",
            value=("One multiplier per category (Weapons, Armor, Accessories, Consumables), "
                   f"swinging **{rcfg['market']['swing_min']}x–{rcfg['market']['swing_max']}x**, "
                   "seeded by the date so a restart never rerolls it. "
                   "Quest payouts scale by the day's average (the market index)."),
            inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="testbatch", description="Owner test tool: set the monster rotation batch")
    @app_commands.describe(batch="0 for the automatic rotation, 1-6 to pin a batch")
    async def testbatch(self, interaction: discord.Interaction, batch: int):
        if not await self._test_gate(interaction):
            await interaction.response.send_message("Owner only.", ephemeral=True)
            return
        if not 0 <= batch <= 6:
            await interaction.response.send_message(
                embed=ui.result("Batch runs 0 (automatic) to 6.", refused=True), ephemeral=True)
            return
        db.rpg_server_set(interaction.guild_id, "batch_override", str(batch))
        if batch == 0:
            text = (f"Rotation is automatic again. The batch in force right now is "
                    f"**{rpg_logic.batch_for()}**.")
        else:
            names = ", ".join(rpg_logic.BATCHES[batch - 1])
            text = f"Rotation pinned to batch **{batch}**: {names}."
        await interaction.response.send_message(
            embed=ui.result(text, title="❖ Test batch"), ephemeral=True)

    @app_commands.command(name="testmax", description="Owner test tool: jump your main character to a level")
    @app_commands.describe(level="Target level 1-50; blank or 0 means max level")
    async def testmax(self, interaction: discord.Interaction, level: int = 0):
        if not await self._test_gate(interaction):
            await interaction.response.send_message("Owner only.", ephemeral=True)
            return
        target = rpg_logic.LEVEL_CAP if level == 0 else level
        if not 1 <= target <= rpg_logic.LEVEL_CAP:
            await interaction.response.send_message(
                embed=ui.result(f"Level runs 1 to {rpg_logic.LEVEL_CAP}.", refused=True),
                ephemeral=True)
            return
        main = db.rpg_main_character(interaction.guild_id, interaction.user.id)
        if main is None:
            await interaction.response.send_message(
                embed=ui.result("You have no main character yet. Start with /rpg start.",
                                refused=True), ephemeral=True)
            return
        db.rpg_update_character(main["id"], level=target, xp=0)
        main = db.rpg_main_character(interaction.guild_id, interaction.user.id)
        state = db.rpg_get_state(interaction.guild_id, interaction.user.id)
        stats = self._stats(interaction.guild_id, interaction.user.id, main,
                            state["worn_title"])
        db.rpg_update_character(main["id"], hp=float(stats["hp"]), hp_at=_now())
        await interaction.response.send_message(
            embed=ui.result(
                f"Main character set to level **{target}** at full HP "
                f"({stats['hp']:,} HP). Party slots follow the level automatically. "
                "Run /rpg profile to see the screen for that tier. "
                "Test jump only; lower it again with the same command.",
                title="❖ Test max"), ephemeral=True)

    # ===== END TEMPORARY TEST TOOLS =====


async def setup(bot: commands.Bot):
    await bot.add_cog(RPG(bot))
