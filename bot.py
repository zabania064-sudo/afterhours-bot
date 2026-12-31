"""After Hours economy bot — entry point.

Run:  python bot.py        (needs DISCORD_TOKEN in .env)
"""
import asyncio
import datetime
import os

import discord
from discord import app_commands
from discord.ext import commands

from core import botlog, ui
from core.config import CONFIG, TOKEN
from core.settings import cfg_for, gate_channel_id, log_gate_bounce
from core.staff import is_staff_command

# Features unlock phase by phase (the owner's test plan). Only cogs whose
# phase is listed in config.json "enabled_phases" are loaded, so a phase's
# commands don't exist in the server until that phase is approved.
PHASE_COGS = {
    # cogs.prefix rides on phase 1 (its economy commands live there); at
    # dispatch it checks each target cog is loaded, so its gambling and
    # gathering commands stay silent until phases 3 / 4 are enabled.
    1: ["cogs.economy", "cogs.levels", "cogs.admin", "cogs.prefix"],
    2: ["cogs.profile", "cogs.shop", "cogs.catalogue"],
    3: ["cogs.gambling", "cogs.leaderboard", "cogs.achievements", "cogs.missions", "cogs.help", "cogs.revive", "cogs.minigames", "cogs.translate", "cogs.poll", "cogs.watchdog"],
    4: ["cogs.fishing", "cogs.mining", "cogs.inventory", "cogs.trading"],
    5: ["cogs.marriage", "cogs.interact"],
    6: ["cogs.rpg"],
}
COGS = [cog for phase, cogs in PHASE_COGS.items() if phase in CONFIG["enabled_phases"] for cog in cogs]

# Staff tools that stay usable anywhere despite the staff-channel
# gate (Grimm, 2026-12-08): the boards' ephemeral view opens wherever
# a mod is standing, and marrying users is a public act, not desk work.
# /chatrevive joined 2026-12-24 when it became mods/owner-only: the
# ping belongs in the channel being revived, not at the desk.
STAFF_GATE_EXEMPT = {"board", "marryusers", "divorceusers", "chatrevive"}


class GateTree(app_commands.CommandTree):
    """The stock tree plus one global gate: staff commands (anything
    carrying a core.staff predicate) run only in the guild's staff
    channel once one is set — the same shape as the games and RPG
    channel gates. Unset, or the channel is gone, means anywhere: the
    gate can never lock staff out of their own tools."""

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        command = interaction.command
        guild = interaction.guild
        if command is None or guild is None:
            return True
        if command.name in STAFF_GATE_EXEMPT or not is_staff_command(command):
            return True
        raw = cfg_for(guild.id).get("shop", {}).get("staff_channel_id")
        if not raw:
            return True
        channel_id = int(raw)
        here = (gate_channel_id(interaction.channel)
                if interaction.channel is not None else interaction.channel_id)
        if here == channel_id:
            return True
        if guild.get_channel(channel_id) is None:
            return True  # the staff channel is gone — never lock staff out
        log_gate_bounce("staff", guild.id, here, channel_id)
        await interaction.response.send_message(
            embed=ui.result(f"Staff tools live in <#{channel_id}> — "
                            "the desk work stays at the desk.", refused=True),
            ephemeral=True)
        return False


class AfterHoursBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True          # needed for rank roles + member lookups
        intents.message_content = True  # needed for chat activity rewards
        # Some hosts (this dev VM) can only reach Discord through an egress
        # proxy. discord.py does not read HTTPS_PROXY by itself, so pass it in.
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        super().__init__(command_prefix="!", intents=intents, proxy=proxy,
                         tree_cls=GateTree)
        self.tree.on_error = self._on_tree_error

    async def _on_tree_error(self, interaction: discord.Interaction, error: Exception):
        """Never leave a user staring at 'The application did not respond':
        explain permission failures, and surface anything else plainly."""
        from discord import app_commands
        if isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)):
            if interaction.response.is_done():
                # A channel gate already explained itself with its own
                # pointer message. A second, generic refusal on top
                # would only confuse — and mislabel a channel bounce
                # as a permissions failure.
                return
            text = "⛔ That command is staff-only — it needs one of this server's AHC staff roles."
        else:
            name = interaction.command.name if interaction.command else "?"
            print(f"Command error in /{name}: {error!r}")
            botlog.log_event("errors", interaction.guild_id,
                             interaction.user.id, str(interaction.user),
                             f"/{name}", repr(error))
            text = "⚠️ That command hit an error — it's been logged. Try again in a moment."
        try:
            if interaction.response.is_done():
                await interaction.followup.send(embed=ui.result(text, refused=True), ephemeral=True)
            else:
                await interaction.response.send_message(embed=ui.result(text, refused=True), ephemeral=True)
        except Exception:
            pass

    async def close(self):
        from core import http
        await http.close()
        await super().close()

    async def setup_hook(self):
        for cog in COGS:
            await self.load_extension(cog)
        if os.environ.get("TEST_GUILD_ID"):
            # Dev mode: guild-only sync. Registering globally AND in the test
            # guild makes the client show every command twice.
            print(f"Loaded {len(COGS)} cogs (dev mode: guild sync only).")
        else:
            try:
                await self.tree.sync()
                print(f"Loaded {len(COGS)} cogs, slash commands synced.")
            except Exception as exc:
                # A failed sync (a rate limit after repeated restarts, a
                # command over Discord's cap) must never keep the bot
                # offline: boot on the previously registered commands
                # and shout about it, so the failure is impossible to miss.
                print(f"[{datetime.datetime.now():%H:%M:%S}] GLOBAL SYNC "
                      f"FAILED: {exc!r} — booting on previously registered "
                      f"commands.", flush=True)
        await self._sync_test_guild()

    async def _sync_test_guild(self):
        """Guild-scoped commands update almost instantly (global ones lag),
        so during development the test server gets its own sync."""
        guild_id = os.environ.get("TEST_GUILD_ID")
        if not guild_id:
            return
        guild = discord.Object(id=int(guild_id))
        try:
            self.tree.copy_global_to(guild=guild)
            await self.tree.sync(guild=guild)
            print(f"Test-guild command sync OK for guild {guild_id}.")
        except Exception as exc:
            print(f"Test-guild sync skipped ({exc}) — is the bot in that server yet?")

    async def on_guild_join(self, guild: discord.Guild):
        if str(guild.id) == os.environ.get("TEST_GUILD_ID"):
            await self._sync_test_guild()

    async def on_interaction(self, interaction: discord.Interaction):
        cmd = interaction.command.name if interaction.command else "?"
        print(f"interaction: /{cmd} from user {interaction.user.id} in guild {interaction.guild_id}", flush=True)
        # Bot log [CMD]: slash command invocations only (not buttons
        # or autocomplete), who + command + channel + guild.
        if interaction.type is discord.InteractionType.application_command \
                and interaction.command is not None:
            botlog.log_event("commands", interaction.guild_id,
                             interaction.user.id, str(interaction.user),
                             f"/{interaction.command.qualified_name}",
                             f"channel {interaction.channel_id}")

    async def on_command(self, ctx: commands.Context):
        """Prefix commands land in the same [CMD] log."""
        botlog.log_event("commands", ctx.guild.id if ctx.guild else 0,
                         ctx.author.id, str(ctx.author),
                         f"!{ctx.command.qualified_name if ctx.command else '?'}",
                         f"channel {ctx.channel.id}")

    async def on_audit_log_entry_create(self, entry: discord.AuditLogEntry):
        """Moderation the bot observes: bans, kicks, timeouts, role
        changes land in [MOD] whoever performed them."""
        watched = {
            discord.AuditLogAction.ban, discord.AuditLogAction.unban,
            discord.AuditLogAction.kick,
            discord.AuditLogAction.member_update,
            discord.AuditLogAction.member_role_update,
        }
        if entry.action not in watched:
            return
        target = getattr(entry.target, "id", 0)
        botlog.log_event("moderation", entry.guild.id,
                         entry.user.id if entry.user else 0,
                         str(entry.user) if entry.user else "",
                         entry.action.name,
                         f"target {target}"
                         + (f" — {entry.reason}" if entry.reason else ""))

    async def on_ready(self):
        print(f"Logged in as {self.user} (id {self.user.id})")


async def main():
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste the bot token.")
    async with AfterHoursBot() as bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
