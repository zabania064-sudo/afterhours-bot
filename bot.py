"""After Hours economy bot — entry point.

Run:  python bot.py        (needs DISCORD_TOKEN in .env)
"""
import asyncio

import discord
from discord.ext import commands

from core.config import TOKEN

COGS = ["cogs.economy", "cogs.levels", "cogs.gambling", "cogs.profile", "cogs.admin"]


class AfterHoursBot(commands.Bot):
    def __init__(self):
        intents = discord.Intents.default()
        intents.members = True          # needed for rank roles + member lookups
        intents.message_content = True  # needed for chat activity rewards
        super().__init__(command_prefix="!", intents=intents)

    async def setup_hook(self):
        for cog in COGS:
            await self.load_extension(cog)
        await self.tree.sync()
        print(f"Loaded {len(COGS)} cogs, slash commands synced.")

    async def on_ready(self):
        print(f"Logged in as {self.user} (id {self.user.id})")


async def main():
    if not TOKEN:
        raise SystemExit("DISCORD_TOKEN is missing. Copy .env.example to .env and paste the bot token.")
    async with AfterHoursBot() as bot:
        await bot.start(TOKEN)


if __name__ == "__main__":
    asyncio.run(main())
