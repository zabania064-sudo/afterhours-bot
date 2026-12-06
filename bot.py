"""After Hours economy bot — entry point.

Run:  python bot.py        (needs DISCORD_TOKEN in .env)
"""
import asyncio
import os

import discord
from discord.ext import commands

from core import ui
from core.config import CONFIG, TOKEN

# Features unlock phase by phase (the owner's test plan). Only cogs whose
# phase is listed in config.json "enabled_phases" are loaded, so a phase's
# commands don't exist in the server until that phase is approved.
PHASE_COGS = {
    # cogs.prefix rides on phase 1 (its economy commands live there); at
    # dispatch it checks each target cog is loaded, so its gambling and
    # gathering commands stay silent until phases 3 / 4 are enabled.
    1: ["cogs.economy", "cogs.levels", "cogs.admin", "cogs.prefix"],
    2: ["cogs.profile", "cogs.shop", "cogs.catalogue"],
    3: ["cogs.gambling", "cogs.leaderboard", "cogs.achievements", "cogs.missions", "cogs.help", "cogs.revive", "cogs.minigames"],
    4: ["cogs.fishing", "cogs.mining", "cogs.inventory", "cogs.trading"],
    5: ["cogs.marriage", "cogs.interact"],
    6: ["cogs.rpg"],
}
COGS = [cog for phase, cogs in PHASE_COGS.items() if phase in CONFIG["enabled_phases"] for cog in cogs]


class AfterHoursBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True          # needed for rank roles + member lookups
        intents.message_content = True  # needed for chat activity rewards
        # Some hosts (this dev VM) can only reach Discord through an egress
        # proxy. discord.py does not read HTTPS_PROXY by itself, so pass it in.
        proxy = os.environ.get("HTTPS_PROXY") or os.environ.get("https_proxy")
        super().__init__(command_prefix="!", intents=intents, proxy=proxy)
        self.tree.on_error = self._on_tree_error

    async def _on_tree_error(self, interaction: discord.Interaction, error: Exception):
        """Never leave a user staring at 'The application did not respond':
        explain permission failures, and surface anything else plainly."""
        from discord import app_commands
        if isinstance(error, (app_commands.MissingPermissions, app_commands.CheckFailure)):
            text = "⛔ That command is staff-only — it needs one of this server's AHC staff roles."
        else:
            name = interaction.command.name if interaction.command else "?"
            print(f"Command error in /{name}: {error!r}")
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
            await self.tree.sync()
            print(f"Loaded {len(COGS)} cogs, slash commands synced.")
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

    async def on_ready(self):
        print(f"Logged in as {self.user} (id {self.user.id})")


async def main():
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste the bot token.")
    async with AfterHoursBot() as bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
