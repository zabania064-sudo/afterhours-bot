"""Economy commands: balance, daily, weekly, work, bank, transfers."""
import random
import time
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from core import db
from core.config import CONFIG
from core.progress import bump_missions, check_achievements, mission_suffix, unlock_suffix
from core.settings import cfg_for

CFG = CONFIG
EMOJI = CFG["currency_emoji"]
CODE = CFG["currency_code"]


def fmt(amount: int) -> str:
    return f"{EMOJI} **{amount:,}** {CODE}"


class Economy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    @app_commands.command(name="balance", description="Check your wallet and bank balance")
    async def balance(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        user = db.get_user(interaction.guild_id, member.id)
        embed = discord.Embed(title=f"{member.display_name}'s balance", color=discord.Color.gold())
        embed.add_field(name="Wallet", value=fmt(user["wallet"]), inline=True)
        embed.add_field(name="Bank", value=fmt(user["bank"]), inline=True)
        embed.add_field(name="Net worth", value=fmt(user["wallet"] + user["bank"]), inline=True)
        await interaction.response.send_message(embed=embed)

    @app_commands.command(name="daily", description="Claim your daily reward (streaks earn bonuses)")
    async def daily(self, interaction: discord.Interaction):
        user = db.get_user(interaction.guild_id, interaction.user.id)
        now = datetime.now(timezone.utc)
        last = datetime.fromtimestamp(user["daily_last"], timezone.utc) if user["daily_last"] else None
        if last and now.date() == last.date():
            tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            wait = tomorrow - now
            hours, mins = wait.seconds // 3600, (wait.seconds % 3600) // 60
            await interaction.response.send_message(
                f"You already claimed today's reward. Next one in **{hours}h {mins}m**.", ephemeral=True
            )
            return
        daily_cfg = cfg_for(interaction.guild_id)["daily"]
        streak = user["daily_streak"] + 1 if last and (now.date() - last.date()).days == 1 else 1
        bonus = min(streak - 1, daily_cfg["streak_bonus_cap_days"]) * daily_cfg["streak_bonus_per_day"]
        amount = daily_cfg["base"] + bonus
        db.update(interaction.guild_id, interaction.user.id, daily_last=time.time(), daily_streak=streak)
        db.add_wallet(interaction.guild_id, interaction.user.id, amount, earned=True)
        done = bump_missions(interaction.guild_id, interaction.user.id, "daily")
        newly = check_achievements(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(
            f"Daily reward claimed: {fmt(amount)} (streak: **{streak}** day{'s' if streak != 1 else ''})"
            + mission_suffix(done) + unlock_suffix(newly)
        )

    @app_commands.command(name="weekly", description="Claim your weekly reward")
    async def weekly(self, interaction: discord.Interaction):
        user = db.get_user(interaction.guild_id, interaction.user.id)
        remaining = user["weekly_last"] + 7 * 24 * 3600 - time.time()
        if remaining > 0:
            days, hours = int(remaining // 86400), int((remaining % 86400) // 3600)
            await interaction.response.send_message(
                f"Weekly reward already claimed. Next one in **{days}d {hours}h**.", ephemeral=True
            )
            return
        amount = cfg_for(interaction.guild_id)["weekly"]["amount"]
        db.update(interaction.guild_id, interaction.user.id, weekly_last=time.time())
        db.add_wallet(interaction.guild_id, interaction.user.id, amount, earned=True)
        await interaction.response.send_message(f"Weekly reward claimed: {fmt(amount)}")

    @app_commands.command(name="work", description="Work a random night job for AH Credits")
    async def work(self, interaction: discord.Interaction):
        user = db.get_user(interaction.guild_id, interaction.user.id)
        work_cfg = cfg_for(interaction.guild_id)["work"]
        remaining = user["work_last"] + work_cfg["cooldown_seconds"] - time.time()
        if remaining > 0:
            mins, secs = int(remaining // 60), int(remaining % 60)
            await interaction.response.send_message(
                f"You're still tired from your last shift. Rest **{mins}m {secs}s** more.", ephemeral=True
            )
            return
        job = random.choice(work_cfg["jobs"])
        amount = random.randint(job["min"], job["max"])
        db.update(interaction.guild_id, interaction.user.id, work_last=time.time())
        db.add_wallet(interaction.guild_id, interaction.user.id, amount, earned=True)
        line = random.choice(job["lines"]).format(amount=f"{amount:,}")
        done = bump_missions(interaction.guild_id, interaction.user.id, "work")
        newly = check_achievements(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(
            f"**{job['name']}** — {line}" + mission_suffix(done) + unlock_suffix(newly))

    @app_commands.command(name="deposit", description="Move AH Credits from your wallet to your bank")
    async def deposit(self, interaction: discord.Interaction, amount: int):
        user = db.get_user(interaction.guild_id, interaction.user.id)
        if amount <= 0 or amount > user["wallet"]:
            await interaction.response.send_message("You don't have that much in your wallet.", ephemeral=True)
            return
        db.update(
            interaction.guild_id, interaction.user.id,
            wallet=user["wallet"] - amount, bank=user["bank"] + amount,
        )
        await interaction.response.send_message(f"Deposited {fmt(amount)} into your bank.")

    @app_commands.command(name="withdraw", description="Move AH Credits from your bank to your wallet")
    async def withdraw(self, interaction: discord.Interaction, amount: int):
        user = db.get_user(interaction.guild_id, interaction.user.id)
        if amount <= 0 or amount > user["bank"]:
            await interaction.response.send_message("You don't have that much in your bank.", ephemeral=True)
            return
        db.update(
            interaction.guild_id, interaction.user.id,
            wallet=user["wallet"] + amount, bank=user["bank"] - amount,
        )
        await interaction.response.send_message(f"Withdrew {fmt(amount)} into your wallet.")

    @app_commands.command(name="pay", description="Send AH Credits from your wallet to another member")
    async def pay(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        if member.bot or member.id == interaction.user.id:
            await interaction.response.send_message("You can't pay that member.", ephemeral=True)
            return
        user = db.get_user(interaction.guild_id, interaction.user.id)
        if amount <= 0 or amount > user["wallet"]:
            await interaction.response.send_message("You don't have that much in your wallet.", ephemeral=True)
            return
        db.add_wallet(interaction.guild_id, interaction.user.id, -amount)
        db.add_wallet(interaction.guild_id, member.id, amount)
        await interaction.response.send_message(f"You sent {fmt(amount)} to {member.mention}.")


async def setup(bot: commands.Bot):
    await bot.add_cog(Economy(bot))
