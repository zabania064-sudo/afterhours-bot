"""Staff tools: event payouts, balance adjustments, rank-role setup, and
live economy settings (/settings, /edit, /editprice, /resetsetting)."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db, family, ui
from core.config import CONFIG
from core.settings import EDITABLE, cfg_for
from core.staff import key_check, staff_check
from cogs.levels import rank_for_level, rank_role_names, xp_for_next

CFG = CONFIG
CODE = CFG["currency_code"]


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

    @app_commands.command(name="give", description="[Staff] Give AHC to a member (event rewards etc.)")
    @app_commands.check(staff_check)
    async def give(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message(
                embed=ui.result("Amount must be positive.", refused=True), ephemeral=True)
            return
        db.add_wallet(interaction.guild_id, member.id, amount)
        embed = ui.embed(title="🎁 AHC given", color=ui.SUCCESS)
        ui.portrait(embed, member)
        ui.stats(embed, [("Amount", ui.money(amount)), ("Member", member.mention),
                         ("New balance", ui.money(db.get_user(interaction.guild_id, member.id)["wallet"]))])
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
        rank = rank_for_level(level)
        if rank:
            role = discord.utils.get(interaction.guild.roles, name=rank)
            if role is not None:
                ladder = rank_role_names()
                to_remove = [r for r in member.roles if r.name in ladder and r.name != rank]
                try:
                    if to_remove:
                        await member.remove_roles(*to_remove)
                    if role not in member.roles:
                        await member.add_roles(role)
                    notes.append(f"rank **{rank}**")
                except discord.Forbidden:
                    pass
        msg = f"Set {member.mention} to **Level {level}** ({total_xp:,} XP)."
        if notes:
            msg += " Granted " + ", ".join(notes) + "."
        await interaction.followup.send(content=member.mention,
                                        embed=ui.result(msg, title="⭐ Level set"))

    @app_commands.command(name="setupranks", description="[Staff] Create/fix rank roles (colors, order) from the ladder")
    @app_commands.check(staff_check)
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

    @app_commands.command(name="setup", description="[Staff] One-shot server setup: rank roles, staff channel, both boards")
    @app_commands.check(staff_check)
    async def setup_all(self, interaction: discord.Interaction,
                        channel: discord.TextChannel | None = None):
        await interaction.response.defer(ephemeral=True)
        guild = interaction.guild
        channel = channel or interaction.channel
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

        # 2. Staff channel + both boards reposted fresh there.
        db.set_override(guild.id, "staff_channel_id", str(channel.id))
        db.clear_override(guild.id, "board_message_id")
        db.clear_override(guild.id, "family_board_message_id")
        shop = self.bot.get_cog("Shop")
        if shop is not None:
            await shop._refresh_board(guild)
        marriage = self.bot.get_cog("Marriage")
        if marriage is not None:
            await marriage._refresh_board(guild)
        done.append(("📌 Staff channel", f"{channel.mention} — shop board and "
                                         "family board are live there"))

        # 3. Access: report only, /setup cannot pick roles for you.
        overrides = db.get_overrides(guild.id)
        if overrides.get("key_role_id"):
            access = "Key Role set — only its holders run staff commands"
        elif overrides.get("staff_role_ids"):
            access = "staff roles configured"
        else:
            access = "owner + Manage Server fallback (nothing configured)"
        done.append(("🔑 Staff access", access))
        if not overrides.get("key_role_id") and not overrides.get("staff_role_ids"):
            attention.append("No Key Role or staff roles yet — /setkeyrole or "
                             "/addstaffrole tightens who can run staff commands.")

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
    @app_commands.check(staff_check)
    async def settings(self, interaction: discord.Interaction):
        cfg = cfg_for(interaction.guild_id)
        overrides = db.get_overrides(interaction.guild_id)
        lines = []
        for key, (label, _lo, _hi) in EDITABLE.items():
            node = cfg
            for part in key.split("."):
                node = node[part]
            mark = " *(edited)*" if key in overrides else ""
            if key == "marriage.cheat_restrict_seconds":
                lines.append(f"**{label}**: {family.fmt_duration(node)} ({node:,}s){mark}")
            else:
                lines.append(f"**{label}**: {node:,}{mark}")
        prices = [f"**{i['name']}**: {i['price']:,} {CODE}" + (" *(edited)*" if f"price:{i['id']}" in overrides else "")
                  for i in cfg["shop"]["items"]]
        embed = ui.embed(title="⚙️ Economy settings (this server)")
        embed.add_field(name="Values", value="\n".join(lines), inline=False)
        embed.add_field(name="Shop prices", value="\n".join(prices), inline=False)
        key_role = cfg.get("key_role_id")
        if key_role:
            embed.add_field(name="🔑 Key Role (overrides everything)", value=f"<@&{key_role}>", inline=False)
        staff_ids = cfg.get("staff_role_ids") or []
        staff_text = ", ".join(f"<@&{rid}>" for rid in staff_ids) if staff_ids else "*(none set — Manage Server permission decides)*"
        embed.add_field(name="Staff roles (can use AHC staff commands)", value=staff_text, inline=False)
        mod_ids = cfg.get("mod_role_ids") or []
        mod_text = ", ".join(f"<@&{rid}>" for rid in mod_ids) if mod_ids else "*(none set)*"
        embed.add_field(name="Mod roles (purchase duty only)", value=mod_text, inline=False)
        embed.set_footer(text="Change with /edit and /editprice — /resetsetting restores a default.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="edit", description="[Staff] Edit an economy value for this server (cooldowns, rewards, bet limits)")
    @app_commands.check(staff_check)
    @app_commands.choices(setting=[app_commands.Choice(name=label, value=key) for key, (label, _l, _h) in EDITABLE.items()])
    @app_commands.describe(value="New value (the cheating restriction also takes a duration: 30s / 15m / 2h / 1d)")
    async def edit(self, interaction: discord.Interaction, setting: app_commands.Choice[str], value: str):
        label, lo, hi = EDITABLE[setting.value]
        is_duration = setting.value == "marriage.cheat_restrict_seconds"
        if is_duration:
            parsed = family.parse_duration(value)
            if parsed is None:
                await interaction.response.send_message(
                    embed=ui.result(f"{label} needs a duration like **30s**, **15m**, **2h** or **1d** "
                                    f"(a bare number means seconds).", refused=True), ephemeral=True)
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
        # keep min/max pairs sane against the effective config
        cfg = cfg_for(interaction.guild_id)
        if setting.value.endswith(".min"):
            sibling = setting.value[:-4] + ".max"
            node = cfg
            for part in sibling.split("."):
                node = node[part]
            if parsed > node:
                await interaction.response.send_message(
                    embed=ui.result(f"That would put the minimum above the current maximum ({node:,}). "
                                    f"Raise the maximum first.", refused=True), ephemeral=True)
                return
        if setting.value.endswith(".max"):
            sibling = setting.value[:-4] + ".min"
            node = cfg
            for part in sibling.split("."):
                node = node[part]
            if parsed < node:
                await interaction.response.send_message(
                    embed=ui.result(f"That would put the maximum below the current minimum ({node:,}). "
                                    f"Lower the minimum first.", refused=True), ephemeral=True)
                return
        db.set_override(interaction.guild_id, setting.value, str(parsed))
        shown = f"{family.fmt_duration(parsed)} ({parsed:,} seconds)" if is_duration else f"{parsed:,}"
        await interaction.response.send_message(
            embed=ui.result(f"⚙️ **{label}** is now **{shown}** for this server.", title="⚙️ Setting updated"),
            ephemeral=True)

    @app_commands.command(name="editprice", description="[Staff] Change a shop item's price for this server")
    @app_commands.check(staff_check)
    @app_commands.choices(item=[app_commands.Choice(name=i["name"], value=i["id"]) for i in CONFIG["shop"]["items"]])
    async def editprice(self, interaction: discord.Interaction, item: app_commands.Choice[str], price: int):
        if not 0 <= price <= 100_000_000:
            await interaction.response.send_message(
                embed=ui.result("Price must be between 0 and 100,000,000.", refused=True), ephemeral=True)
            return
        db.set_override(interaction.guild_id, f"price:{item.value}", str(price))
        name = next(i["name"] for i in CONFIG["shop"]["items"] if i["id"] == item.value)
        await interaction.response.send_message(
            embed=ui.result(f"⚙️ **{name}** now costs **{price:,}** {CODE} in this server.", title="⚙️ Price updated"),
            ephemeral=True)

    # ---------- staff roles: who may use AHC's staff commands ----------

    @app_commands.command(name="addstaffrole", description="[Staff] Allow a role to use AHC's staff commands")
    @app_commands.check(staff_check)
    async def addstaffrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("staff_role_ids") or [])
        if role.id in ids:
            await interaction.response.send_message(
                embed=ui.result(f"{role.mention} is already a staff role.", refused=True), ephemeral=True)
            return
        ids.append(role.id)
        db.set_override(interaction.guild_id, "staff_role_ids", ",".join(str(i) for i in ids))
        await interaction.response.send_message(
            embed=ui.result(f"🛡️ {role.mention} can now use AHC's staff commands in this server.",
                            title="🛡️ Staff role added"), ephemeral=True)

    @app_commands.command(name="removestaffrole", description="[Staff] Remove a role from AHC's staff roles")
    @app_commands.check(staff_check)
    async def removestaffrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("staff_role_ids") or [])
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

    @app_commands.command(name="addmodrole", description="[Staff] Give a role purchase duty only (/requests, /approvepurchase, /deny)")
    @app_commands.check(staff_check)
    async def addmodrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("mod_role_ids") or [])
        if role.id in ids:
            await interaction.response.send_message(
                embed=ui.result(f"{role.mention} is already a mod role.", refused=True), ephemeral=True)
            return
        ids.append(role.id)
        db.set_override(interaction.guild_id, "mod_role_ids", ",".join(str(i) for i in ids))
        await interaction.response.send_message(
            embed=ui.result(f"🛠️ {role.mention} now has **purchase duty**: /requests, /approvepurchase, "
                            f"/deny — nothing else.", title="🛠️ Mod role added"), ephemeral=True)

    @app_commands.command(name="removemodrole", description="[Staff] Remove a role's purchase duty")
    @app_commands.check(staff_check)
    async def removemodrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("mod_role_ids") or [])
        if role.id not in ids:
            await interaction.response.send_message(
                embed=ui.result(f"{role.mention} isn't a mod role.", refused=True), ephemeral=True)
            return
        ids.remove(role.id)
        if ids:
            db.set_override(interaction.guild_id, "mod_role_ids", ",".join(str(i) for i in ids))
        else:
            db.clear_override(interaction.guild_id, "mod_role_ids")
        await interaction.response.send_message(
            embed=ui.result(f"🛠️ {role.mention} no longer has purchase duty.", title="🛠️ Mod role removed"),
            ephemeral=True)

    @app_commands.command(name="setkeyrole", description="[Staff] Set the Key Role — the ONLY role that can use AHC staff commands")
    @app_commands.check(key_check)
    async def setkeyrole(self, interaction: discord.Interaction, role: discord.Role):
        db.set_override(interaction.guild_id, "key_role_id", str(role.id))
        await interaction.response.send_message(
            embed=ui.result(
                f"🔑 {role.mention} is now the **Key Role**. Only its holders can use or edit AHC's staff commands — "
                "admin permissions no longer substitute. The server owner can always change or remove the key.",
                title="🔑 Key Role set"), ephemeral=True)

    @app_commands.command(name="removekeyrole", description="[Staff] Remove the Key Role (staff roles / permissions decide again)")
    @app_commands.check(key_check)
    async def removekeyrole(self, interaction: discord.Interaction):
        if not cfg_for(interaction.guild_id).get("key_role_id"):
            await interaction.response.send_message(
                embed=ui.result("No Key Role is set in this server.", refused=True), ephemeral=True)
            return
        db.clear_override(interaction.guild_id, "key_role_id")
        await interaction.response.send_message(
            embed=ui.result("🔓 Key Role removed. Staff commands follow the staff roles again "
                            "(or Manage Server if none are set).", title="🔓 Key Role removed"),
            ephemeral=True)

    @app_commands.command(name="resetsetting", description="[Staff] Reset one edited value back to its default")
    @app_commands.check(staff_check)
    async def resetsetting(self, interaction: discord.Interaction, setting: str):
        if setting not in db.get_overrides(interaction.guild_id):
            await interaction.response.send_message(
                embed=ui.result("That setting hasn't been edited in this server.", refused=True), ephemeral=True)
            return
        db.clear_override(interaction.guild_id, setting)
        await interaction.response.send_message(
            embed=ui.result(f"↩️ **{setting}** reset to the default value.", title="↩️ Setting reset"),
            ephemeral=True)

    @resetsetting.autocomplete("setting")
    async def _reset_autocomplete(self, interaction: discord.Interaction, current: str):
        # Autocomplete instead of static choices: the choice list grows with
        # the shop catalog and Discord caps static choices at 25. This lists
        # only settings actually edited in this server — all a reset can touch.
        keys = sorted(db.get_overrides(interaction.guild_id))
        return [app_commands.Choice(name=k, value=k) for k in keys if current.lower() in k.lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
