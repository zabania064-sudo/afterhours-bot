"""Phase 5 marriage & family: board requests, mod-run ceremonies,
merged banks, children and adoption by consent, mediated divorce, and
the drawn family tree.

Flow rules (the customer's spec):
- Proposing takes a wedding ring (bought in the shop — seven tiers,
  any of them works): /marryrequest refuses without one — checked
  before everything else, so a ringless proposal never counts as a
  cheating attempt. Filing sends the ring to the partner, labeled
  with the proposer; it settles there when the wedding completes
  and returns to the proposer when it doesn't.
- Couples file /marryrequest; it lands on the staff board WITH the
  requirements printed on it. A mod runs the ceremony with /marryusers;
  both partners press their own "I do" button, and the spectator role
  (set with /setweddingrole) is pinged to watch.
- Trying to marry while already married (to someone else) is cheating:
  the attempt is blocked, the married party pays the cheat fine and is
  restricted from games.
- Children arrive by consent only: the other spouse agrees through a
  private in-server ping (never a DM), then the child agrees too.
- Divorce is requested by a spouse, mediated by a mod, costs the
  requester the divorce penalty, splits a merged bank evenly (odd
  remainder to the wife), and settles the couple's child links.
- A parent can /disown a child (the child's links to BOTH parents are
  cut; their own marriage and children stay), and any two unrelated
  members at the sibling level can bond as siblings by consent.
"""
import asyncio
import io
import time
from datetime import datetime, timezone

import discord
from discord import app_commands
from discord.ext import commands

from core import db, family, http, tree, ui
from core.config import CONFIG
from core.settings import cfg_for
from core.staff import is_staff, staff_check

CODE = CONFIG["currency_code"]
SPECTATOR_KEY = "wedding_spectator_role_id"
BOARD_KEY = "family_board_message_id"


def _spectator_role_id(guild_id: int) -> int | None:
    raw = db.get_overrides(guild_id).get(SPECTATOR_KEY)
    return int(raw) if raw and raw.isdigit() else None


def _date(ts: float) -> str:
    return datetime.fromtimestamp(ts, timezone.utc).strftime("%Y-%m-%d")


# ---------------- consent plumbing ----------------

class DecisionView(discord.ui.View):
    """The Agree/Decline pair inside the EPHEMERAL message a ConsentView
    opens — only the target ever sees it."""

    def __init__(self, owner: "ConsentView"):
        super().__init__(timeout=owner.timeout)
        self.owner = owner

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.owner.target.id

    @discord.ui.button(label="Agree", style=discord.ButtonStyle.success)
    async def agree(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.owner.resolve(True)
        await interaction.response.edit_message(embed=ui.result("✅ You agreed."), view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.owner.resolve(False)
        await interaction.response.edit_message(embed=ui.result("❌ You declined.", refused=True), view=None)


class ConsentView(discord.ui.View):
    """A private in-server consent ask: the PUBLIC message only pings
    the target and carries a View button; the actual question and the
    Agree/Decline buttons live in an ephemeral message only the target
    can open. No DMs anywhere in the flow."""

    def __init__(self, target, detail: str, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.target = target
        self.detail = detail
        self.result: bool | None = None
        self.event = asyncio.Event()
        self.message: discord.Message | None = None

    @discord.ui.button(label="View", style=discord.ButtonStyle.primary, emoji="💌")
    async def view_button(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id != self.target.id:
            await interaction.response.send_message(
                embed=ui.result("This request isn't for you.", refused=True), ephemeral=True)
            return
        embed = ui.embed(title="💌 A private family request", description=self.detail)
        await interaction.response.send_message(embed=embed, view=DecisionView(self), ephemeral=True)

    def resolve(self, value: bool) -> None:
        if self.result is not None:
            return
        self.result = value
        for child in self.children:
            child.disabled = True
        self.event.set()
        self.stop()

    async def wait_result(self) -> bool | None:
        await self.event.wait()
        return self.result

    def on_timeout(self):
        self.event.set()


class ConfirmView(discord.ui.View):
    """A plain public yes/no for one named member (mergebank)."""

    def __init__(self, allowed_id: int, timeout: float = 300):
        super().__init__(timeout=timeout)
        self.allowed_id = allowed_id
        self.result: bool | None = None
        self.event = asyncio.Event()
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.allowed_id:
            await interaction.response.send_message(
                embed=ui.result("Only the other spouse can answer this.", refused=True), ephemeral=True)
            return False
        return True

    def _finish(self, value: bool):
        self.result = value
        for child in self.children:
            child.disabled = True
        self.event.set()
        self.stop()

    @discord.ui.button(label="Confirm", style=discord.ButtonStyle.success)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._finish(True)
        await interaction.response.edit_message(embed=ui.result("✅ Confirmed."), view=None)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        self._finish(False)
        await interaction.response.edit_message(embed=ui.result("❌ Declined.", refused=True), view=None)

    async def wait_result(self) -> bool | None:
        await self.event.wait()
        return self.result

    def on_timeout(self):
        self.event.set()


# ---------------- ceremony + divorce views ----------------

class CeremonyView(discord.ui.View):
    """The wedding itself: each partner presses their OWN "I do"."""

    def __init__(self, cog: "Marriage", guild: discord.Guild, husband, wife, timeout: float):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.guild = guild
        self.husband = husband
        self.wife = wife
        self.said: set[int] = set()
        self.done = False
        self.message: discord.Message | None = None

    def embed(self, result: str = "", color: discord.Color = ui.ACCENT) -> discord.Embed:
        """The vow board as a house embed: one labeled field per
        partner with their vow status, and the outcome as a Result
        field once the ceremony resolves."""
        h = "✅" if self.husband.id in self.said else "💍"
        w = "✅" if self.wife.id in self.said else "💍"
        embed = ui.embed(title="💒 Wedding Ceremony", color=color)
        ui.stats(embed, [
            ("Husband", f"{h} **{self.husband.display_name}** — press **I do**"),
            ("Wife", f"{w} **{self.wife.display_name}** — press **I do**"),
        ])
        if result:
            embed.add_field(name="Result", value=result, inline=False)
        return embed

    async def _vow(self, interaction: discord.Interaction, who):
        if interaction.user.id != who.id:
            await interaction.response.send_message(
                embed=ui.result("This vow isn't yours to say.", refused=True), ephemeral=True)
            return
        if who.id in self.said:
            await interaction.response.send_message(
                embed=ui.result("You already said it. 💍"), ephemeral=True)
            return
        self.said.add(who.id)
        if len(self.said) == 2:
            await self._complete(interaction)
        else:
            await interaction.response.edit_message(embed=self.embed(), view=self)

    @discord.ui.button(label="I do (husband)", style=discord.ButtonStyle.success, emoji="💍")
    async def vow_husband(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vow(interaction, self.husband)

    @discord.ui.button(label="I do (wife)", style=discord.ButtonStyle.success, emoji="💍")
    async def vow_wife(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._vow(interaction, self.wife)

    @discord.ui.button(label="Decline", style=discord.ButtonStyle.danger)
    async def decline(self, interaction: discord.Interaction, button: discord.ui.Button):
        if interaction.user.id not in (self.husband.id, self.wife.id):
            await interaction.response.send_message(
                embed=ui.result("Only the couple can call this off.", refused=True), ephemeral=True)
            return
        self.done = True
        for child in self.children:
            child.disabled = True
        self.stop()
        # The wedding is off: the proposal ring goes back to the proposer.
        self.cog._ceremony_ring(self.guild.id, self.husband.id, self.wife.id, completed=False)
        await interaction.response.edit_message(
            embed=self.embed(f"💔 **{interaction.user.display_name}** declined. The ceremony is off.",
                             color=ui.ERROR),
            view=self)

    async def _complete(self, interaction: discord.Interaction):
        self.done = True
        for child in self.children:
            child.disabled = True
        self.stop()
        guild_id = self.guild.id
        db.create_marriage(guild_id, self.husband.id, self.wife.id, time.time())
        req = db.find_pending_family_request(guild_id, "marriage", self.husband.id, self.wife.id)
        if req is not None:
            # The wedding happened: the proposal ring settles with the recipient.
            family.settle_proposal_ring(guild_id, req)
            db.set_family_request_status(req["id"], "done")
            await self.cog._refresh_board(self.guild)
        await interaction.response.edit_message(
            embed=self.embed("🎉 **Both said “I do”!**", color=ui.SUCCESS), view=self)
        embed = ui.embed(
            title=f"💍 {self.husband.display_name} & {self.wife.display_name} are now married!",
            description=(f"🎉 Everyone congratulate {self.husband.mention} and {self.wife.mention} — "
                         f"they just tied the knot!"),
            color=ui.SUCCESS)
        ui.stats(embed, [
            ("Married on", f"**{_date(time.time())}**"),
            ("Next steps", "/mergebank to join your banks • /havechild when you're ready • "
                           "/familytree to watch the family grow"),
        ], inline=False)
        if interaction.channel is not None:
            await interaction.channel.send(embed=embed)

    async def on_timeout(self):
        if self.done:
            return
        self.done = True
        for child in self.children:
            child.disabled = True
        # The wedding didn't happen: the proposal ring goes back to the proposer.
        self.cog._ceremony_ring(self.guild.id, self.husband.id, self.wife.id, completed=False)
        if self.message is None:
            return
        try:
            await self.message.edit(
                embed=self.embed("⌛ The ceremony timed out — not everyone said “I do”.",
                                 color=ui.WARNING),
                view=self)
        except discord.HTTPException:
            pass


class DivorceView(discord.ui.View):
    """Staff-only mediation controls: what happens to the children."""

    def __init__(self, cog: "Marriage", request_row, marriage):
        super().__init__(timeout=600)
        self.cog = cog
        self.request = request_row
        self.marriage = marriage
        self.done = False
        self.message: discord.Message | None = None

    def embed(self, status: str) -> discord.Embed:
        """The mediation box in its closed state (cancelled / timed
        out): the couple and the outcome, buttons gone."""
        embed = ui.embed(title="⚖️ Divorce mediation")
        embed.add_field(name="Couple",
                        value=f"<@{self.marriage['husband_id']}> & <@{self.marriage['wife_id']}>",
                        inline=False)
        embed.add_field(name="Status", value=status, inline=False)
        return embed

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if not is_staff(interaction):
            await interaction.response.send_message(
                embed=ui.result("Only staff can mediate a divorce.", refused=True), ephemeral=True)
            return False
        return True

    async def _run(self, interaction: discord.Interaction, choice: str, keeper_id: int | None, label: str):
        if self.done:
            return
        self.done = True
        for child in self.children:
            child.disabled = True
        self.stop()
        await self.cog._finish_divorce(interaction, self.request, self.marriage, choice, keeper_id, label, self)

    @discord.ui.button(label="Dissolve child links", style=discord.ButtonStyle.danger)
    async def dissolve(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run(interaction, "dissolve", None, "the child links were dissolved")

    @discord.ui.button(label="Children stay with the husband", style=discord.ButtonStyle.primary)
    async def keep_husband(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run(interaction, "keep", self.marriage["husband_id"], "the children stay with the husband")

    @discord.ui.button(label="Children stay with the wife", style=discord.ButtonStyle.primary)
    async def keep_wife(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._run(interaction, "keep", self.marriage["wife_id"], "the children stay with the wife")

    @discord.ui.button(label="Cancel mediation", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        if self.done:
            return
        self.done = True
        for child in self.children:
            child.disabled = True
        self.stop()
        await interaction.response.edit_message(
            embed=self.embed("Mediation cancelled — the request stays on the board."), view=self)

    async def on_timeout(self):
        if self.done or self.message is None:
            return
        self.done = True
        for child in self.children:
            child.disabled = True
        try:
            await self.message.edit(
                embed=self.embed("Mediation timed out — the request stays on the board."), view=self)
        except discord.HTTPException:
            pass


# ---------------- the cog ----------------

class BoardWipeView(discord.ui.View):
    """The /boardwipe confirm step: wiping the family board cancels
    real proposals, so it takes a second tap — and only from the
    staffer who asked."""

    def __init__(self, cog: "Marriage", guild: discord.Guild, staff_id: int,
                 timeout: float = 120):
        super().__init__(timeout=timeout)
        self.cog = cog
        self.guild = guild
        self.staff_id = staff_id
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        return interaction.user.id == self.staff_id

    @discord.ui.button(label="Wipe the board", style=discord.ButtonStyle.danger)
    async def confirm(self, interaction: discord.Interaction, button: discord.ui.Button):
        marriages, divorces = self.cog.wipe_family_board(self.guild.id)
        await self.cog._refresh_board(self.guild)
        await interaction.response.edit_message(
            embed=ui.result(f"💒 Board wiped — **{marriages + divorces}** requests cancelled "
                            f"({marriages} marriage, {divorces} divorce). Proposal rings "
                            "went back to their proposers.", title="💒 Family board"),
            view=None)

    @discord.ui.button(label="Keep the board", style=discord.ButtonStyle.secondary)
    async def cancel(self, interaction: discord.Interaction, button: discord.ui.Button):
        await interaction.response.edit_message(
            embed=ui.result("Board left as it is.", title="💒 Family board"), view=None)

    async def on_timeout(self):
        if self.message is not None:
            try:
                await self.message.edit(view=None)
            except discord.HTTPException:
                pass


class Marriage(commands.Cog):
    def __init__(self, bot):
        self.bot = bot

    # ---------- staff board ----------

    # The board's table columns: (header, width), sized for a phone —
    # the whole table is 47 display columns. Names ride as plain
    # text, cleaned and clipped (ui.clean_name): a monospace table
    # can't hold clickable mentions, and decorated names break its
    # alignment. The request ID is the handle; staff run the
    # ceremony from it with /marryusers request_id.
    _BOARD_COLUMNS = [("ID", 6), ("Couple", 17), ("Type", 8), ("Filed", 10)]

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
        embed = ui.embed(
            title="💒 Family Requests — Staff Board",
            description=("Marriage and divorce requests land here. Run the ceremony with "
                         "**/marryusers** (the two members, or just the board number via "
                         "**request_id**), mediate a divorce with **/divorceusers**."))
        if pending is None:
            pending = db.pending_family_requests(guild_id, limit=200)
        names = names or {}
        if not pending:
            embed.add_field(name="Queue", value="No family requests waiting.", inline=False)
            return embed
        rows = []
        for pos, r in enumerate(pending, 1):
            a = names.get(r["user_id"], f"User {r['user_id']}")
            b = names.get(r["partner_id"], f"User {r['partner_id']}")
            couple = f"{ui.clean_name(a, 7)} + {ui.clean_name(b, 7)}"
            rows.append((f"#{pos}", couple,
                         "Marriage" if r["kind"] == "marriage" else "Divorce",
                         _date(r["created_at"]) if r["created_at"] else "—"))
        block, hidden = ui.table(self._BOARD_COLUMNS, rows)
        # The table rides in the description, not a field — a field
        # value caps at 1024 chars and a full table outgrows it.
        embed.description += "\n\n" + block
        if hidden:
            embed.description += f"\n+{hidden} more pending."
        embed.set_footer(text="Handle with /marryusers (members or request_id) or /divorceusers <user> (divorces). This board updates itself.")
        return embed

    async def _refresh_board(self, guild: discord.Guild):
        channel_id = cfg_for(guild.id)["shop"]["staff_channel_id"]
        if not channel_id:
            return
        channel = guild.get_channel(int(channel_id))
        if channel is None:
            return
        overrides = db.get_overrides(guild.id)
        message_id = overrides.get(BOARD_KEY)
        pending = db.pending_family_requests(guild.id, limit=200)
        ids = [r["user_id"] for r in pending] + [r["partner_id"] for r in pending]
        names = await self._display_names(guild, ids)
        embed = self._board_embed(guild.id, pending, names)
        try:
            if message_id and message_id.isdigit():
                message = await channel.fetch_message(int(message_id))
                await message.edit(embed=embed)
            else:
                sent = await channel.send(embed=embed)
                db.set_override(guild.id, BOARD_KEY, str(sent.id))
        except discord.HTTPException:
            pass

    @commands.Cog.listener()
    async def on_ready(self):
        for guild in self.bot.guilds:
            await self._refresh_board(guild)

    # ---------- cheating ----------

    def _cheating_note(self, guild_id: int, cheaters) -> str:
        cfg = family.marriage_cfg(guild_id)
        parts = []
        for user in cheaters:
            taken, until = family.apply_cheat_penalty(guild_id, user.id)
            parts.append(f"{user.mention} — fine of **{taken:,} {CODE}** taken "
                         f"(wallet first, then bank) and restricted from games for "
                         f"**{family.fmt_duration(cfg['cheat_restrict_seconds'])}**")
        return ("🚫 **Marriage blocked — cheating attempt.** Someone here is already married.\n"
                + "\n".join(parts))

    def _married_blockers(self, guild_id: int, a, b):
        """(cheaters, already_a_couple): the married parties who would be
        cheating by entering this pairing. Two people married to EACH
        OTHER are not cheating — they just can't marry twice."""
        ma = db.get_marriage(guild_id, a.id)
        mb = db.get_marriage(guild_id, b.id)
        if ma is not None and family.spouse_of(ma, a.id) == b.id:
            return [], True
        cheaters = []
        if ma is not None:
            cheaters.append(a)
        if mb is not None:
            cheaters.append(b)
        return cheaters, False

    def _cooldown_refusal(self, guild_id: int, husband, wife) -> str | None:
        """The /marryusers remarriage-cooldown gate: a refusal naming
        whoever is still waiting out a divorce cooldown, or None."""
        lines = []
        for person in (husband, wife):
            block = family.remarry_block_text(guild_id, person.id)
            if block:
                lines.append(f"• **{person.display_name}** is {block}")
        if not lines:
            return None
        return ("Can't marry them yet — remarriage cooldown:\n" + "\n".join(lines))

    # ---------- request embeds (the designed filings) ----------
    # file_marry_request / file_divorce_request keep returning
    # (text, refused) — the text is the record the harnesses assert —
    # and these builders turn a filed request into its structured box:
    # title with the request id, couple, requirements or cost as clean
    # lines, and the next step. The no-staff-channel fallback note
    # rides as its own field, never buried in a text wall.

    @staticmethod
    def _cheating_text_embed(text: str) -> discord.Embed:
        lines = text.split("\n")
        embed = ui.embed(title="🚫 Marriage blocked — cheating attempt", color=ui.ERROR,
                         description="Someone in this pairing is already married to someone else.")
        if len(lines) > 1:
            embed.add_field(name="Penalties applied", value="\n".join(lines[1:]), inline=False)
        return embed

    def _cheating_embed(self, guild_id: int, cheaters) -> discord.Embed:
        """Apply the cheat penalties (via _cheating_note) and present
        them as a designed notice."""
        return self._cheating_text_embed(self._cheating_note(guild_id, cheaters))

    def marry_request_embed(self, guild_id: int, requester, partner,
                            text: str, refused: bool) -> discord.Embed:
        if refused:
            return ui.result(text, refused=True, title="💍 Marriage request")
        if text.startswith("🚫"):
            return self._cheating_text_embed(text)
        req = db.find_pending_family_request(guild_id, "marriage", requester.id, partner.id)
        num = db.family_board_number(guild_id, req["id"]) if req else None
        title = f"💍 Marriage request #{num} filed" if num else "💍 Marriage request filed"
        embed = ui.embed(title=title)
        embed.add_field(name="Couple", value=f"{requester.mention} + {partner.mention}", inline=False)
        embed.add_field(name="Requirements",
                        value="\n".join(f"• {line}" for line in family.requirements_lines(guild_id)),
                        inline=False)
        embed.add_field(name="Next step",
                        value="A mod picks this up and runs the ceremony with /marryusers.",
                        inline=False)
        if not cfg_for(guild_id)["shop"]["staff_channel_id"]:
            embed.add_field(name="📌 Note",
                            value="No staff channel is set, so this request is posted here — "
                                  "a mod can set one with /setstaffchannel.",
                            inline=False)
        return embed

    def divorce_request_embed(self, guild: discord.Guild, requester,
                              text: str, refused: bool) -> discord.Embed:
        if refused:
            return ui.result(text, refused=True, title="💔 Divorce request")
        guild_id = guild.id
        cfg = family.marriage_cfg(guild_id)
        marriage = db.get_marriage(guild_id, requester.id)
        spouse_id = family.spouse_of(marriage, requester.id) if marriage else None
        req = (db.find_pending_family_request(guild_id, "divorce", requester.id, spouse_id)
               if spouse_id else None)
        num = db.family_board_number(guild_id, req["id"]) if req else None
        title = f"💔 Divorce request #{num} filed" if num else "💔 Divorce request filed"
        embed = ui.embed(title=title)
        embed.add_field(name="Couple", value=f"{requester.mention} & <@{spouse_id}>", inline=False)
        embed.add_field(name="Cost",
                        value=f"{ui.money(cfg['divorce_penalty'])} — paid by the requester when a mod "
                              f"completes it (wallet first, then bank)",
                        inline=False)
        embed.add_field(name="Bank",
                        value="A merged bank splits evenly — the odd remainder goes to the wife.",
                        inline=False)
        embed.add_field(name="Next step",
                        value="A mod picks this up and mediates what happens to the children.",
                        inline=False)
        if not cfg_for(guild_id)["shop"]["staff_channel_id"]:
            embed.add_field(name="📌 Note",
                            value="No staff channel is set, so this request is posted here.",
                            inline=False)
        return embed

    # ---------- shared flows (slash + prefix) ----------

    def _ceremony_ring(self, guild_id: int, husband_id: int, wife_id: int, completed: bool):
        """Settle or return the ring the couple's pending marriage
        request moved: a completed ceremony leaves it with the
        recipient; a ceremony that ends any other way (declined,
        timed out, called off) hands it back to the proposer. A
        ceremony run with no request behind it moves nothing."""
        req = db.find_pending_family_request(guild_id, "marriage", husband_id, wife_id)
        if req is None:
            return
        if completed:
            family.settle_proposal_ring(guild_id, req)
        else:
            family.return_proposal_ring(guild_id, req)

    async def file_marry_request(self, guild: discord.Guild, requester, partner):
        """Returns (text, refused). The proposal sends the proposer's
        default ring pick — a shop-bought one first, then the oldest
        held; there is no way to name a tier."""
        guild_id = guild.id
        if partner.id == requester.id:
            return "You can't marry yourself.", True
        if getattr(partner, "bot", False):
            return "Bots can't marry.", True
        # The ring gate comes FIRST, before the cheating logic: a
        # proposal that never files for want of a ring is not an
        # attempt, and must never draw the cheating penalty.
        if not family.owns_ring(guild_id, requester.id):
            return ("💍 You need a **Wedding Ring** to propose — buy one in /shop first. "
                    "When you propose, the ring goes to your partner."), True
        cheaters, couple = self._married_blockers(guild_id, requester, partner)
        if couple:
            return "You two are already married — to each other. 💍", True
        if cheaters:
            return self._cheating_note(guild_id, cheaters), False
        for person in (requester, partner):
            block = family.remarry_block_text(guild_id, person.id)
            if block:
                return (f"⏳ {person.mention} is {block}. "
                        f"Divorced partners can only remarry once the wait is over."), True
        if db.find_pending_family_request(guild_id, "marriage", requester.id, partner.id):
            return "There's already a marriage request open for you two — a mod will pick it up.", True
        # The requirements gate: a couple that does not meet the
        # marriage requirements never reaches the board. The proposer
        # hears what is missing instead — privately, since the slash
        # handler sends refusals ephemerally — and no ring moves.
        # Checked with the proposer standing as the husband, the same
        # convention the board ceremony uses.
        problems = family.check_marry(guild_id, requester.id, partner.id)
        if problems:
            return ("💍 **Not filed** — you two don't meet the marriage requirements "
                    "yet, so nothing went to the board:\n"
                    + "\n".join(f"• {p}" for p in problems)), True
        req_id = db.create_family_request(guild_id, "marriage", requester.id, partner.id)
        # Filing IS the proposal: one of the proposer's rings moves to
        # the partner right now, labeled with the proposer. It settles
        # there if the wedding completes and comes back if it doesn't.
        req_row = db.get_family_request(req_id)
        family.give_proposal_ring(guild_id, req_row)
        req_row = db.get_family_request(req_id)
        ring = db.get_ring(req_row["ring_id"]) if req_row is not None else None
        ring_name = family.ring_tier_name(family.ring_tier_of(ring)) if ring else "Wedding Ring"
        board_no = db.family_board_number(guild_id, req_id)
        text = (f"💍 **Marriage request #{board_no} filed** — {requester.mention} + {partner.mention}\n"
                f"💍 Your **{ring_name}** went to {partner.mention} with the proposal — "
                f"it comes back to you if the wedding doesn't happen.\n"
                f"{family.requirements_text(guild_id)}\n"
                f"A mod will pick it up and run the ceremony with /marryusers.")
        if cfg_for(guild_id)["shop"]["staff_channel_id"]:
            await self._refresh_board(guild)
        else:
            text += "\n(No staff channel is set, so this request is posted here — a mod can set one with /setstaffchannel.)"
        return text, False

    async def _consent_round(self, channel, target, ping_text: str, detail: str, cfg) -> bool | None:
        view = ConsentView(target, detail, timeout=cfg["consent_timeout_seconds"])
        message = await channel.send(ping_text, view=view)
        view.message = message
        result = await view.wait_result()
        outcome = {True: "✅ answered: **agreed**.", False: "❌ answered: **declined**.",
                   None: "⌛ expired with no answer."}[result]
        try:
            await message.edit(content=f"{ping_text}\n{outcome}", view=None)
        except discord.HTTPException:
            pass
        return result

    async def begin_havechild(self, channel, invoker, child) -> str | None:
        """Validate synchronously; on success spawn the consent chain.
        Returns a refusal string, or None when the flow is running."""
        guild = channel.guild
        guild_id = guild.id
        if child.id == invoker.id:
            return "You can't have yourself as a child."
        if getattr(child, "bot", False):
            return "Bots can't join a family."
        marriage = db.get_marriage(guild_id, invoker.id)
        if marriage is None:
            return "Only married couples can use /havechild — /adopt works without a marriage."
        problem = family.check_child_candidate(guild_id, child.id, (marriage["husband_id"], marriage["wife_id"]))
        if problem:
            return problem
        spouse = guild.get_member(family.spouse_of(marriage, invoker.id))
        if spouse is None:
            return "Couldn't find your spouse in this server."
        asyncio.create_task(self._havechild_flow(channel, invoker, spouse, child, marriage))
        return None

    async def _havechild_flow(self, channel, invoker, spouse, child, marriage):
        guild_id = channel.guild.id
        cfg = family.marriage_cfg(guild_id)
        detail = (f"💌 **{invoker.display_name}** wants to have a child with you: "
                  f"**{child.display_name}**. If you agree, they'll get asked next.")
        result = await self._consent_round(
            channel, spouse, f"💌 {spouse.mention} — a private family request is waiting. Tap **View**.",
            detail, cfg)
        if result is not True:
            await channel.send(embed=ui.result(
                "👶 The child request was cancelled." if result is False
                else "👶 The child request expired.", title="👶 Child request"))
            return
        detail2 = (f"👶 **{invoker.display_name}** & **{spouse.display_name}** want you to join "
                   f"their family as their child. Agree?")
        result = await self._consent_round(
            channel, child, f"👶 {child.mention} — a private family request is waiting. Tap **View**.",
            detail2, cfg)
        if result is not True:
            await channel.send(embed=ui.result(
                "👶 The child request was cancelled." if result is False
                else "👶 The child request expired.", title="👶 Child request"))
            return
        problem = family.check_child_candidate(guild_id, child.id, (marriage["husband_id"], marriage["wife_id"]))
        if problem:
            await channel.send(embed=ui.result(f"👶 That fell through: {problem}",
                                               refused=True, title="👶 Child request"))
            return
        db.add_child(guild_id, child.id, marriage["husband_id"], marriage["wife_id"])
        embed = ui.embed(
            title=f"👶 Welcome to the family, {child.display_name}!",
            description=(f"🎉 {invoker.mention} and {spouse.mention} are now the proud parents "
                         f"of {child.mention}!"),
            color=ui.SUCCESS)
        embed.add_field(name="Next step", value="See the whole tree with /familytree.", inline=False)
        await channel.send(embed=embed)

    async def begin_adopt(self, channel, adopter, child) -> str | None:
        guild = channel.guild
        guild_id = guild.id
        if child.id == adopter.id:
            return "You can't adopt yourself."
        if getattr(child, "bot", False):
            return "Bots can't join a family."
        problems = family.check_adopt(guild_id, adopter.id)
        if problems:
            return "You don't meet the adoption requirements yet: " + "; ".join(problems) + "."
        marriage = db.get_marriage(guild_id, adopter.id)
        parents = (marriage["husband_id"], marriage["wife_id"]) if marriage else (adopter.id, None)
        problem = family.check_child_candidate(guild_id, child.id, tuple(p for p in parents if p))
        if problem:
            return problem
        asyncio.create_task(self._adopt_flow(channel, adopter, child, parents))
        return None

    async def _adopt_flow(self, channel, adopter, child, parents):
        guild_id = channel.guild.id
        cfg = family.marriage_cfg(guild_id)
        detail = f"👶 **{adopter.display_name}** wants to adopt you into their family. Agree?"
        result = await self._consent_round(
            channel, child, f"👶 {child.mention} — a private family request is waiting. Tap **View**.",
            detail, cfg)
        if result is not True:
            await channel.send(embed=ui.result(
                "👶 The adoption was cancelled." if result is False
                else "👶 The adoption request expired.", title="👶 Adoption"))
            return
        problem = family.check_child_candidate(guild_id, child.id, tuple(p for p in parents if p))
        if problem:
            await channel.send(embed=ui.result(f"👶 That fell through: {problem}",
                                               refused=True, title="👶 Adoption"))
            return
        db.add_child(guild_id, child.id, parents[0], parents[1])
        who = adopter.mention if parents[1] is None else f"<@{parents[0]}> and <@{parents[1]}>"
        embed = ui.embed(
            title=f"👶 Welcome to the family, {child.display_name}!",
            description=f"🎉 {who} adopted {child.mention}!",
            color=ui.SUCCESS)
        embed.add_field(name="Next step", value="See the whole tree with /familytree.", inline=False)
        await channel.send(embed=embed)

    def do_disown(self, guild_id: int, parent, child) -> tuple[str, bool]:
        """(text, refused): a parent cuts a child out of the family.
        Only the child's UPWARD links go — to BOTH recorded parents —
        so the child leaves the tree entirely; the child's own
        marriage and children are theirs and stay."""
        if child.id == parent.id:
            return "You can't disown yourself.", True
        if getattr(child, "bot", False):
            return "Bots aren't part of a family.", True
        parents = db.get_parents(guild_id, child.id)
        if parents is None or parent.id not in (parents["parent_a"], parents["parent_b"]):
            return f"**{child.display_name}** isn't your recorded child.", True
        db.remove_child_links(guild_id, child.id)
        return (f"**{parent.display_name}** has disowned **{child.display_name}** — "
                f"they're no longer part of the family."), False

    def do_disown_sibling(self, guild_id: int, actor, other) -> tuple[str, bool]:
        """(text, refused): either side of a sibling bond can end it,
        unilaterally — consent was for forming the bond, not breaking
        it (same logic as do_disown)."""
        if other.id == actor.id:
            return "You can't disown yourself.", True
        if getattr(other, "bot", False):
            return "Bots aren't part of a family.", True
        if db.get_sibling_link(guild_id, actor.id, other.id) is None:
            return f"**{other.display_name}** isn't your recorded sibling.", True
        db.remove_sibling(guild_id, actor.id, other.id)
        return (f"**{actor.display_name}** has disowned **{other.display_name}** — "
                f"they're no longer recorded as siblings."), False

    async def begin_sibling(self, channel, asker, target, relation) -> str | None:
        """Validate synchronously; on success spawn the consent ask.
        Returns a refusal string, or None when the flow is running."""
        guild_id = channel.guild.id
        if target.id == asker.id:
            return "You can't be your own sibling."
        if getattr(target, "bot", False):
            return "Bots can't join a family."
        problem = family.check_sibling(guild_id, asker.id, target.id)
        if problem:
            text = problem[0].upper() + problem[1:]
            return text if text.endswith(".") else text + "."
        asyncio.create_task(self._sibling_flow(channel, asker, target, relation))
        return None

    async def _sibling_flow(self, channel, asker, target, relation):
        guild_id = channel.guild.id
        cfg = family.marriage_cfg(guild_id)
        detail = (f"🤝 **{asker.display_name}** wants you to be their **{relation}**. "
                  f"If you agree, you'll be recorded as siblings.")
        result = await self._consent_round(
            channel, target, f"🤝 {target.mention} — a private family request is waiting. Tap **View**.",
            detail, cfg)
        if result is not True:
            await channel.send(embed=ui.result(
                "🤝 The sibling request was cancelled." if result is False
                else "🤝 The sibling request expired.", title="🤝 Siblings"))
            return
        problem = family.check_sibling(guild_id, asker.id, target.id)
        if problem:
            await channel.send(embed=ui.result(f"🤝 That fell through: {problem}",
                                               refused=True, title="🤝 Siblings"))
            return
        db.add_sibling(guild_id, asker.id, target.id, relation)
        embed = ui.embed(
            title="🤝 Siblings!",
            description=(f"🎉 {asker.mention} and {target.mention} are now siblings — "
                         f"**{target.display_name}** is {asker.display_name}'s **{relation}**."),
            color=ui.SUCCESS)
        embed.add_field(name="Next step", value="See the family with /familytree and /profile.",
                        inline=False)
        await channel.send(embed=embed)

    async def file_divorce_request(self, guild: discord.Guild, requester):
        """Returns (text, refused)."""
        guild_id = guild.id
        cfg = family.marriage_cfg(guild_id)
        marriage = db.get_marriage(guild_id, requester.id)
        if marriage is None:
            return "You're not married.", True
        ready, days_left = family.divorce_ready(marriage, cfg)
        if not ready:
            return (f"Your marriage is too young to divorce — the minimum is **{cfg['divorce_min_days']} days**. "
                    f"**{days_left}** day(s) left to wait."), True
        spouse_id = family.spouse_of(marriage, requester.id)
        if db.find_pending_family_request(guild_id, "divorce", requester.id, spouse_id):
            return "There's already a divorce request open for your marriage.", True
        req_id = db.create_family_request(guild_id, "divorce", requester.id, spouse_id)
        board_no = db.family_board_number(guild_id, req_id)
        text = (f"💔 **Divorce request #{board_no} filed** — {requester.mention} wants out of the marriage "
                f"with <@{spouse_id}>.\n"
                f"⚖️ **Cost: {cfg['divorce_penalty']:,} {CODE}**, paid by the requester when a mod "
                f"completes it (wallet first, then bank). A merged bank splits evenly. "
                f"A mod will pick this up and mediate what happens to the children.")
        if cfg_for(guild_id)["shop"]["staff_channel_id"]:
            await self._refresh_board(guild)
        else:
            text += "\n(No staff channel is set, so this request is posted here.)"
        return text, False

    async def _finish_divorce(self, interaction, request_row, marriage, choice, keeper_id, label, view=None):
        guild = interaction.guild
        guild_id = guild.id
        summary = family.execute_divorce(guild_id, marriage, request_row["user_id"], choice, keeper_id)
        db.set_family_request_status(request_row["id"], "done")
        await self._refresh_board(guild)
        embed = ui.embed(
            title="💔 Divorce finalized",
            description=(f"<@{marriage['husband_id']}> and <@{marriage['wife_id']}> "
                         f"are no longer married."))
        ui.stats(embed, [
            ("Penalty paid", f"{ui.money(summary['penalty_paid'])} by <@{request_row['user_id']}>"),
            ("Children", label[0].upper() + label[1:] + "."),
        ], inline=False)
        if summary["split"]:
            embed.add_field(
                name="Joint bank split",
                value=(f"Husband: {ui.money(summary['split']['husband'])}\n"
                       f"Wife: {ui.money(summary['split']['wife'])}"),
                inline=False)
        if view is not None:
            await interaction.response.edit_message(embed=embed, view=None)
        elif interaction.response.is_done():
            await interaction.edit_original_response(embed=embed, view=None)
        else:
            await interaction.response.send_message(embed=embed)

    async def begin_mergebank(self, channel, invoker) -> str | None:
        guild = channel.guild
        guild_id = guild.id
        marriage = db.get_marriage(guild_id, invoker.id)
        if marriage is None:
            return "You're not married."
        if family.is_merged(marriage):
            return f"Your banks are already merged — joint balance: **{marriage['joint_bank']:,} {CODE}**."
        spouse = guild.get_member(family.spouse_of(marriage, invoker.id))
        if spouse is None:
            return "Couldn't find your spouse in this server."
        asyncio.create_task(self._mergebank_flow(channel, invoker, spouse))
        return None

    async def _mergebank_flow(self, channel, invoker, spouse):
        guild_id = channel.guild.id
        cfg = family.marriage_cfg(guild_id)
        view = ConfirmView(spouse.id, timeout=cfg["consent_timeout_seconds"])
        embed = ui.embed(
            title="💍 Merge your banks?",
            description=(f"**{invoker.display_name}** wants to merge your banks into one joint bank. "
                         f"Both of you will share it for deposits, withdrawals and family checks."))
        embed.add_field(name="Next step", value="The spouse confirms or declines below.", inline=False)
        message = await channel.send(f"💍 {spouse.mention}", embed=embed, view=view)
        view.message = message
        result = await view.wait_result()
        if result is not True:
            return  # ConfirmView already edited its message
        marriage = db.get_marriage(guild_id, invoker.id)
        if marriage is None or family.is_merged(marriage):
            await channel.send(embed=ui.result("💍 That merge no longer applies.", refused=True))
            return
        total = family.merge_banks(guild_id, marriage)
        embed = ui.embed(title="💍 Banks merged!", color=ui.SUCCESS,
                         description=f"{invoker.mention} and {spouse.mention} now share one bank.")
        embed.add_field(name="Joint bank", value=ui.money(total), inline=False)
        await channel.send(embed=embed)

    # ---------- slash commands ----------

    @app_commands.command(name="marryrequest", description="File a marriage request for you and your partner")
    @app_commands.describe(partner="Your partner")
    async def marryrequest(self, interaction: discord.Interaction, partner: discord.Member):
        text, refused = await self.file_marry_request(
            interaction.guild, interaction.user, partner)
        embed = self.marry_request_embed(interaction.guild_id, interaction.user, partner, text, refused)
        await interaction.response.send_message(embed=embed, ephemeral=refused)

    def resolve_marry_request(self, guild_id: int, board_no: int):
        """(request, error): the pending request sitting at this
        position on the guild's family board — the board numbers its
        rows 1..N in filing order and starts over at 1 whenever it
        empties. The couple comes off the request itself: the
        proposer stands as the husband, the partner as the wife
        (the request records no roles; the ceremony's requirement
        checks still apply as they land). A divorce at that position
        is named, never silently skipped."""
        pending = db.pending_family_requests(guild_id, limit=200)
        if board_no < 1 or board_no > len(pending):
            return None, "There is no request with that number on the board."
        req = pending[board_no - 1]
        if req["kind"] != "marriage":
            return None, (f"Request #{board_no} on the board is a divorce, not a "
                          "marriage — mediate it with /divorceusers.")
        return req, None

    def wipe_family_board(self, guild_id: int) -> tuple[int, int]:
        """Cancel every pending family request in the guild: proposal
        rings go back to their proposers (the same return a failed
        ceremony makes), the rows close as 'wiped', and the board
        numbering restarts at 1 for the next filing. Returns
        (marriages, divorces) wiped."""
        marriages = divorces = 0
        for r in db.pending_family_requests(guild_id, limit=1000):
            if r["kind"] == "marriage":
                marriages += 1
                family.return_proposal_ring(guild_id, r)
            else:
                divorces += 1
            db.set_family_request_status(r["id"], "wiped")
        return marriages, divorces

    @app_commands.command(name="boardwipe", description="Staff: cancel every pending family request and clear the board")
    @app_commands.check(staff_check)
    async def boardwipe(self, interaction: discord.Interaction):
        pending = db.pending_family_requests(interaction.guild_id, limit=1000)
        if not pending:
            await interaction.response.send_message(
                embed=ui.result("The family board is already empty.", title="💒 Family board"),
                ephemeral=True)
            return
        marriages = sum(1 for r in pending if r["kind"] == "marriage")
        view = BoardWipeView(self, interaction.guild, interaction.user.id)
        embed = ui.embed(title="💒 Wipe the family board?", color=ui.WARNING,
                         description="Every pending request is cancelled. Proposal rings go "
                                     "back to their proposers; nothing else is touched.")
        embed.add_field(name="Pending now",
                        value=f"**{len(pending)}** requests — {marriages} marriage, "
                              f"{len(pending) - marriages} divorce", inline=False)
        await interaction.response.send_message(embed=embed, view=view, ephemeral=True)
        view.message = await interaction.original_response()

    @app_commands.command(name="marryusers", description="Staff: run a wedding ceremony (two members, or a board request number)")
    @app_commands.describe(husband="The husband", wife="The wife",
                           request_id="Or: the marriage request number from the staff board",
                           msg="Your ceremony message")
    @app_commands.check(staff_check)
    async def marryusers(self, interaction: discord.Interaction,
                         husband: discord.Member | None = None,
                         wife: discord.Member | None = None,
                         request_id: int | None = None, msg: str = ""):
        guild = interaction.guild
        guild_id = guild.id
        if request_id is not None:
            req, error = self.resolve_marry_request(guild_id, request_id)
            if error:
                await interaction.response.send_message(
                    embed=ui.result(error, refused=True, title="💒 Wedding"), ephemeral=True)
                return
            husband = guild.get_member(req["user_id"])
            wife = guild.get_member(req["partner_id"])
            if husband is None or wife is None:
                await interaction.response.send_message(
                    embed=ui.result("One of them is no longer in this server, so the "
                                    "ceremony can't run from the board number.",
                                    refused=True, title="💒 Wedding"),
                    ephemeral=True)
                return
        if husband is None or wife is None:
            await interaction.response.send_message(
                embed=ui.result("Pick the husband and the wife, or give the board "
                                "request number.", refused=True, title="💒 Wedding"),
                ephemeral=True)
            return
        if husband.id == wife.id:
            await interaction.response.send_message(
                embed=ui.result("The husband and wife have to be two different people.", refused=True),
                ephemeral=True)
            return
        if husband.bot or wife.bot:
            await interaction.response.send_message(
                embed=ui.result("Bots can't marry.", refused=True), ephemeral=True)
            return
        cheaters, couple = self._married_blockers(guild_id, husband, wife)
        if couple:
            await interaction.response.send_message(
                embed=ui.result("They're already married — to each other. 💍", refused=True), ephemeral=True)
            return
        if cheaters:
            await interaction.response.send_message(embed=self._cheating_embed(guild_id, cheaters))
            return
        cooldown = self._cooldown_refusal(guild_id, husband, wife)
        if cooldown:
            await interaction.response.send_message(
                embed=ui.result(cooldown, refused=True, title="💒 Wedding"), ephemeral=True)
            return
        problems = family.check_marry(guild_id, husband.id, wife.id)
        if problems:
            await interaction.response.send_message(
                embed=ui.result("Can't marry them yet:\n" + "\n".join(f"• {p}" for p in problems),
                                refused=True, title="💒 Wedding"),
                ephemeral=True)
            return
        cfg = family.marriage_cfg(guild_id)
        view = CeremonyView(self, guild, husband, wife, timeout=cfg["ceremony_timeout_seconds"])
        role_id = _spectator_role_id(guild_id)
        role = guild.get_role(role_id) if role_id else None
        pings = f"{husband.mention} {wife.mention}" + (f" {role.mention}" if role else "")
        intro = f"💒 **Wedding ceremony!** {pings}\n"
        if msg:
            intro += f"📜 *{msg}*\n"
        intro += "Spectators welcome — the couple says their vows below."
        await interaction.response.send_message(intro, embed=view.embed(), view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="mergebank", description="Merge your bank with your spouse's into one joint bank")
    async def mergebank(self, interaction: discord.Interaction):
        refusal = await self.begin_mergebank(interaction.channel, interaction.user)
        if refusal:
            await interaction.response.send_message(
                embed=ui.result(refusal, refused=True, title="💍 Merge bank"), ephemeral=True)
        else:
            await interaction.response.send_message(
                embed=ui.result("💍 Merge request sent — your spouse confirms in the channel.",
                                title="💍 Merge bank"), ephemeral=True)

    @app_commands.command(name="havechild", description="Married couples: have a child (everyone involved agrees first)")
    @app_commands.describe(child="The member who would become your child")
    async def havechild(self, interaction: discord.Interaction, child: discord.Member):
        refusal = await self.begin_havechild(interaction.channel, interaction.user, child)
        if refusal:
            await interaction.response.send_message(
                embed=ui.result(refusal, refused=True, title="👶 Have a child"), ephemeral=True)
        else:
            await interaction.response.send_message(
                embed=ui.result("💌 Request sent — your partner gets the first say.",
                                title="👶 Have a child"), ephemeral=True)

    @app_commands.command(name="adopt", description="Adopt a member into your family (they agree first)")
    @app_commands.describe(child="The member to adopt")
    async def adopt(self, interaction: discord.Interaction, child: discord.Member):
        refusal = await self.begin_adopt(interaction.channel, interaction.user, child)
        if refusal:
            await interaction.response.send_message(
                embed=ui.result(refusal, refused=True, title="👶 Adoption"), ephemeral=True)
        else:
            await interaction.response.send_message(
                embed=ui.result("💌 Adoption request sent.", title="👶 Adoption"), ephemeral=True)

    @app_commands.command(name="disown", description="Remove your child from the family (cuts their links to both parents)")
    @app_commands.describe(child="Your recorded child")
    async def disown(self, interaction: discord.Interaction, child: discord.Member):
        text, refused = self.do_disown(interaction.guild_id, interaction.user, child)
        if refused:
            await interaction.response.send_message(
                embed=ui.result(text, refused=True, title="✂️ Disown"), ephemeral=True)
            return
        embed = ui.embed(title="✂️ Disowned", description=text)
        await interaction.response.send_message(content=child.mention, embed=embed)

    @app_commands.command(name="sibling", description="Ask a member to become your sibling (both need level 10)")
    @app_commands.describe(user="The member to ask", relation="What they would be to you")
    @app_commands.choices(relation=[
        app_commands.Choice(name="brother", value="brother"),
        app_commands.Choice(name="sister", value="sister"),
    ])
    async def sibling(self, interaction: discord.Interaction, user: discord.Member,
                      relation: app_commands.Choice[str]):
        refusal = await self.begin_sibling(interaction.channel, interaction.user, user, relation.value)
        if refusal:
            await interaction.response.send_message(
                embed=ui.result(refusal, refused=True, title="🤝 Siblings"), ephemeral=True)
        else:
            await interaction.response.send_message(
                embed=ui.result("💌 Sibling request sent — they get the say.", title="🤝 Siblings"),
                ephemeral=True)

    @app_commands.command(name="disownsibling", description="End a sibling bond (either sibling can do this)")
    @app_commands.describe(user="Your recorded sibling")
    async def disownsibling(self, interaction: discord.Interaction, user: discord.Member):
        text, refused = self.do_disown_sibling(interaction.guild_id, interaction.user, user)
        if refused:
            await interaction.response.send_message(
                embed=ui.result(text, refused=True, title="✂️ Disown sibling"), ephemeral=True)
            return
        embed = ui.embed(title="✂️ Sibling disowned", description=text)
        await interaction.response.send_message(content=user.mention, embed=embed)

    @app_commands.command(name="divorcerequest", description="File for divorce (a mod mediates; costs the requester)")
    async def divorcerequest(self, interaction: discord.Interaction):
        text, refused = await self.file_divorce_request(interaction.guild, interaction.user)
        embed = self.divorce_request_embed(interaction.guild, interaction.user, text, refused)
        await interaction.response.send_message(embed=embed, ephemeral=refused)

    def resolve_divorce(self, guild_id: int, user_id: int):
        """(request, marriage, error): the pending divorce for the
        marriage this user is in — staff name a PERSON, never a board
        number. error names the refusal case: no active marriage, or
        an active marriage with no divorce request filed."""
        marriage = db.get_marriage(guild_id, user_id)
        if marriage is None:
            return None, None, "That member isn't in an active marriage."
        req = db.find_pending_family_request(
            guild_id, "divorce", marriage["husband_id"], marriage["wife_id"])
        if req is None:
            return None, None, ("That couple has no divorce request filed — a spouse files one "
                                "with /divorcerequest first.")
        return req, marriage, None

    @app_commands.command(name="divorceusers", description="Staff: mediate and complete a filed divorce (pick either spouse)")
    @app_commands.describe(user="Either spouse of the marriage to divorce")
    @app_commands.check(staff_check)
    async def divorceusers(self, interaction: discord.Interaction, user: discord.Member):
        guild = interaction.guild
        guild_id = guild.id
        req, marriage, error = self.resolve_divorce(guild_id, user.id)
        if error:
            await interaction.response.send_message(
                embed=ui.result(error, refused=True, title="⚖️ Divorce mediation"), ephemeral=True)
            return
        children = db.get_children_of_couple(guild_id, marriage["husband_id"], marriage["wife_id"])
        if not children:
            await self._finish_divorce(interaction, req, marriage, "none", None,
                                       "there are no children to settle")
            return
        view = DivorceView(self, req, marriage)
        names = ", ".join(f"<@{c['child_id']}>" for c in children)
        embed = ui.embed(title="⚖️ Divorce mediation")
        embed.add_field(name="Couple",
                        value=f"<@{marriage['husband_id']}> & <@{marriage['wife_id']}>", inline=False)
        embed.add_field(name="Requested by", value=f"<@{req['user_id']}>", inline=False)
        embed.add_field(name="👶 Children of the couple", value=names, inline=False)
        embed.add_field(name="Next step",
                        value="Staff: choose what happens to the children. The divorce completes "
                              "with your choice — the requester pays the penalty and a merged "
                              "bank splits evenly.",
                        inline=False)
        await interaction.response.send_message(embed=embed, view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="setweddingrole", description="Staff: set the role pinged to spectate weddings")
    @app_commands.describe(role="The spectator role (none clears it)")
    @app_commands.check(staff_check)
    async def setweddingrole(self, interaction: discord.Interaction, role: discord.Role | None = None):
        if role is None:
            db.clear_override(interaction.guild_id, SPECTATOR_KEY)
            await interaction.response.send_message(
                embed=ui.result("💒 Wedding spectator role cleared.", title="💒 Wedding role"),
                ephemeral=True)
            return
        try:
            if not role.mentionable:
                await role.edit(mentionable=True)
        except discord.HTTPException:
            pass
        db.set_override(interaction.guild_id, SPECTATOR_KEY, str(role.id))
        await interaction.response.send_message(
            embed=ui.result(f"💒 Wedding spectator role set to {role.mention}.", title="💒 Wedding role"),
            ephemeral=True)

    @app_commands.command(name="penaltyreset", description="Staff: clear a member's cheating games restriction")
    @app_commands.describe(user="The member whose games restriction to clear")
    @app_commands.check(staff_check)
    async def penaltyreset(self, interaction: discord.Interaction, user: discord.Member):
        remaining = family.clear_restriction(interaction.guild_id, user.id)
        if remaining > 0:
            text = (f"🚫 {user.mention}'s games restriction is cleared — "
                    f"**{family.fmt_duration(remaining)}** was left on it. "
                    f"The cheating fine is not refunded.")
        else:
            text = f"{user.mention} has no active games restriction to reset."
        await interaction.response.send_message(
            embed=ui.result(text, title="🚫 Penalty reset"), ephemeral=True)

    @app_commands.command(name="familytree", description="Draw your family tree as an image")
    @app_commands.describe(member="Whose family to draw (default: you)")
    async def familytree(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.defer()
        embed, file = await self.tree_payload(interaction.guild, member)
        await interaction.followup.send(embed=embed, file=file)

    async def tree_payload(self, guild: discord.Guild, member):
        guild_id = guild.id
        data = tree.build_tree(guild_id, member.id)
        ids = tree.persons(data)
        if len(ids) > tree.MAX_PERSONS:
            ids = set(list(ids)[:tree.MAX_PERSONS])
        names, urls = {}, {}
        for uid in ids:
            m = guild.get_member(uid)
            if m is not None:
                names[uid] = m.display_name
                urls[uid] = str(m.display_avatar.replace(size=128).url)
            else:
                try:
                    user = await self.bot.fetch_user(uid)
                    names[uid] = user.display_name
                    urls[uid] = str(user.display_avatar.replace(size=128).url)
                except discord.HTTPException:
                    names[uid] = f"User {uid}"
        # Avatar downloads run concurrently on the shared session — a
        # big tree used to fetch them one by one on a fresh session.
        fetched = await asyncio.gather(
            *(http.fetch_bytes(url, timeout=8) for url in urls.values()))
        avatars = {uid: raw for uid, raw in zip(urls, fetched) if raw}
        loop = asyncio.get_running_loop()
        png = await loop.run_in_executor(None, tree.render_png, data, names, avatars)
        file = discord.File(io.BytesIO(png), filename="family-tree.png")
        embed = ui.embed(
            title=f"🌳 The family of {member.display_name}",
            description="Pink cards are wives, blue cards are husbands. /profile shows the same family in text.")
        embed.set_image(url="attachment://family-tree.png")
        return embed, file


async def setup(bot):
    await bot.add_cog(Marriage(bot))
