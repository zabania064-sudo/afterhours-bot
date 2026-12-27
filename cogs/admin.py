"""Staff tools: event payouts, balance adjustments, rank-role setup, and
live economy settings (/settings, /edit, /resetsetting). /edit is the
one editor: a selection picker routes to the RPG market, the server
market, or plain economy values (core/prices.py)."""
import asyncio

import discord
from discord import app_commands
from discord.ext import commands

from core import botlog, db, family, prices, ui
from core.config import CONFIG
from core.settings import ECONOMY_EDITABLE, EDITABLE, cfg_for, resolve
from core import staff
from core.staff import key_check, staff_check
from cogs.levels import rank_role_plan, xp_for_next

CFG = CONFIG
CODE = CFG["currency_code"]


def field_chunks(lines: list[str], budget: int = 1000) -> list[str]:
    """Pack display lines into embed field values under Discord's
    1024-character field cap: whole lines only, each chunk within
    budget, order preserved. The /settings renderer leans on this —
    the editable registry is far past one field now."""
    chunks: list[str] = []
    current = ""
    for line in lines:
        candidate = f"{current}\n{line}" if current else line
        if len(candidate) > budget and current:
            chunks.append(current)
            current = line
        else:
            current = candidate
    if current:
        chunks.append(current)
    return chunks


def _person_label(person) -> str:
    """Plain-text Discord name for embeds. Mentions render as raw IDs
    when the viewer client has not cached that member, so poll logs
    must carry the resolved name itself, not only <@id>."""
    display = (getattr(person, "display_name", None)
               or getattr(person, "global_name", None)
               or getattr(person, "name", None) or "")
    username = getattr(person, "name", "") or ""
    display = discord.utils.escape_markdown(str(display).strip())
    username = discord.utils.escape_markdown(str(username).strip())
    if display and username and display.casefold() != username.casefold():
        return f"{display} (@{username})"
    return display or (f"@{username}" if username else "")


async def resolve_poll_names(bot, guild, user_ids, stored_names=None):
    """Resolve every poll voter to a display name.

    Order: guild member cache -> guild.fetch_member -> bot user cache
    -> bot.fetch_user -> name stored in vote history -> Unknown user.
    Fetches run concurrently (bounded) so a big Mod poll does not
    serialize one Discord request per voter."""
    stored_names = stored_names or {}
    ids = list(dict.fromkeys(int(uid) for uid in user_ids if uid))
    names = {}
    missing = []
    get_member = getattr(guild, "get_member", None)
    get_user = getattr(bot, "get_user", None)
    for uid in ids:
        person = get_member(uid) if get_member else None
        if person is None and get_user:
            person = get_user(uid)
        label = _person_label(person) if person is not None else ""
        if label:
            names[uid] = label
        else:
            missing.append(uid)
    semaphore = asyncio.Semaphore(10)

    async def fetch_one(uid):
        async with semaphore:
            fetch_member = getattr(guild, "fetch_member", None)
            if fetch_member is not None:
                try:
                    label = _person_label(await fetch_member(uid))
                    if label:
                        return uid, label
                except Exception:
                    pass  # left server / not a member: try global user
            fetch_user = getattr(bot, "fetch_user", None)
            if fetch_user is not None:
                try:
                    label = _person_label(await fetch_user(uid))
                    if label:
                        return uid, label
                except Exception:
                    pass  # deleted/inaccessible account: stored name next
            stored = str(stored_names.get(uid) or "").strip()
            if stored:
                return uid, discord.utils.escape_markdown(stored)
            return uid, f"Unknown user ({uid})"

    if missing:
        names.update(await asyncio.gather(*(fetch_one(uid) for uid in missing)))
    return names


def economy_choices(current: str) -> list[app_commands.Choice]:
    """Autocomplete for /edit selection:economy — cooldowns, rewards,
    bet limits and friends. RPG entries and item prices are NOT here
    (Grimm, 2026-12-11); they live behind the price selections."""
    needle = current.lower()
    matches = [app_commands.Choice(name=label, value=key)
               for key, (label, _lo, _hi) in ECONOMY_EDITABLE.items()
               if needle in label.lower() or needle in key.lower()]
    return matches[:25]


# Back-compat name for older callers/tests.
setting_choices = economy_choices


def item_choices(selection: str | None, current: str,
                 guild_id: int | None = None) -> list[app_commands.Choice]:
    """Autocomplete for /edit items: — the chosen market's items with
    "All items" pinned first, capped at Discord's 25. No selection
    picked yet means no list: pick the market first, then the item."""
    if selection not in prices.MARKETS:
        return []
    needle = current.lower()
    market_name = "RPG market" if selection == "rpg-price" else "server market"
    out = []
    if needle in "all items" or not needle:
        out.append(app_commands.Choice(
            name=f"★ All items — whole {market_name}", value=prices.ALL_ITEMS))
    for entry in prices.catalog(selection):
        if needle and needle not in entry["name"].lower() \
                and needle not in entry["id"].lower():
            continue
        side = "sell" if entry["kind"] == "sell" else "buy"
        label = f"{entry['name']} ({side})"
        if guild_id is not None:
            st = prices.state(guild_id, selection, entry["id"])
            label += f" — base {st['base']:,} x{st['multiplier']:g} = {st['final']:,}"
        out.append(app_commands.Choice(name=label[:100], value=entry["id"]))
        if len(out) >= 25:
            break
    return out[:25]


# /settings is sectioned: the full registry is thousands of characters
# past what one embed may carry, so each section renders on its own.
# A key belongs to the section named by its first dotted segment.
SETTINGS_SECTIONS = {
    "Economy": ("chat_reward", "xp_gain", "daily", "weekly", "work",
                "gambling", "level_up_bonus_per_level", "level_channel_id", "notif_channel_id", "games_channel_id", "profile"),
    "Fishing & mining": ("fishing", "mining"),
    "Marriage & family": ("marriage",),
    "Minigames": ("minigames",),
    "RPG": ("rpg", "rpg_channel_id", "rpg_role_id"),
    "Achievements & missions": ("achievements", "missions"),
}
SETTINGS_EXTRAS = ("Shop prices", "Roles & access")


def settings_lines(cfg: dict, overrides: dict, section: str) -> list[str]:
    """The display lines for one /settings section, values resolved
    from the guild's effective config, edited ones marked."""
    prefixes = SETTINGS_SECTIONS[section]
    lines = []
    for key, (label, _lo, _hi) in EDITABLE.items():
        if key.split(".")[0] not in prefixes:
            continue
        node = resolve(cfg, key)
        edited = key in overrides
        if not edited and (key.endswith(".price") or key.endswith(".sell_price")):
            # Price entries: edited when a namespaced price/multiplier
            # override exists for that item (core/prices.py).
            parts = key.split(".")
            try:
                idx = int(parts[-2])
                table = {"gear": CONFIG["rpg"]["gear"],
                         "catches": CONFIG["fishing"]["catches"],
                         "ores": CONFIG["mining"]["ores"]}[parts[-3]]
                item_id = table[idx]["id"]
                edited = any(k in overrides for k in
                             (f"rpgprice:{item_id}", f"rpgmult:{item_id}"))
            except (ValueError, KeyError, IndexError):
                edited = False
        mark = " *(edited)*" if edited else ""
        if node is None:
            lines.append(f"**{label}**: not set{mark}")
        elif key == "marriage.cheat_restrict_seconds":
            lines.append(f"**{label}**: {family.fmt_duration(node)} ({node:,}s){mark}")
        else:
            lines.append(f"**{label}**: {node:,}{mark}")
    return lines


async def order_rank_block(guild: discord.Guild, block: list) -> bool:
    """Force the rank block to the very bottom of the role list,
    in ladder order, with ONE complete reorder: every role in the guild
    gets its exact slot (@everyone 0, the block at 1..N in ladder order,
    everything else above in its current relative order). A partial
    payload is what Discord rejected before (400/50013); a complete,
    consistent one goes through. Returns True only if the response
    proves the block landed in slots 1..N in order."""
    block_ids = {r.id for r in block}
    fresh = await guild.fetch_roles()
    by_id = {r.id: r for r in fresh}
    if any(r.id not in by_id for r in block):
        return False
    ordered_block = [by_id[r.id] for r in block]
    others = [r for r in sorted(fresh, key=lambda r: r.position)
              if r.id not in block_ids and not r.is_default()]
    everyone = next(r for r in fresh if r.is_default())
    ordered = [everyone] + ordered_block + others
    try:
        data = await guild.edit_role_positions({role: i for i, role in enumerate(ordered)},
                                               reason="Park rank block at the bottom")
    except discord.HTTPException:
        return False
    landed = sorted(data, key=lambda r: r.position)
    return [r.id for r in landed[1:len(block) + 1]] == [r.id for r in ordered_block]


async def ensure_rank_roles(guild: discord.Guild) -> dict:
    """Create/fix the rank ladder's roles in one guild: missing roles
    created with their ladder colors, duplicates and unworn retired
    roles cleaned, the block parked at the bottom of the role list.
    Shared by /setupranks (which reports it) and /setup (which folds
    it into the one-shot checklist)."""
    created, existing, cleaned, recolored = [], [], 0, 0
    rank_roles = []
    for entry in CFG["ranks"]:
        name = f"Lv {entry['level']} {entry['role']}"
        color = discord.Colour.from_str(entry["color"]) if entry.get("color") else discord.Colour.default()
        matches = [r for r in guild.roles if r.name == name]
        if matches:
            role = matches[0]
            existing.append(name)
            for dup in matches[1:]:  # self-heal duplicates from earlier double runs
                await dup.delete(reason="Duplicate rank role")
                cleaned += 1
            if role.colour != color:
                await role.edit(colour=color, reason="Rank ladder color")
                recolored += 1
        else:
            role = await guild.create_role(name=name, colour=color, mentionable=False)
            created.append(name)
        rank_roles.append(role)
    # Retired rank names: delete the role only while nobody wears it;
    # wearers keep theirs until their next level-up swaps it off.
    for legacy in CFG.get("legacy_ranks", []):
        for role in [r for r in guild.roles if r.name == legacy]:
            if not role.members:
                await role.delete(reason="Retired rank role name")
                cleaned += 1
    parked = await order_rank_block(guild, rank_roles)
    return {"created": created, "existing": existing, "cleaned": cleaned,
            "recolored": recolored, "parked": parked, "roles": rank_roles}


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="give", description="[Staff] Give AHC to a member, straight into their bank (event rewards etc.)")
    @app_commands.check(staff_check)
    async def give(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message(
                embed=ui.result("Amount must be positive.", refused=True), ephemeral=True)
            return
        # Given AHC lands in the member's BANK, same rule as /pay:
        # credited through the effective-bank path so a merged
        # couple's gift lands in the joint bank.
        family.set_effective_bank(interaction.guild_id, member.id,
                                  family.effective_bank(interaction.guild_id, member.id) + amount)
        embed = ui.embed(title="🎁 AHC given", color=ui.SUCCESS)
        ui.portrait(embed, member)
        ui.stats(embed, [("Amount", ui.money(amount)), ("Member", member.mention),
                         ("New bank balance", ui.money(family.effective_bank(interaction.guild_id, member.id)))])
        await interaction.response.send_message(content=member.mention, embed=embed)

    @app_commands.command(name="take", description="[Staff] Remove AHC from a member's wallet")
    @app_commands.check(staff_check)
    async def take(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message(
                embed=ui.result("Amount must be positive.", refused=True), ephemeral=True)
            return
        user = db.get_user(interaction.guild_id, member.id)
        removed = min(amount, user["wallet"])
        db.add_wallet(interaction.guild_id, member.id, -removed)
        embed = ui.embed(title="➖ AHC removed", color=ui.WARNING)
        ui.portrait(embed, member)
        ui.stats(embed, [("Amount", ui.money(removed)), ("Member", member.mention),
                         ("New balance", ui.money(db.get_user(interaction.guild_id, member.id)["wallet"]))])
        await interaction.response.send_message(content=member.mention, embed=embed)

    @app_commands.command(name="setlevel", description="[Staff] Set a member's level (testing) — grants the rank role")
    @app_commands.check(staff_check)
    async def setlevel(self, interaction: discord.Interaction, member: discord.Member, level: int):
        if level < 0 or level > 100:
            await interaction.response.send_message(
                embed=ui.result("Level must be between 0 and 100.", refused=True), ephemeral=True)
            return
        await interaction.response.defer()
        total_xp = sum(xp_for_next(l) for l in range(level))
        db.update(interaction.guild_id, member.id, xp=total_xp, level=level)
        notes = []
        # The rank role follows the level in both directions
        # (Amendment K): the strip runs even when the new level has
        # no rank at all, so a deep downgrade cannot leave the old
        # rank role behind.
        rank, strip = rank_role_plan(level, [r.name for r in member.roles])
        role = (discord.utils.get(interaction.guild.roles, name=rank)
                if rank else None)
        try:
            to_remove = [r for r in member.roles if r.name in strip]
            if to_remove:
                await member.remove_roles(*to_remove)
            if role is not None and role not in member.roles:
                await member.add_roles(role)
            if rank:
                notes.append(f"rank **{rank}**")
            elif to_remove:
                notes.append("old rank role removed (below the ladder now)")
        except discord.Forbidden:
            pass
        msg = f"Set {member.mention} to **Level {level}** ({total_xp:,} XP)."
        if notes:
            msg += " Granted " + ", ".join(notes) + "."
        await interaction.followup.send(content=member.mention,
                                        embed=ui.result(msg, title="⭐ Level set"))

    @app_commands.command(name="setupranks", description="[Staff] Create/fix rank roles (colors, order) from the ladder")
    @app_commands.check(key_check)
    async def setupranks(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        result = await ensure_rank_roles(interaction.guild)
        created, existing = result["created"], result["existing"]
        cleaned, recolored = result["cleaned"], result["recolored"]
        # Park the block at the BOTTOM of the role list: any personal
        # or purchased role sits above it, so its color always wins
        # the member's display name color.
        if not result["parked"]:
            existing.append("(the role order could not be fully forced: drag the rank "
                            "block to the very bottom of the role list in Server Settings)")
        embed = ui.embed(
            title="🎖️ Rank roles",
            description=("Rank roles sit at the bottom of the role list on purpose: a member's "
                         "name color comes from their highest COLORED role, so personal roles above "
                         "this block always win.\n"
                         "Note: drag the bot's role ABOVE these roles in Server Settings → Roles, "
                         "or it can't assign them on level-up."))
        if created:
            embed.add_field(name="Created", value=", ".join(created), inline=False)
        if existing:
            embed.add_field(name="Already existed", value=", ".join(existing), inline=False)
        if recolored:
            embed.add_field(name="Recolored", value=f"{recolored} role(s) set to the ladder colors.", inline=False)
        if cleaned:
            embed.add_field(name="Cleaned up", value=f"{cleaned} duplicate role(s) removed.", inline=False)
        await interaction.followup.send(embed=embed)

    @app_commands.command(name="setup", description="[Staff] One-shot server setup: rank roles, staff channel, boards, RPG channel + role, games channel")
    @app_commands.check(key_check)
    async def setup_all(self, interaction: discord.Interaction,
                        channel: discord.TextChannel | None = None,
                        notifications: discord.TextChannel | None = None,
                        rpg_channel: discord.TextChannel | None = None,
                        rpg_role: discord.Role | None = None,
                        games_channel: discord.TextChannel | None = None,
                        boardroleping1: discord.Role | None = None,
                        boardroleping2: discord.Role | None = None,
                        boardroleping3: discord.Role | None = None,
                        boardroleping4: discord.Role | None = None,
                        boardroleping5: discord.Role | None = None,
                        boardroleping_clear: bool = False):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        done, attention = [], []

        # 1. Rank roles: created/fixed, colors set, block parked.
        result = await ensure_rank_roles(guild)
        bits = []
        if result["created"]:
            bits.append(f"{len(result['created'])} created")
        if result["recolored"]:
            bits.append(f"{result['recolored']} recolored")
        if result["cleaned"]:
            bits.append(f"{result['cleaned']} cleaned")
        done.append(("🎖️ Rank roles",
                     ", ".join(bits) if bits else "all present, colors right"))
        if not result["parked"]:
            attention.append("Rank role order could not be forced — drag the rank "
                             "block to the very bottom in Server Settings → Roles.")
        me = guild.me
        top_rank = max((r.position for r in result["roles"]), default=0)
        if me is not None and me.top_role.position <= top_rank:
            attention.append("The bot's own role sits at or below the rank roles, so "
                             "it cannot assign them — drag the bot's role above the "
                             "rank block in Server Settings → Roles.")

        # 2. Staff channel + both boards. The boards move ONLY when a
        # channel is named outright: re-running /setup anywhere else
        # (say, just to set the notification channel) refreshes the
        # boards where they already live instead of dragging them
        # along and leaving stale copies behind.
        overrides_now = db.get_overrides(guild.id)
        existing_id = overrides_now.get("staff_channel_id")
        if channel is not None:
            staff_channel = channel
        elif existing_id and guild.get_channel(int(existing_id)) is not None:
            staff_channel = guild.get_channel(int(existing_id))
        else:
            staff_channel = interaction.channel
        moved = bool(existing_id) and int(existing_id) != staff_channel.id
        if moved:
            old_channel = guild.get_channel(int(existing_id))
            if old_channel is not None:
                for key in ("board_message_id", "family_board_message_id"):
                    old_msg_id = overrides_now.get(key)
                    if old_msg_id and old_msg_id.isdigit():
                        try:
                            stale = await old_channel.fetch_message(int(old_msg_id))
                            await stale.delete()
                        except discord.HTTPException:
                            pass
            db.clear_override(guild.id, "board_message_id")
            db.clear_override(guild.id, "family_board_message_id")
        db.set_override(guild.id, "staff_channel_id", str(staff_channel.id))
        marriage = self.bot.get_cog("Marriage")
        if marriage is not None:
            await marriage._refresh_board(guild)
        # Order-ping roles: set only when named, so re-running /setup
        # for other reasons never wipes them. (No separate command:
        # the bot sits at Discord's 100 slash-command cap.)
        boardrolepings, seen = [], set()
        for r in (boardroleping1, boardroleping2, boardroleping3, boardroleping4, boardroleping5):
            if r is not None and r.id not in seen and not r.is_default():
                seen.add(r.id); boardrolepings.append(r)
        if boardrolepings:
            db.set_override(guild.id, "order_ping_role_ids", ",".join(str(r.id) for r in boardrolepings))
            done.append(("🔔 Order pings", "new shop orders ping " + " ".join(r.mention for r in boardrolepings)))
        elif boardroleping_clear:
            db.clear_override(guild.id, "order_ping_role_ids")
            done.append(("🔔 Order pings", "cleared, new shop orders ping nobody"))
        done.append(("📌 Staff channel", f"{staff_channel.mention} — order pings and the "
                                         "family board land there"
                                         + (" (moved here; the old copies were deleted)"
                                            if moved else "")))

        # 2b. Notification channel: every bot announcement that is not
        # marriage/family lands there when one is named. Level-ups use
        # it too, unless a dedicated level channel is set.
        if notifications is not None:
            db.set_override(guild.id, "notif_channel_id", str(notifications.id))
            done.append(("🔔 Notifications", f"{notifications.mention} — level-ups, "
                                             "achievement and mission rewards land there"))

        # 2c. RPG channel + Adventurer role (Amendment J): the
        # adventure gets its own room, and every registered player
        # wears the role. The role is ensured on every run — named
        # outright when staff pass one, otherwise found by its saved
        # ID or its name, and created when the guild has none.
        if rpg_channel is not None:
            db.set_override(guild.id, "rpg_channel_id", str(rpg_channel.id))
            done.append(("⚔️ RPG channel", f"{rpg_channel.mention} — /rpg commands "
                                            "work there and nowhere else"))
        if games_channel is not None:
            db.set_override(guild.id, "games_channel_id", str(games_channel.id))
            done.append(("🎰 Games channel", f"{games_channel.mention} — the gambling "
                                              "tables run there and nowhere else"))
        adv_role = rpg_role
        if adv_role is None:
            saved_role = db.get_overrides(guild.id).get("rpg_role_id")
            if saved_role and saved_role.isdigit():
                adv_role = guild.get_role(int(saved_role))
        if adv_role is None:
            adv_role = discord.utils.get(guild.roles, name="Adventurer")
        if adv_role is None:
            try:
                adv_role = await guild.create_role(
                    name="Adventurer", permissions=discord.Permissions.none(),
                    reason="After Hours RPG setup")
            except discord.HTTPException:
                attention.append("The Adventurer role could not be created — "
                                 "make one (no permissions needed) and pass it "
                                 "to /setup, or set it with /edit.")
        if adv_role is not None:
            db.set_override(guild.id, "rpg_role_id", str(adv_role.id))
            done.append(("🎭 Adventurer role", f"{adv_role.mention} — granted to every "
                                               "member who registers with /rpg start"))

        # 3. Access: report only, /setup cannot pick roles for you.
        overrides = db.get_overrides(guild.id)
        if overrides.get("key_role_id") or overrides.get("key_role2_id"):
            access = "Key Role set — its holders hold the editing keys; staff roles manage"
        elif overrides.get("staff_role_ids"):
            access = "staff roles configured (managing; they can still edit until a Key Role is set)"
        else:
            access = "owner + Manage Server fallback (nothing configured)"
        done.append(("🔑 Staff access", access))
        if not overrides.get("key_role_id") and not overrides.get("key_role2_id") and not overrides.get("staff_role_ids"):
            attention.append("No Key Role or staff roles yet — /keyrole or "
                             "/staffrole tightens who can run staff commands.")

        embed = ui.embed(title="🛠️ Server setup", color=ui.SUCCESS,
                         description="Everything prepared. Re-running /setup is "
                                     "safe — it fixes and reposts, never duplicates.")
        for name, value in done:
            embed.add_field(name=name, value=f"✓ {value}", inline=False)
        if attention:
            embed.add_field(name="Needs your hand",
                            value="\n".join(f"• {line}" for line in attention),
                            inline=False)
        await interaction.followup.send(embed=embed)

    # ---------- live economy settings ----------

    @app_commands.command(name="settings", description="[Staff] View this server's current economy settings")
    @app_commands.check(key_check)
    @app_commands.choices(section=[app_commands.Choice(name=name, value=name)
                                   for name in (*SETTINGS_SECTIONS, *SETTINGS_EXTRAS)])
    @app_commands.describe(section="Which section to show (Economy by default)")
    async def settings(self, interaction: discord.Interaction,
                       section: app_commands.Choice[str] | None = None):
        cfg = cfg_for(interaction.guild_id)
        overrides = db.get_overrides(interaction.guild_id)
        name = section.value if section is not None else "Economy"
        embed = ui.embed(title=f"⚙️ Settings — {name} (this server)")
        if name == "Shop prices":
            prices = [f"**{i['name']}**: {i['price']:,} {CODE}" + (" *(edited)*" if f"price:{i['id']}" in overrides or f"servermult:{i['id']}" in overrides else "")
                      for i in cfg["shop"]["items"]]
            for i, chunk in enumerate(field_chunks(prices)):
                embed.add_field(name="Shop prices" if i == 0 else "Shop prices (cont.)",
                                value=chunk, inline=False)
        elif name == "Roles & access":
            for label, cfg_key in (("🔑 Key Role slot 1 (the editing system)", "key_role_id"),
                                   ("🔑 Key Role slot 2 (Grimm's)", "key_role2_id")):
                key_role = cfg.get(cfg_key)
                if key_role:
                    embed.add_field(name=label, value=f"<@&{key_role}>", inline=False)
            staff_ids = cfg.get("staff_role_ids") or []
            staff_text = ", ".join(f"<@&{rid}>" for rid in staff_ids) if staff_ids else "*(none set — Manage Server permission decides)*"
            embed.add_field(name="Staff roles (the managing system)", value=staff_text, inline=False)
            ping_ids = [r for r in overrides.get("order_ping_role_ids", "").split(",") if r]
            ping_text = ", ".join(f"<@&{rid}>" for rid in ping_ids) if ping_ids else "*(none set, set with /setup boardroleping1..5)*"
            embed.add_field(name="🔔 Board role pings (new shop orders)", value=ping_text, inline=False)
        else:
            # Section values ride in continuation fields under the
            # 1024-character field cap.
            for i, chunk in enumerate(field_chunks(settings_lines(cfg, overrides, name))):
                embed.add_field(name="Values" if i == 0 else "Values (cont.)",
                                value=chunk, inline=False)
        embed.set_footer(text="Sections: " + " · ".join((*SETTINGS_SECTIONS, *SETTINGS_EXTRAS))
                              + " — change values with /edit (selection: economy / rpg-price / server-price); /resetsetting restores a default.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="edit", description="[Staff] Edit prices or economy values — pick a selection, then an item or setting")
    @app_commands.check(key_check)
    @app_commands.choices(selection=[
        app_commands.Choice(name="RPG price (gear + loot)", value="rpg-price"),
        app_commands.Choice(name="Server price (shop items)", value="server-price"),
        app_commands.Choice(name="Economy (cooldowns, rewards, bet limits)", value="economy"),
    ])
    @app_commands.describe(
        selection="What are you editing?",
        items="Price selections: one item, or All items for the whole market",
        price="New base price (price selections)",
        multiplier="Price multiplier x2-x10; x1 clears it (price selections)",
        setting="Economy selection: start typing to find the value",
        value="Economy selection: the new value (durations like 30s / 15m / 2h / 1d where they apply)")
    async def edit(self, interaction: discord.Interaction,
                   selection: app_commands.Choice[str],
                   items: str | None = None,
                   price: int | None = None,
                   multiplier: float | None = None,
                   setting: str | None = None,
                   value: str | None = None):
        selection_value = getattr(selection, "value", selection)
        if selection_value not in (*prices.MARKETS, "economy"):
            await interaction.response.send_message(
                embed=ui.result("Pick a selection: **rpg-price**, **server-price**, or **economy**.",
                                refused=True), ephemeral=True)
            return
        if selection_value in prices.MARKETS:
            if setting or value is not None:
                await interaction.response.send_message(
                    embed=ui.result("Price selections use **items** + **price**/**multiplier** — "
                                    "leave setting/value empty.", refused=True), ephemeral=True)
                return
            if not items:
                await interaction.response.send_message(
                    embed=ui.result("Pick an item from the **items** list — or **★ All items** "
                                    "to stamp the whole market.", refused=True),
                    ephemeral=True)
                return
            text, refused = prices.apply_edit(
                interaction.guild_id, interaction.user.id, selection_value,
                items, price, multiplier)
            await interaction.response.send_message(
                embed=ui.result(text, refused=refused, title="⚙️ Price updated"),
                ephemeral=True)
            return
        # selection: economy — cooldowns, rewards, bet limits.
        if items or price is not None or multiplier is not None:
            await interaction.response.send_message(
                embed=ui.result("Economy edits use **setting** + **value** — "
                                "leave items/price/multiplier empty.", refused=True), ephemeral=True)
            return
        if not setting or value is None:
            await interaction.response.send_message(
                embed=ui.result("Economy edits need a **setting** and a **value**.",
                                refused=True), ephemeral=True)
            return
        if setting not in ECONOMY_EDITABLE:
            hint = ("That one lives behind the price selections — use "
                    "**selection: rpg-price** or **selection: server-price**."
                    if setting in EDITABLE else
                    "Pick a setting from the list that pops up while you type.")
            await interaction.response.send_message(
                embed=ui.result(hint, refused=True), ephemeral=True)
            return
        label, lo, hi = ECONOMY_EDITABLE[setting]
        is_duration = setting == "marriage.cheat_restrict_seconds"
        is_float = isinstance(lo, float) or isinstance(hi, float)
        if is_duration:
            parsed = family.parse_duration(value)
            if parsed is None:
                await interaction.response.send_message(
                    embed=ui.result(f"{label} needs a duration like **30s**, **15m**, **2h** or **1d** "
                                    f"(a bare number means seconds).", refused=True), ephemeral=True)
                return
        elif is_float:
            try:
                parsed = float(str(value).strip())
            except ValueError:
                await interaction.response.send_message(
                    embed=ui.result(f"{label} must be a number (decimals welcome).", refused=True), ephemeral=True)
                return
        else:
            try:
                parsed = int(str(value).strip())
            except ValueError:
                await interaction.response.send_message(
                    embed=ui.result(f"{label} must be a whole number.", refused=True), ephemeral=True)
                return
        if not lo <= parsed <= hi:
            await interaction.response.send_message(
                embed=ui.result(f"{label} must be between {lo:,} and {hi:,}.", refused=True), ephemeral=True)
            return
        # Keep min/max pairs sane against the effective config. Pairs
        # are named .min/.max, or .0/.1 for the two ends of a pay band.
        cfg = cfg_for(interaction.guild_id)
        sibling = None
        if setting.endswith(".min"):
            sibling = setting[:-4] + ".max"
        elif setting.endswith(".max"):
            sibling = setting[:-4] + ".min"
        elif setting.endswith(".0") and setting[:-2] + ".1" in EDITABLE:
            sibling = setting[:-2] + ".1"
        elif setting.endswith(".1") and setting[:-2] + ".0" in EDITABLE:
            sibling = setting[:-2] + ".0"
        if sibling is not None:
            node = resolve(cfg, sibling)
            is_min_side = setting.endswith((".min", ".0"))
            if is_min_side and parsed > node:
                await interaction.response.send_message(
                    embed=ui.result(f"That would put the minimum above the current maximum ({node:,}). "
                                    f"Raise the maximum first.", refused=True), ephemeral=True)
                return
            if not is_min_side and parsed < node:
                await interaction.response.send_message(
                    embed=ui.result(f"That would put the maximum below the current minimum ({node:,}). "
                                    f"Lower the minimum first.", refused=True), ephemeral=True)
                return
        old_value = resolve(cfg, setting)
        db.set_override(interaction.guild_id, setting, str(parsed))
        db.record_price_audit(interaction.guild_id, interaction.user.id,
                              "economy", setting, "value",
                              str(old_value), str(parsed))
        shown = f"{family.fmt_duration(parsed)} ({parsed:,} seconds)" if is_duration else f"{parsed:,}"
        await interaction.response.send_message(
            embed=ui.result(f"⚙️ **{label}** is now **{shown}** for this server.", title="⚙️ Setting updated"),
            ephemeral=True)

    @edit.autocomplete("items")
    @app_commands.check(key_check)
    async def _edit_items_autocomplete(self, interaction: discord.Interaction, current: str):
        # The list follows the selection already picked (the namespace
        # carries filled-in options); no selection yet, no list.
        selection = getattr(interaction.namespace, "selection", None)
        if hasattr(selection, "value"):
            selection = selection.value
        return item_choices(selection, current, interaction.guild_id)

    @edit.autocomplete("setting")
    @app_commands.check(key_check)
    async def _edit_autocomplete(self, interaction: discord.Interaction, current: str):
        selection = getattr(interaction.namespace, "selection", None)
        if hasattr(selection, "value"):
            selection = selection.value
        if selection in prices.MARKETS:
            return []
        return economy_choices(current)

    # ---------- staff roles: who may use AHC's staff commands ----------

    @app_commands.command(name="staffrole", description="[Staff] Add or remove a role from AHC's staff roles")
    @app_commands.check(key_check)
    @app_commands.choices(action=[app_commands.Choice(name="Add", value="add"),
                                  app_commands.Choice(name="Remove", value="remove")])
    async def staffrole(self, interaction: discord.Interaction,
                        action: app_commands.Choice[str], role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("staff_role_ids") or [])
        if action.value == "add":
            if role.id in ids:
                await interaction.response.send_message(
                    embed=ui.result(f"{role.mention} is already a staff role.", refused=True), ephemeral=True)
                return
            ids.append(role.id)
            db.set_override(interaction.guild_id, "staff_role_ids", ",".join(str(i) for i in ids))
            await interaction.response.send_message(
                embed=ui.result(f"🛡️ {role.mention} can now use AHC's staff commands in this server.",
                                title="🛡️ Staff role added"), ephemeral=True)
            return
        if role.id not in ids:
            await interaction.response.send_message(
                embed=ui.result(f"{role.mention} isn't a staff role.", refused=True), ephemeral=True)
            return
        ids.remove(role.id)
        if ids:
            db.set_override(interaction.guild_id, "staff_role_ids", ",".join(str(i) for i in ids))
            note = "Staff commands now follow the remaining staff role(s)."
        else:
            db.clear_override(interaction.guild_id, "staff_role_ids")
            note = "No staff roles left — staff commands fall back to the Manage Server permission."
        await interaction.response.send_message(
            embed=ui.result(f"🛡️ {role.mention} removed. {note}", title="🛡️ Staff role removed"),
            ephemeral=True)

    @app_commands.command(name="keyrole", description="[Staff] Set or remove a Key Role slot — slot 1 server key, slot 2 Grimm's")
    @app_commands.check(key_check)
    @app_commands.choices(
        action=[app_commands.Choice(name="Set", value="set"),
                app_commands.Choice(name="Remove", value="remove")],
        slot=[app_commands.Choice(name="Slot 1 — server Key Role", value=1),
              app_commands.Choice(name="Slot 2 — Grimm's key", value=2)])
    @app_commands.describe(slot="Which key slot (slot 1 by default; slot 2 is Grimm's alone)")
    async def keyrole(self, interaction: discord.Interaction,
                      action: app_commands.Choice[str], role: discord.Role | None = None,
                      slot: app_commands.Choice[int] | None = None):
        slot_no = slot.value if slot is not None else 1
        # Slot 2 is Grimm's alone (his instruction, 2026-12-11).
        cfg_key = "key_role_id" if slot_no == 1 else "key_role2_id"
        label = "Key Role" if slot_no == 1 else "Key Role slot 2 (Grimm's)"
        if action.value == "set":
            if role is None:
                await interaction.response.send_message(
                    embed=ui.result(f"Pick the role to set as the {label}.", refused=True), ephemeral=True)
                return
            db.set_override(interaction.guild_id, cfg_key, str(role.id))
            botlog.log_event("moderation", interaction.guild_id, interaction.user.id,
                             str(interaction.user), "keyrole set",
                             f"slot {slot_no} -> role {role.id}")
            await interaction.response.send_message(
                embed=ui.result(
                    f"🔑 {role.mention} is now the **{label}**. Holders of either key slot "
                    "can use the editing system — admin permissions no longer substitute. "
                    "The server owner can always change or remove the keys.",
                    title="🔑 Key Role set"), ephemeral=True)
            return
        if not cfg_for(interaction.guild_id).get(cfg_key):
            await interaction.response.send_message(
                embed=ui.result(f"No {label} is set in this server.", refused=True), ephemeral=True)
            return
        db.clear_override(interaction.guild_id, cfg_key)
        botlog.log_event("moderation", interaction.guild_id, interaction.user.id,
                         str(interaction.user), "keyrole remove", f"slot {slot_no} cleared")
        cfg = cfg_for(interaction.guild_id)
        if cfg.get("key_role_id") or cfg.get("key_role2_id"):
            note = "The other key slot still holds the editing system."
        else:
            note = ("Both key slots are empty — staff commands follow the staff roles again "
                    "(or Manage Server if none are set).")
        await interaction.response.send_message(
            embed=ui.result(f"🔓 {label} removed. {note}", title="🔓 Key Role removed"),
            ephemeral=True)

    @app_commands.command(name="log", description="[Staff] Bot log — commands, moderation, economy, errors, poll voters")
    @app_commands.check(key_check)
    @app_commands.choices(category=[
        app_commands.Choice(name="[CMD] Commands — who ran what", value="commands"),
        app_commands.Choice(name="[MOD] Moderation", value="moderation"),
        app_commands.Choice(name="[ECO] Economy movements", value="economy"),
        app_commands.Choice(name="[ERR] Errors", value="errors"),
        app_commands.Choice(name="[POLL] Polls — who voted for whom (revealed only)", value="polls"),
    ])
    @app_commands.describe(category="Which log to read",
                           user="Only entries from this member",
                           limit="How many entries (default 20, max 50)",
                           poll="[POLL] Specific revealed poll: who voted for whom")
    async def log(self, interaction: discord.Interaction,
                  category: app_commands.Choice[str],
                  user: discord.Member | None = None,
                  limit: app_commands.Range[int, 1, 50] = 20,
                  poll: int | None = None):
        if category.value == "polls":
            await self._poll_log(interaction, user, limit, poll)
            return
        rows = botlog.recent(interaction.guild_id, category.value,
                             user_id=user.id if user else None, limit=limit)
        title = f"{botlog.TAGS[category.value]} Bot log — {category.value}"
        if user:
            title += f" · {user.display_name}"
        if not rows:
            await interaction.response.send_message(
                embed=ui.result("No entries yet in this log"
                                + (f" for {user.mention}." if user else "."),
                                title=title), ephemeral=True)
            return
        lines = [botlog.format_row(r) for r in rows]
        embed = ui.embed(title=title, description="Newest first.")
        for i, chunk in enumerate(field_chunks(lines)):
            embed.add_field(name="Entries" if i == 0 else "Entries (cont.)",
                            value=chunk, inline=False)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def _poll_log(self, interaction, user, limit, poll_id):
        """[POLL] view: a specific revealed poll's who-voted-whom plus
        its permanent vote history, or recent revealed-poll history.
        Open polls are never shown: votes stay hidden until reveal."""
        import datetime as _dt
        import json as _json

        from cogs import poll as poll_cog

        def when(ts):
            return _dt.datetime.fromtimestamp(ts).strftime("%m-%d %H:%M")

        if poll_id is not None:
            row = poll_cog._get_poll(poll_id)
            if row is None or row["guild_id"] != interaction.guild_id:
                await interaction.response.send_message(
                    embed=ui.result("No such poll in this server.",
                                    title="[POLL] Poll log"),
                    ephemeral=False)
                return
            if row["status"] != "closed":
                await interaction.response.send_message(
                    embed=ui.result(
                        "That poll is still open. Votes stay hidden "
                        "until it is revealed.", title="[POLL] Poll log"),
                    ephemeral=False)
                return
            options = _json.loads(row["options"])
            voters = poll_cog.poll_voters(poll_id)
            if user is not None:
                voters = [v for v in voters if v["user_id"] == user.id]
            history = poll_cog.poll_history(
                interaction.guild_id, poll_id=poll_id,
                user_id=user.id if user else None, limit=limit)
            # Name resolution may fetch uncached members/users; defer so
            # a large poll cannot blow the 3s interaction window.
            await interaction.response.defer(ephemeral=False)
            stored = {h["user_id"]: h["user_name"] for h in history
                      if h["user_name"]}
            names = await resolve_poll_names(
                self.bot, interaction.guild,
                [v["user_id"] for v in voters]
                + [h["user_id"] for h in history], stored)
            lines = [f"**#{row['id']} {row['question'][:180]}**", ""]
            for i, opt in enumerate(options):
                who = [names[v["user_id"]] for v in voters
                       if v["option_index"] == i]
                lines.append(f"**{opt[:80]}** ({len(who)})")
                if not who:
                    lines.append("—")
                for j in range(0, len(who), 8):
                    lines.append(", ".join(who[j:j + 8]))
            lines += ["", "**Vote history** (permanent, newest first)"]
            for h in history:
                opts = _json.loads(h["options"])
                opt = (opts[h["option_index"]]
                       if h["option_index"] is not None
                       and 0 <= h["option_index"] < len(opts) else "?")
                lines.append(
                    f"[POLL] {when(h['created_at'])} {names[h['user_id']]}"
                    f" {h['action']} → {opt}")
            if not history:
                lines.append("No vote history recorded.")
            embed = ui.embed(title=f"[POLL] Poll #{row['id']} voters",
                             description="Visible record. History is never deleted.")
            for i, chunk in enumerate(field_chunks(lines)[:20]):
                embed.add_field(
                    name="Who voted for whom" if i == 0 else "Voters (cont.)",
                    value=chunk, inline=False)
            await interaction.followup.send(embed=embed, ephemeral=False)
            return
        history = poll_cog.poll_history(
            interaction.guild_id, user_id=user.id if user else None,
            limit=limit)
        title = "[POLL] Bot log — polls"
        if user:
            title += f" · {user.display_name}"
        if not history:
            await interaction.response.send_message(
                embed=ui.result(
                    "No revealed-poll vote history yet. Pick a specific "
                    "revealed poll in the poll field for who voted for whom.",
                    title=title), ephemeral=False)
            return
        await interaction.response.defer(ephemeral=False)
        stored = {h["user_id"]: h["user_name"] for h in history
                  if h["user_name"]}
        names = await resolve_poll_names(
            self.bot, interaction.guild,
            [h["user_id"] for h in history], stored)
        lines = []
        for h in history:
            opts = _json.loads(h["options"])
            opt = (opts[h["option_index"]]
                   if h["option_index"] is not None
                   and 0 <= h["option_index"] < len(opts) else "?")
            lines.append(
                f"[POLL] {when(h['created_at'])} {names[h['user_id']]}"
                f" {h['action']} → {opt} · poll #{h['poll_id']}"
                f" {h['question']}"[:200])
        embed = ui.embed(
            title=title,
            description="Revealed polls only, newest first. "
                        "Pick a poll for the full who-voted-whom.")
        for i, chunk in enumerate(field_chunks(lines)):
            embed.add_field(name="Entries" if i == 0 else "Entries (cont.)",
                            value=chunk, inline=False)
        await interaction.followup.send(embed=embed, ephemeral=False)

    @log.autocomplete("poll")
    async def log_poll_autocomplete(self, interaction: discord.Interaction,
                                    current: str):
        if not staff.holds_key(interaction):
            return []
        from cogs import poll as poll_cog

        rows = poll_cog.closed_polls(interaction.guild_id)
        return [app_commands.Choice(
                    name=f"#{r['id']} {r['question']}"[:100], value=r["id"])
                for r in rows
                if current.lower() in r["question"].lower()][:25]

    @app_commands.command(name="resetsetting", description="[Staff] Reset one edited value back to its default")
    @app_commands.check(key_check)
    async def resetsetting(self, interaction: discord.Interaction, setting: str):
        overrides = db.get_overrides(interaction.guild_id)
        if setting not in overrides:
            await interaction.response.send_message(
                embed=ui.result("That setting hasn't been edited in this server.", refused=True), ephemeral=True)
            return
        # Price keys reset as a pair: the namespaced key and its legacy
        # dotted twin both go, or the survivor resurfaces as the base.
        clears = [setting]
        if setting.startswith("rpgprice:"):
            legacy = prices._legacy_key(setting.split(":", 1)[1])
            if legacy:
                clears.append(legacy)
        else:
            item_id = prices.legacy_item_id(setting)
            if item_id:
                clears.append(f"rpgprice:{item_id}")
        market = ("rpg-price" if setting.startswith(("rpgprice:", "rpgmult:"))
                  or prices.legacy_item_id(setting)
                  else "server-price" if setting.startswith(("price:", "servermult:"))
                  else "economy")
        db.apply_price_writes(
            interaction.guild_id,
            [(key, None) for key in clears],
            [(interaction.user.id, market, setting, "reset",
              overrides[setting], "default")])
        await interaction.response.send_message(
            embed=ui.result(f"↩️ **{setting}** reset to the default value.", title="↩️ Setting reset"),
            ephemeral=True)

    @resetsetting.autocomplete("setting")
    @app_commands.check(key_check)
    async def _reset_autocomplete(self, interaction: discord.Interaction, current: str):
        # Autocomplete instead of static choices: the choice list grows with
        # the shop catalog and Discord caps static choices at 25. This lists
        # only settings actually edited in this server — all a reset can touch.
        keys = sorted(db.get_overrides(interaction.guild_id))
        return [app_commands.Choice(name=k, value=k) for k in keys if current.lower() in k.lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
