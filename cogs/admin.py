"""Staff tools: event payouts, balance adjustments, rank-role setup, and
live economy settings (/settings, /edit, /editprice, /resetsetting)."""
import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.settings import EDITABLE, cfg_for
from core.staff import key_check, staff_check
from cogs.levels import rank_for_level, rank_role_names, xp_for_next

CFG = CONFIG
CODE = CFG["currency_code"]


async def order_rank_block(guild: discord.Guild, rank_roles: list, badge_roles: list) -> bool:
    """Force the rank + badge block to the very bottom of the role list,
    in ladder order, with ONE complete reorder: every role in the guild
    gets its exact slot (@everyone 0, the block at 1..N in ladder order,
    everything else above in its current relative order). A partial
    payload is what Discord rejected before (400/50013); a complete,
    consistent one goes through. Returns True only if the response
    proves the block landed in slots 1..N in order."""
    block = list(rank_roles) + list(badge_roles)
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


class Admin(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="give", description="[Staff] Give AH Credits to a member (event rewards etc.)")
    @app_commands.check(staff_check)
    async def give(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message("Amount must be positive.", ephemeral=True)
            return
        db.add_wallet(interaction.guild_id, member.id, amount)
        await interaction.response.send_message(f"Gave **{amount:,}** {CODE} to {member.mention}.")

    @app_commands.command(name="take", description="[Staff] Remove AH Credits from a member's wallet")
    @app_commands.check(staff_check)
    async def take(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if amount <= 0:
            await interaction.response.send_message("Amount must be positive.", ephemeral=True)
            return
        user = db.get_user(interaction.guild_id, member.id)
        removed = min(amount, user["wallet"])
        db.add_wallet(interaction.guild_id, member.id, -removed)
        await interaction.response.send_message(f"Removed **{removed:,}** {CODE} from {member.mention}.")

    @app_commands.command(name="setlevel", description="[Staff] Set a member's level (testing) — grants rank + badge roles")
    @app_commands.check(staff_check)
    async def setlevel(self, interaction: discord.Interaction, member: discord.Member, level: int):
        if level < 0 or level > 100:
            await interaction.response.send_message("Level must be between 0 and 100.", ephemeral=True)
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
        earned = []
        for milestone in CFG.get("level_badges", []):
            if milestone > level:
                continue
            if db.add_level_badge(interaction.guild_id, member.id, milestone):
                earned.append(milestone)
            badge_role = discord.utils.get(interaction.guild.roles, name=f"Lv {milestone}")
            if badge_role is not None and badge_role not in member.roles:
                try:
                    await member.add_roles(badge_role)
                except discord.Forbidden:
                    pass
        msg = f"Set {member.mention} to **Level {level}** ({total_xp:,} XP)."
        if notes:
            msg += " Granted " + ", ".join(notes) + "."
        if earned:
            msg += " New badge(s): " + ", ".join(f"🏅 Lv {m}" for m in earned) + "."
        await interaction.followup.send(msg)

    @app_commands.command(name="setupranks", description="[Staff] Create/fix rank + badge roles (colors, order) from the ladder")
    @app_commands.check(staff_check)
    async def setupranks(self, interaction: discord.Interaction):
        await interaction.response.defer(ephemeral=True)
        created, existing, cleaned, recolored = [], [], 0, 0
        rank_roles = []
        for entry in CFG["ranks"]:
            name = f"Lv {entry['level']} {entry['role']}"
            color = discord.Colour.from_str(entry["color"]) if entry.get("color") else discord.Colour.default()
            matches = [r for r in interaction.guild.roles if r.name == name]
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
                role = await interaction.guild.create_role(name=name, colour=color, mentionable=False)
                created.append(name)
            rank_roles.append(role)
        badge_roles = []
        for milestone in CFG.get("level_badges", []):
            name = f"Lv {milestone}"
            matches = [r for r in interaction.guild.roles if r.name == name]
            if matches:
                role = matches[0]
                existing.append(name)
                for dup in matches[1:]:
                    await dup.delete(reason="Duplicate badge role")
                    cleaned += 1
                if role.colour != discord.Colour.default():  # badges stay colorless on purpose
                    await role.edit(colour=discord.Colour.default(), reason="Badge roles carry no color")
            else:
                role = await interaction.guild.create_role(name=name, mentionable=False)
                created.append(name)
            badge_roles.append(role)
        # Retired rank names: delete the role only while nobody wears it;
        # wearers keep theirs until their next level-up swaps it off.
        for legacy in CFG.get("legacy_ranks", []):
            for role in [r for r in interaction.guild.roles if r.name == legacy]:
                if not role.members:
                    await role.delete(reason="Retired rank role name")
                    cleaned += 1
        # Park the whole block at the BOTTOM of the role list: any personal
        # or purchased role sits above this block, so its color always wins
        # the member's display name color. (One bulk edit_role_positions
        # call fails here: it asks for slots above the bot's own top role,
        # which Discord rejects with 400/50013 — an HTTPException, not a
        # Forbidden. Exact-slot moves in ascending order work.)
        parked = await order_rank_block(interaction.guild, rank_roles, badge_roles)
        if not parked:
            existing.append("(the role order could not be fully forced: drag the rank + badge "
                            "block to the very bottom of the role list in Server Settings)")
        msg = []
        if created:
            msg.append("Created: " + ", ".join(created))
        if existing:
            msg.append("Already existed: " + ", ".join(existing))
        if recolored:
            msg.append(f"Recolored {recolored} role(s) to the ladder colors.")
        if cleaned:
            msg.append(f"Cleaned up {cleaned} duplicate role(s).")
        msg.append("Rank + badge roles sit at the bottom of the role list on purpose: a member's "
                   "name color comes from their highest COLORED role, so personal roles above "
                   "this block always win. Badge roles have no color at all.")
        msg.append("Note: drag the bot's role ABOVE these roles in Server Settings → Roles, "
                   "or it can't assign them on level-up.")
        await interaction.followup.send("\n".join(msg))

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
            lines.append(f"**{label}**: {node:,}{mark}")
        prices = [f"**{i['name']}**: {i['price']:,} {CODE}" + (" *(edited)*" if f"price:{i['id']}" in overrides else "")
                  for i in cfg["shop"]["items"]]
        embed = discord.Embed(title="⚙️ Economy settings (this server)", color=discord.Color.blurple())
        embed.add_field(name="Values", value="\n".join(lines), inline=False)
        embed.add_field(name="Shop prices", value="\n".join(prices), inline=False)
        key_role = cfg.get("key_role_id")
        if key_role:
            embed.add_field(name="🔑 Key Role (overrides everything)", value=f"<@&{key_role}>", inline=False)
        staff_ids = cfg.get("staff_role_ids") or []
        staff_text = ", ".join(f"<@&{rid}>" for rid in staff_ids) if staff_ids else "*(none set — Manage Server permission decides)*"
        embed.add_field(name="Staff roles (can use AH staff commands)", value=staff_text, inline=False)
        mod_ids = cfg.get("mod_role_ids") or []
        mod_text = ", ".join(f"<@&{rid}>" for rid in mod_ids) if mod_ids else "*(none set)*"
        embed.add_field(name="Mod roles (purchase duty only)", value=mod_text, inline=False)
        embed.set_footer(text="Change with /edit and /editprice — /resetsetting restores a default.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="edit", description="[Staff] Edit an economy value for this server (cooldowns, rewards, bet limits)")
    @app_commands.check(staff_check)
    @app_commands.choices(setting=[app_commands.Choice(name=label, value=key) for key, (label, _l, _h) in EDITABLE.items()])
    async def edit(self, interaction: discord.Interaction, setting: app_commands.Choice[str], value: int):
        label, lo, hi = EDITABLE[setting.value]
        if not lo <= value <= hi:
            await interaction.response.send_message(f"{label} must be between {lo:,} and {hi:,}.", ephemeral=True)
            return
        # keep min/max pairs sane against the effective config
        cfg = cfg_for(interaction.guild_id)
        if setting.value.endswith(".min"):
            sibling = setting.value[:-4] + ".max"
            node = cfg
            for part in sibling.split("."):
                node = node[part]
            if value > node:
                await interaction.response.send_message(
                    f"That would put the minimum above the current maximum ({node:,}). Raise the maximum first.", ephemeral=True)
                return
        if setting.value.endswith(".max"):
            sibling = setting.value[:-4] + ".min"
            node = cfg
            for part in sibling.split("."):
                node = node[part]
            if value < node:
                await interaction.response.send_message(
                    f"That would put the maximum below the current minimum ({node:,}). Lower the minimum first.", ephemeral=True)
                return
        db.set_override(interaction.guild_id, setting.value, str(value))
        await interaction.response.send_message(f"⚙️ **{label}** is now **{value:,}** for this server.", ephemeral=True)

    @app_commands.command(name="editprice", description="[Staff] Change a shop item's price for this server")
    @app_commands.check(staff_check)
    @app_commands.choices(item=[app_commands.Choice(name=i["name"], value=i["id"]) for i in CONFIG["shop"]["items"]])
    async def editprice(self, interaction: discord.Interaction, item: app_commands.Choice[str], price: int):
        if not 0 <= price <= 100_000_000:
            await interaction.response.send_message("Price must be between 0 and 100,000,000.", ephemeral=True)
            return
        db.set_override(interaction.guild_id, f"price:{item.value}", str(price))
        name = next(i["name"] for i in CONFIG["shop"]["items"] if i["id"] == item.value)
        await interaction.response.send_message(f"⚙️ **{name}** now costs **{price:,}** {CODE} in this server.", ephemeral=True)

    # ---------- staff roles: who may use AH's staff commands ----------

    @app_commands.command(name="addstaffrole", description="[Staff] Allow a role to use AH's staff commands")
    @app_commands.check(staff_check)
    async def addstaffrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("staff_role_ids") or [])
        if role.id in ids:
            await interaction.response.send_message(f"{role.mention} is already a staff role.", ephemeral=True)
            return
        ids.append(role.id)
        db.set_override(interaction.guild_id, "staff_role_ids", ",".join(str(i) for i in ids))
        await interaction.response.send_message(
            f"🛡️ {role.mention} can now use AH's staff commands in this server.", ephemeral=True)

    @app_commands.command(name="removestaffrole", description="[Staff] Remove a role from AH's staff roles")
    @app_commands.check(staff_check)
    async def removestaffrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("staff_role_ids") or [])
        if role.id not in ids:
            await interaction.response.send_message(f"{role.mention} isn't a staff role.", ephemeral=True)
            return
        ids.remove(role.id)
        if ids:
            db.set_override(interaction.guild_id, "staff_role_ids", ",".join(str(i) for i in ids))
            note = "Staff commands now follow the remaining staff role(s)."
        else:
            db.clear_override(interaction.guild_id, "staff_role_ids")
            note = "No staff roles left — staff commands fall back to the Manage Server permission."
        await interaction.response.send_message(f"🛡️ {role.mention} removed. {note}", ephemeral=True)

    @app_commands.command(name="addmodrole", description="[Staff] Give a role purchase duty only (/requests, /approvepurchase, /deny)")
    @app_commands.check(staff_check)
    async def addmodrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("mod_role_ids") or [])
        if role.id in ids:
            await interaction.response.send_message(f"{role.mention} is already a mod role.", ephemeral=True)
            return
        ids.append(role.id)
        db.set_override(interaction.guild_id, "mod_role_ids", ",".join(str(i) for i in ids))
        await interaction.response.send_message(
            f"🛠️ {role.mention} now has **purchase duty**: /requests, /approvepurchase, /deny — nothing else.", ephemeral=True)

    @app_commands.command(name="removemodrole", description="[Staff] Remove a role's purchase duty")
    @app_commands.check(staff_check)
    async def removemodrole(self, interaction: discord.Interaction, role: discord.Role):
        ids = list(cfg_for(interaction.guild_id).get("mod_role_ids") or [])
        if role.id not in ids:
            await interaction.response.send_message(f"{role.mention} isn't a mod role.", ephemeral=True)
            return
        ids.remove(role.id)
        if ids:
            db.set_override(interaction.guild_id, "mod_role_ids", ",".join(str(i) for i in ids))
        else:
            db.clear_override(interaction.guild_id, "mod_role_ids")
        await interaction.response.send_message(f"🛠️ {role.mention} no longer has purchase duty.", ephemeral=True)

    @app_commands.command(name="setkeyrole", description="[Staff] Set the Key Role — the ONLY role that can use AH staff commands")
    @app_commands.check(key_check)
    async def setkeyrole(self, interaction: discord.Interaction, role: discord.Role):
        db.set_override(interaction.guild_id, "key_role_id", str(role.id))
        await interaction.response.send_message(
            f"🔑 {role.mention} is now the **Key Role**. Only its holders can use or edit AH's staff commands — "
            "admin permissions no longer substitute. The server owner can always change or remove the key.", ephemeral=True)

    @app_commands.command(name="removekeyrole", description="[Staff] Remove the Key Role (staff roles / permissions decide again)")
    @app_commands.check(key_check)
    async def removekeyrole(self, interaction: discord.Interaction):
        if not cfg_for(interaction.guild_id).get("key_role_id"):
            await interaction.response.send_message("No Key Role is set in this server.", ephemeral=True)
            return
        db.clear_override(interaction.guild_id, "key_role_id")
        await interaction.response.send_message(
            "🔓 Key Role removed. Staff commands follow the staff roles again (or Manage Server if none are set).",
            ephemeral=True)

    @app_commands.command(name="resetsetting", description="[Staff] Reset one edited value back to its default")
    @app_commands.check(staff_check)
    async def resetsetting(self, interaction: discord.Interaction, setting: str):
        if setting not in db.get_overrides(interaction.guild_id):
            await interaction.response.send_message("That setting hasn't been edited in this server.", ephemeral=True)
            return
        db.clear_override(interaction.guild_id, setting)
        await interaction.response.send_message(f"↩️ **{setting}** reset to the default value.", ephemeral=True)

    @resetsetting.autocomplete("setting")
    async def _reset_autocomplete(self, interaction: discord.Interaction, current: str):
        # Autocomplete instead of static choices: the choice list grows with
        # the shop catalog and Discord caps static choices at 25. This lists
        # only settings actually edited in this server — all a reset can touch.
        keys = sorted(db.get_overrides(interaction.guild_id))
        return [app_commands.Choice(name=k, value=k) for k in keys if current.lower() in k.lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Admin(bot))
