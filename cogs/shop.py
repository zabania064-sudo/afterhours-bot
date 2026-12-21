"""Phase 2 shop: categories, purchases, staff-approval requests.

Money comes out of the wallet at purchase time. Items whose effect needs a
human (or a permission check) become staff requests instead of applying
instantly; denying a request refunds the buyer in full.
"""
import re

import discord
from discord import app_commands
from discord.ext import commands

from core import db, pickaxes, ui
from core import items as registry
from core.config import CONFIG
from core.settings import cfg_for, items_for
from core.staff import key_check, staff_check

CODE = CONFIG["currency_code"]
ITEMS = {item["id"]: item for item in CONFIG["shop"]["items"]}
CATEGORIES = list(dict.fromkeys(item["category"] for item in CONFIG["shop"]["items"]))
HEX_RE = re.compile(r"^#?[0-9a-fA-F]{6}$")
HEX_FIND = re.compile(r"#?[0-9a-fA-F]{6}\b")


def _item_suggestions(current: str, guild_id: int | None = None):
    # "Name (#n)": the label teaches the catalogue number, the value IS
    # the id, so picking a suggestion and typing a name, an id or a
    # #number from /catalogue all land in exactly the same place —
    # purchase() resolves every form through the registry.
    entries = registry.search(current, guild_id=guild_id) if current else registry.all_items(guild_id)
    return [app_commands.Choice(name=f"{e['name']} (#{e['number']})", value=e["id"])
            for e in entries[:25]]


class RequestsView(discord.ui.View):
    """Mudae-style paginated browser for the pending-request queue:
    arrow buttons flip pages like a book; only the staff member who
    opened it can turn its pages."""

    PER_PAGE = 5

    def __init__(self, rows, author_id: int):
        super().__init__(timeout=300)
        self.rows = rows
        self.author_id = author_id
        self.page = 0

    @property
    def max_page(self) -> int:
        return max(0, (len(self.rows) - 1) // self.PER_PAGE)

    def embed(self) -> discord.Embed:
        start = self.page * self.PER_PAGE
        chunk = self.rows[start:start + self.PER_PAGE]
        embed = ui.embed(title="🛒 Pending shop requests")
        lines = []
        for req in chunk:
            name = ITEMS.get(req["item_id"], {}).get("name", req["item_id"])
            detail = f" — *{req['details']}*" if req["details"] else ""
            lines.append(f"**#{req['id']}** <@{req['user_id']}> — **{name}** ({req['price']:,} {CODE}){detail}")
        embed.description = "\n".join(lines) if lines else "No pending requests."
        embed.set_footer(text=f"Page {self.page + 1} of {self.max_page + 1} • Handle with /approvepurchase <id> or /deny <id>")
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.max_page
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's list — run /requests to open your own.", refused=True),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.edit_message(embed=self.embed(), view=self)


async def lift_above_ranks(role: discord.Role) -> None:
    """A personal role must sit ABOVE the rank block, or the rank
    role's color takes over the member's name color on level-up (Discord
    colors a name from the highest COLORED role). The block lives in the
    position-1 pile, so position 2 clears it. Roles already higher are
    left exactly where they are."""
    if role.position <= 1:
        try:
            await role.edit(position=2, reason="Keep personal role above the rank roles")
        except discord.HTTPException:
            pass


class RoleClaimView(discord.ui.View):
    """Self-claim picker shown when a Role Color buyer has no registered
    personal role: they choose one of the roles only they wear, it becomes
    their registered personal role, and the purchased color is applied —
    all inside the purchase, no staff involved."""

    def __init__(self, spec: dict, hex_details: str, roles: list[discord.Role]):
        super().__init__(timeout=180)
        self.spec = spec
        self.hex = hex_details
        select = discord.ui.Select(
            placeholder="Pick your personal role…",
            options=[discord.SelectOption(label=r.name[:100], value=str(r.id)) for r in roles])
        select.callback = self._picked
        self.add_item(select)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return True  # the buyer is whoever ran /buy; the message is ephemeral to them

    async def _picked(self, interaction: discord.Interaction):
        role = interaction.guild.get_role(int(interaction.data["values"][0]))
        guild_id, user_id = interaction.guild_id, interaction.user.id
        if role is None or role not in interaction.user.roles or len(role.members) != 1:
            await interaction.response.edit_message(
                embed=ui.result("That role can't be claimed anymore — run /buy again.", refused=True), view=None)
            return
        user = db.get_user(guild_id, user_id)
        if user["wallet"] < self.spec["price"]:
            await interaction.response.edit_message(
                embed=ui.result(f"Not enough in your wallet anymore — **{self.spec['name']}** costs "
                                f"**{self.spec['price']:,}** {CODE}.", refused=True), view=None)
            return
        db.add_wallet(guild_id, user_id, -self.spec["price"])
        try:
            db.set_personal_role(guild_id, user_id, role.id)
            if self.spec["kind"] == "gradient_color":
                hexes = HEX_FIND.findall(self.hex or "")
                await role.edit(color=discord.Color(int(hexes[0].lstrip("#"), 16)),
                                secondary_color=discord.Color(int(hexes[1].lstrip("#"), 16)))
                shown = f"{hexes[0].upper()} → {hexes[1].upper()} (gradient)"
            else:
                await role.edit(color=discord.Color(int(self.hex.lstrip("#"), 16)))
                shown = self.hex.upper()
            await lift_above_ranks(role)
        except Exception:
            db.add_wallet(guild_id, user_id, self.spec["price"])
            await interaction.response.edit_message(
                embed=ui.result("Applying the color failed — you were refunded.", refused=True), view=None)
            return
        self.stop()
        await interaction.response.edit_message(
            embed=ui.result(f"🎨 **{role.name}** is now your registered personal role, colored **{shown}** "
                            f"({self.spec['price']:,} {CODE} paid). Future color buys apply to it directly.",
                            title="🎨 Personal role claimed"), view=None)

    async def on_timeout(self):
        self.stop()


class ShopBookView(discord.ui.View):
    """Paged shop book (the /catalogue pattern): one category per
    chapter, at most three items a page, each item its own field with
    the price line over its description. Arrow buttons flip the pages
    like a book, and only the member who opened it can turn them.
    Replaces the old one-message wall of every item at once."""

    PER_PAGE = 3

    def __init__(self, pages, author_id: int):
        super().__init__(timeout=300)
        self.pages = pages
        self.author_id = author_id
        self.page = 0

    @property
    def max_page(self) -> int:
        return max(0, len(self.pages) - 1)

    def embed(self) -> discord.Embed:
        category, chunk = self.pages[self.page]
        embed = ui.embed(title="🌙 After Hours Shop",
                         description=f"**{category}**")
        for item in chunk:
            mode = ("staff approval" if item["kind"] == "request" or item.get("request")
                    else "instant")
            embed.add_field(
                name=item["name"],
                value=f"{ui.money(item['price'])} · {mode}\n{item['description']}",
                inline=False)
        embed.set_footer(text=f"Page {self.page + 1} of {len(self.pages)} • "
                              "Buy with /buy — some items ask for details, "
                              "e.g. /buy personal_role details: Night Owl")
        self.prev_button.disabled = self.page <= 0
        self.next_button.disabled = self.page >= self.max_page
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.author_id:
            await interaction.response.send_message(
                embed=ui.result("This is someone else's book — run /shop to open your own.",
                                refused=True),
                ephemeral=True)
            return False
        return True

    @discord.ui.button(label="◀", style=discord.ButtonStyle.secondary)
    async def prev_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page -= 1
        await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="▶", style=discord.ButtonStyle.secondary)
    async def next_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.page += 1
        await interaction.response.edit_message(embed=self.embed(), view=self)


class Shop(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---------- the staff board: ONE message in the staff channel that the
    # bot keeps edited with the current pending list, so requests never get
    # buried under chat flood ----------

    # The board's table columns: (header, width, align). Names ride as
    # plain text — a monospace table can't hold clickable mentions.
    _BOARD_COLUMNS = [("ID", 6), ("Buyer", 16), ("Item", 18)]

    async def _display_names(self, guild: discord.Guild, user_ids) -> dict:
        """user_id → display name for board tables. Falls back to the
        raw id when a member can't be resolved."""
        names = {}
        for uid in dict.fromkeys(user_ids):
            member = guild.get_member(uid)
            if member is None:
                try:
                    member = await guild.fetch_member(uid)
                except (discord.NotFound, discord.HTTPException):
                    member = None
            names[uid] = member.display_name if member is not None else f"User {uid}"
        return names

    def _board_embed(self, guild_id: int, pending=None, names=None) -> discord.Embed:
        if pending is None:
            pending = db.pending_requests(guild_id, limit=200)
        names = names or {}
        embed = ui.embed(title="🛒 Shop Requests — Pending Board")
        if not pending:
            embed.description = "No pending requests. New purchases that need staff action will appear here."
        else:
            rows = []
            for req in pending:
                item = ITEMS.get(req["item_id"], {}).get("name", req["item_id"])
                rows.append((f"#{req['id']}",
                             names.get(req["user_id"], f"User {req['user_id']}"),
                             item))
            block, hidden = ui.table(self._BOARD_COLUMNS, rows)
            embed.description = block
            if hidden:
                embed.description += f"\n+{hidden} more pending — the full list is in /requests."
        embed.set_footer(text="Handle with /approvepurchase <id> or /deny <id> (denials refund in full). This board updates itself.")
        return embed

    async def _refresh_board(self, guild: discord.Guild):
        channel_id = cfg_for(guild.id)["shop"].get("staff_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(int(channel_id))
        if channel is None:
            return
        pending = db.pending_requests(guild.id, limit=200)
        names = await self._display_names(guild, [r["user_id"] for r in pending])
        embed = self._board_embed(guild.id, pending, names)
        message_id = db.get_overrides(guild.id).get("board_message_id")
        message = None
        if message_id:
            try:
                message = await channel.fetch_message(int(message_id))
            except (discord.NotFound, discord.HTTPException):
                message = None
        if message is None:
            message = await channel.send(embed=embed)
            db.set_override(guild.id, "board_message_id", str(message.id))
        else:
            await message.edit(embed=embed)

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            try:
                await self._refresh_board(guild)
            except Exception as exc:
                print(f"board refresh failed for guild {guild.id}: {exc!r}")

    @app_commands.command(name="linkrole", description="[Staff] Register an existing role as a member's personal role (so Role Color works on it)")
    @app_commands.check(key_check)
    async def linkrole(self, interaction: discord.Interaction, member: discord.Member, role: discord.Role):
        db.set_personal_role(interaction.guild_id, member.id, role.id)
        await lift_above_ranks(role)
        await interaction.response.send_message(
            embed=ui.result(
                f"🔗 {role.mention} is now registered as {member.mention}'s personal role — "
                "Role Color purchases will apply to it. (The role must sit below the bot's role in the role list for recoloring to work.)",
                title="🔗 Personal role linked"),
            ephemeral=True)

    @app_commands.command(name="setstaffchannel", description="[Staff] Set the channel where the shop request board lives")
    @app_commands.check(key_check)
    async def setstaffchannel(self, interaction: discord.Interaction, channel: discord.TextChannel):
        db.set_override(interaction.guild_id, "staff_channel_id", str(channel.id))
        db.clear_override(interaction.guild_id, "board_message_id")
        await self._refresh_board(interaction.guild)
        await interaction.response.send_message(
            embed=ui.result(
                f"📌 Shop board is live in {channel.mention} — every new request appears there and stays until it's handled. "
                "New requests also post a notification in that channel.", title="📌 Shop board"),
            ephemeral=True)


    @app_commands.command(name="setorderping", description="[Staff] Set roles pinged when a shop order arrives (none = clear)")
    @app_commands.check(key_check)
    async def setorderping(self, interaction: discord.Interaction,
                           role1: discord.Role | None = None, role2: discord.Role | None = None,
                           role3: discord.Role | None = None, role4: discord.Role | None = None,
                           role5: discord.Role | None = None):
        roles = [r for r in (role1, role2, role3, role4, role5) if r is not None]
        # dedupe, keep order; @everyone is never an order ping
        seen, uniq = set(), []
        for r in roles:
            if r.id not in seen and not r.is_default():
                seen.add(r.id); uniq.append(r)
        if uniq:
            db.set_override(interaction.guild_id, "order_ping_role_ids", ",".join(str(r.id) for r in uniq))
            msg = "🔔 New shop orders will ping " + " ".join(r.mention for r in uniq) + " in the staff channel."
        else:
            db.clear_override(interaction.guild_id, "order_ping_role_ids")
            msg = "🔕 Order pings cleared — new shop orders will post silently in the staff channel."
        await interaction.response.send_message(embed=ui.result(msg, title="🔔 Order pings"), ephemeral=True)

    @app_commands.command(name="board", description="[Staff] Open the request boards right here")
    @app_commands.check(staff_check)
    async def board(self, interaction: discord.Interaction):
        """Both staff boards on demand, in an ephemeral pair of cards:
        the same embeds the staff channel carries, rendered fresh, so
        staff can check the queues from anywhere without walking to
        the board channel."""
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        pending = db.pending_requests(guild.id, limit=200)
        names = await self._display_names(guild, [r["user_id"] for r in pending])
        embeds = [self._board_embed(guild.id, pending, names)]
        marriage = self.bot.get_cog("Marriage")
        if marriage is not None:
            fam = db.pending_family_requests(guild.id, limit=200)
            fids = [r["user_id"] for r in fam] + [r["partner_id"] for r in fam]
            fnames = await marriage._display_names(guild, fids)
            embeds.append(marriage._board_embed(guild.id, fam, fnames))
        await interaction.followup.send(embeds=embeds, ephemeral=True)

    # ---------------- browsing ----------------

    def shop_embed(self, guild_id: int, category: str | None = None) -> discord.Embed:
        """The shop listing, shared by /shop and the prefix command.
        `category` is a category name, or None for the whole shop."""
        cats = [category] if category else CATEGORIES
        embed = ui.embed(title="🌙 After Hours Shop")
        for cat in cats:
            lines = []
            for item in cfg_for(guild_id)["shop"]["items"]:
                if item["category"] != cat:
                    continue
                mode = "staff approval" if item["kind"] == "request" or item.get("request") else "instant"
                lines.append(f"**{item['name']}** — {item['price']:,} {CODE} ({mode})\n{item['description']}")
            if lines:
                # Discord caps a field value at 1024 characters. A grown
                # category (Rings hit 1,987 after the marriage catalogue
                # landed) gets split into continuation fields instead of
                # letting Discord reject the whole shop with a 400.
                chunks, current = [], ""
                for line in lines:
                    candidate = f"{current}\n\n{line}" if current else line
                    if len(candidate) > 1000 and current:
                        chunks.append(current)
                        current = line
                    else:
                        current = candidate
                if current:
                    chunks.append(current)
                for index, chunk in enumerate(chunks):
                    name = cat if index == 0 else f"{cat} (cont.)"
                    embed.add_field(name=name, value=chunk, inline=False)
        embed.set_footer(text="Buy with /buy — some items ask for details, e.g. /buy personal_role details: Night Owl")
        return embed

    def shop_book(self, guild_id: int, category: str | None,
                  author_id: int) -> "ShopBookView":
        """Build the paged shop book: pages of (category, items), one
        category per chapter, at most ShopBookView.PER_PAGE items to
        a page."""
        cats = [category] if category else CATEGORIES
        items = cfg_for(guild_id)["shop"]["items"]
        pages = []
        for cat in cats:
            cat_items = [item for item in items if item["category"] == cat]
            for start in range(0, len(cat_items), ShopBookView.PER_PAGE):
                pages.append((cat, cat_items[start:start + ShopBookView.PER_PAGE]))
        return ShopBookView(pages, author_id)

    @app_commands.command(name="shop", description="Browse the After Hours shop")
    @app_commands.choices(category=[app_commands.Choice(name=c, value=c) for c in CATEGORIES])
    async def shop(self, interaction: discord.Interaction, category: app_commands.Choice[str] | None = None):
        view = self.shop_book(interaction.guild_id,
                              category.value if category else None,
                              interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view)

    # ---------------- buying ----------------

    async def purchase(self, guild: discord.Guild, member, item_id: str,
                       details: str | None) -> tuple[str, bool, discord.ui.View | None]:
        """The whole buy flow minus the sending, shared by /buy and the
        prefix command. `item_id` is the raw buy query — an id, a name,
        or a catalogue number — resolved through the registry above.
        Returns (text, refused, claim_view): claim_view is set only for
        the role-color self-claim step — the slash wrapper shows it
        ephemerally with `text` as the prompt, and nothing has been
        charged yet at that point."""
        items = items_for(guild.id)
        # The query resolves through the item registry — a catalogue
        # number ("#3" or "3"), an exact id, an exact name, or a unique
        # partial name — so /buy, its autocomplete and ahc buy all land
        # on the same item the catalogue shows.
        entry, matches = registry.resolve(item_id, guild.id)
        if matches:
            return registry.ambiguous_text(item_id, matches), True, None
        if entry is None:
            number = registry.catalogue_number(item_id)
            if number is not None:
                return (f"There's no item **#{number}** — the catalogue runs to "
                        f"**#{len(registry.all_items(guild.id))}**."), True, None
            return "That item isn't in the shop anymore.", True, None
        if entry["buy_price"] is None:
            # A real item the catalogue lists but the shop doesn't sell
            # (a fish, an ore): refuse with how it's actually obtained
            # instead of pretending it doesn't exist.
            return registry.buy_refusal(entry), True, None
        item_id = entry["id"]
        if item_id not in items:
            return "That item isn't in the shop anymore.", True, None
        spec = items[item_id]
        guild_id, user_id = guild.id, member.id
        user = db.get_user(guild_id, user_id)

        if user["wallet"] < spec["price"]:
            return (f"Not enough in your wallet — **{spec['name']}** costs **{spec['price']:,}** {CODE}, "
                    f"you have **{user['wallet']:,}**. (Bank money doesn't count; withdraw first.)"), True, None

        kind = spec["kind"]
        needs_details = {
            "personal_role": "the name you want for your role",
            "role_color": "a hex color, e.g. #DCB45F",
            "gradient_color": "two hex colors, e.g. #008080 #DCB45F",
            "nickname": "the nickname you want",
        }
        if kind in needs_details and not details:
            return (f"This item needs details: {needs_details[kind]}. "
                    f"Run it again as /buy {spec['id']} details: <your choice>"), True, None
        if kind == "role_color" and not HEX_RE.match(details or ""):
            return "That doesn't look like a hex color (example: #DCB45F).", True, None
        if kind == "gradient_color":
            hexes = HEX_FIND.findall(details or "")
            if len(hexes) != 2:
                return "A gradient needs exactly two hex colors (example: #008080 #DCB45F).", True, None
            details = " ".join(h if h.startswith("#") else f"#{h}" for h in hexes)
        if kind == "personal_role" and db.get_personal_role(guild_id, user_id):
            return "You already own a personal role.", True, None
        if kind in ("role_color", "gradient_color") and not db.get_personal_role(guild_id, user_id):
            # Self-claim: if the buyer already wears a role that is ONLY theirs
            # (hand-made or granted outside the shop), let them claim it as
            # their personal role right inside this purchase — no staff needed,
            # so this scales to any server size. Nothing is charged unless
            # they pick a role and the color is applied.
            top = guild.me.top_role.position
            eligible = [r for r in member.roles
                        if not r.is_default() and not r.managed
                        and len(r.members) == 1 and r.position < top][:25]
            if not eligible:
                return ("Role colors apply to your personal role — you don't have one registered yet, and none of the "
                        "roles you wear is exclusively yours to claim. Buy **Personal Role** from the shop first, "
                        "or ask staff to link a role for you."), True, None
            view = RoleClaimView(spec, details, eligible)
            return (f"You don't have a registered personal role yet — pick which of your roles is yours, "
                    f"and **{spec['name']}** ({spec['price']:,} {CODE}) will apply to it. Nothing is charged until you pick."), False, view

        # charge first; refunds happen on staff denial
        db.add_wallet(guild_id, user_id, -spec["price"])

        if kind == "request" or spec.get("request"):
            req_id = db.create_request(guild_id, user_id, spec["id"], details or "", spec["price"])
            await self._notify_staff(guild, member, req_id, spec, details)
            await self._refresh_board(guild)
            return (f"Request **#{req_id}** sent to staff: **{spec['name']}** ({spec['price']:,} {CODE} paid). "
                    f"You'll be refunded in full if it's denied."), False, None

        # instant items
        try:
            result = await self._apply_instant(guild, member, spec, details)
        except Exception as exc:  # never keep money for a failed grant
            db.add_wallet(guild_id, user_id, spec["price"])
            return f"That purchase failed ({exc}) — you were refunded.", True, None
        return result, False, None

    @app_commands.command(name="buy", description="Buy an item from the shop — by name, id or catalogue #number")
    @app_commands.describe(item="The item's name, its id, or its catalogue #number (see /catalogue)",
                           details="What the item asks for, when it asks (a role name, a hex color, …)")
    async def buy(self, interaction: discord.Interaction, item: str,
                  details: str | None = None):
        text, refused, view = await self.purchase(interaction.guild, interaction.user, item, details)
        if view is not None:
            await interaction.response.send_message(
                embed=ui.result(text, title="🎨 Claim your personal role"), view=view, ephemeral=True)
        else:
            await interaction.response.send_message(
                embed=ui.result(text, refused, title="🛒 Purchase"), ephemeral=refused)

    @buy.autocomplete("item")
    async def buy_item_autocomplete(self, interaction: discord.Interaction, current: str):
        return _item_suggestions(current, interaction.guild_id)

    async def _apply_instant(self, guild: discord.Guild, member, spec: dict, details: str | None) -> str:
        kind = spec["kind"]
        if kind == "role_color":
            role_id = db.get_personal_role(guild.id, member.id)
            role = guild.get_role(role_id)
            if role is None:
                raise RuntimeError("your personal role no longer exists")
            color = discord.Color(int(details.lstrip("#"), 16))
            await role.edit(color=color)
            await lift_above_ranks(role)
            return f"🎨 Your personal role **{role.name}** is now {details.upper()}."
        if kind == "gradient_color":
            role_id = db.get_personal_role(guild.id, member.id)
            role = guild.get_role(role_id)
            if role is None:
                raise RuntimeError("your personal role no longer exists")
            hexes = HEX_FIND.findall(details or "")
            primary = discord.Color(int(hexes[0].lstrip("#"), 16))
            secondary = discord.Color(int(hexes[1].lstrip("#"), 16))
            await role.edit(color=primary, secondary_color=secondary)
            await lift_above_ranks(role)
            return (f"🌈 Your personal role **{role.name}** now fades "
                    f"{hexes[0].upper()} → {hexes[1].upper()} (gradient needs a boosted server — "
                    "if it shows as a solid color, that's Discord's boost gate).")
        if kind == "auto_role":
            role = discord.utils.get(guild.roles, name=spec["role"])
            if role is None:
                raise RuntimeError(f"the role '{spec['role']}' hasn't been created in this server yet")
            if role in member.roles:
                raise RuntimeError("you already have that role")
            await member.add_roles(role)
            return f"✅ **{spec['role']}** is yours. Welcome to the club."
        if kind == "collectible":
            db.add_user_item(guild.id, member.id, spec["id"])
            return f"✨ **{spec['name']}** added to your profile's collection."
        if kind == "wedding_ring":
            # Rings are per-instance (a member can hold several, each
            # of a tier, and a gifted one carries its giver's name), so
            # they live in the rings table, not in user_items.
            db.add_ring(guild.id, member.id, tier=spec["id"])
            return (f"💍 **{spec['name']}** is yours — it shows in your profile's collection. "
                    f"Propose with /marryrequest and it goes to your partner, labeled with your "
                    f"name; if the wedding doesn't happen, it comes back to you.")
        if kind == "pickaxe":
            # Pickaxes are consumable stacks (quantity + the in-hand
            # one's durability), so they live in the pickaxes table,
            # not in user_items. Stats come from mining.pickaxes.
            cfg = cfg_for(guild.id)
            tier = pickaxes.tier_by_id(cfg, spec["id"])
            if tier is None:
                raise RuntimeError(f"no pickaxe tier configured for {spec['id']}")
            best = pickaxes.best_owned(cfg, db.get_pickaxes(guild.id, member.id))
            row = db.add_pickaxe(guild.id, member.id, spec["id"], tier["durability"])
            note = ""
            if best is not None and best["tier"] > tier["tier"]:
                note = (f" Your **{best['name']}** is still the one that will swing — "
                        f"this one waits its turn.")
            return (f"⛏️ **{spec['name']}** is yours — {tier['durability']} swings in it "
                    f"(you now hold {row['qty']} of this tier). Your best pickaxe swings "
                    f"on its own when you /mining.{note}")
        raise RuntimeError(f"unknown item kind {kind}")

    # ---------------- staff approval flow ----------------

    async def _notify_staff(self, guild: discord.Guild, member, req_id: int, spec: dict, details: str | None):
        channel_id = cfg_for(guild.id)["shop"].get("staff_channel_id")
        if not channel_id:
            return
        channel = guild.get_channel(channel_id)
        if channel is None:
            return
        embed = ui.embed(title=f"🛎️ Shop request #{req_id}")
        ui.stats(embed, [
            ("Buyer", member.mention),
            ("Item", f"**{spec['name']}**"),
            ("Price", ui.money(spec["price"])),
        ])
        embed.add_field(name="Details", value=details or "—", inline=False)
        embed.add_field(name="Next step",
                        value=f"Approve with /approvepurchase {req_id} or deny with /deny {req_id} "
                              f"(denial refunds the buyer).",
                        inline=False)
        role_ids = [r for r in db.get_overrides(guild.id).get("order_ping_role_ids", "").split(",") if r]
        mentions = " ".join(f"<@&{r}>" for r in role_ids if guild.get_role(int(r)) is not None)
        await channel.send(content=mentions or None, embed=embed,
                           allowed_mentions=discord.AllowedMentions(roles=True, users=False, everyone=False))

    @app_commands.command(name="requests", description="[Staff] Browse pending shop requests (arrow buttons flip pages)")
    @app_commands.check(staff_check)
    async def requests(self, interaction: discord.Interaction):
        rows = db.pending_requests(interaction.guild_id, limit=200)
        if not rows:
            await interaction.response.send_message(
                embed=ui.result("No pending requests.", title="🛒 Requests"), ephemeral=True)
            return
        view = RequestsView(rows, interaction.user.id)
        await interaction.response.send_message(embed=view.embed(), view=view, ephemeral=True)

    @app_commands.command(name="approvepurchase", description="[Staff] Approve a shop purchase request and apply its effect")
    @app_commands.check(staff_check)
    async def approve(self, interaction: discord.Interaction, request_id: int):
        await interaction.response.defer(ephemeral=True)
        req = db.get_request(request_id)
        if req is None or req["guild_id"] != interaction.guild_id or req["status"] != "pending":
            await interaction.followup.send(embed=ui.result("No such pending request.", refused=True))
            return
        spec = ITEMS.get(req["item_id"], {})
        member = interaction.guild.get_member(req["user_id"])
        if member is None:
            await interaction.followup.send(embed=ui.result("That member has left the server.", refused=True))
            return
        try:
            note = await self._apply_request(interaction, req, spec, member)
        except discord.Forbidden:
            await interaction.followup.send(
                embed=ui.result("I don't have permission to do that — check my role position and "
                                "permissions, then approve again.", refused=True),
                ephemeral=True)
            return
        except Exception as exc:
            await interaction.followup.send(
                embed=ui.result(f"Applying it failed ({exc}). The request is still pending.", refused=True),
                ephemeral=True)
            return
        db.set_request_status(request_id, "approved")
        await self._refresh_board(interaction.guild)
        await interaction.followup.send(
            embed=ui.embed(title=f"✅ Request #{request_id} approved", description=note, color=ui.SUCCESS),
            ephemeral=True)
        try:
            await member.send(embed=ui.embed(
                title="✅ Shop request approved",
                description=f"Your shop request **{spec.get('name', req['item_id'])}** was approved. {note}",
                color=ui.SUCCESS))
        except discord.Forbidden:
            pass

    async def _apply_request(self, interaction: discord.Interaction, req, spec: dict, member: discord.Member) -> str:
        item_id, details = req["item_id"], req["details"]
        if item_id == "personal_role":
            role = await interaction.guild.create_role(name=details[:100] or f"{member.display_name}'s role")
            await member.add_roles(role)
            db.set_personal_role(interaction.guild_id, member.id, role.id)
            return f"Personal role **{role.name}** created and assigned."
        if item_id == "nickname":
            await member.edit(nick=details[:32])
            return f"Nickname set to **{details[:32]}**."
        if item_id == "role_icon":
            role_id = db.get_personal_role(interaction.guild_id, member.id)
            role = interaction.guild.get_role(role_id) if role_id else None
            if role is None:
                return "Approved — but they have no personal role, so staff should set the icon manually once they do."
            return ("Approved. Role icons need a boosted server (level 2) and an image — "
                    "staff can set it on the role from the details the buyer provided.")
        return "Approved."

    @app_commands.command(name="deny", description="[Staff] Deny a shop request (buyer is refunded in full)")
    @app_commands.check(staff_check)
    async def deny(self, interaction: discord.Interaction, request_id: int):
        req = db.get_request(request_id)
        if req is None or req["guild_id"] != interaction.guild_id or req["status"] != "pending":
            await interaction.response.send_message(
                embed=ui.result("No such pending request.", refused=True), ephemeral=True)
            return
        db.set_request_status(request_id, "denied")
        db.add_wallet(interaction.guild_id, req["user_id"], req["price"])
        await self._refresh_board(interaction.guild)
        await interaction.response.send_message(
            embed=ui.embed(title=f"❌ Request #{request_id} denied",
                           description=f"{ui.money(req['price'])} refunded to <@{req['user_id']}>.",
                           color=ui.ERROR),
            ephemeral=True)
        member = interaction.guild.get_member(req["user_id"])
        if member is not None:
            try:
                await member.send(embed=ui.embed(
                    title=f"❌ Shop request #{request_id} denied",
                    description=f"Your request was denied and {ui.money(req['price'])} was refunded to your wallet.",
                    color=ui.ERROR))
            except discord.Forbidden:
                pass


async def setup(bot: commands.Bot):
    await bot.add_cog(Shop(bot))
