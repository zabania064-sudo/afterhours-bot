"""Economy commands: balance, daily, weekly, work, bank, transfers."""
import random
import time
from datetime import datetime, timedelta, timezone

import discord
from discord import app_commands
from discord.ext import commands

from core import db, family, ui
from core.config import CONFIG
from core.progress import bump_missions, check_achievements, mission_suffix, unlock_suffix
from core.settings import cfg_for

CFG = CONFIG
CODE = CFG["currency_code"]


def fmt(amount: int) -> str:
    """Money formatting lives in core.ui (grouped number + AHC suffix,
    no glyph bullet) — this stays as the economy cog's local name."""
    return ui.money(amount)


class Economy(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    # ---- shared logic (slash + prefix commands) ----
    # Each helper does the full action and returns the message text;
    # the bool is True when the action was refused (on cooldown /
    # already claimed) so the slash wrapper can answer ephemerally.
    # The prefix cog posts the same text publicly.

    def balance_embed(self, guild_id: int, member) -> discord.Embed:
        user = db.get_user(guild_id, member.id)
        bank = family.effective_bank(guild_id, member.id)
        merged = family.is_merged(db.get_marriage(guild_id, member.id))
        embed = ui.embed(title=f"💰 {member.display_name}'s balance")
        ui.portrait(embed, member)
        ui.stats(embed, [
            ("Wallet", fmt(user["wallet"])),
            ("Joint bank" if merged else "Bank", fmt(bank)),
            ("Net worth", fmt(user["wallet"] + bank)),
        ])
        return embed

    def claim_daily(self, guild_id: int, user_id: int) -> tuple[str, bool]:
        user = db.get_user(guild_id, user_id)
        now = datetime.now(timezone.utc)
        last = datetime.fromtimestamp(user["daily_last"], timezone.utc) if user["daily_last"] else None
        if last and now.date() == last.date():
            tomorrow = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
            wait = tomorrow - now
            hours, mins = wait.seconds // 3600, (wait.seconds % 3600) // 60
            return f"You already claimed today's reward. Next one in **{hours}h {mins}m**.", True
        daily_cfg = cfg_for(guild_id)["daily"]
        streak = user["daily_streak"] + 1 if last and (now.date() - last.date()).days == 1 else 1
        bonus = min(streak - 1, daily_cfg["streak_bonus_cap_days"]) * daily_cfg["streak_bonus_per_day"]
        amount = daily_cfg["base"] + bonus
        db.update(guild_id, user_id, daily_last=time.time(), daily_streak=streak)
        db.add_wallet(guild_id, user_id, amount, earned=True)
        done = bump_missions(guild_id, user_id, "daily")
        newly = check_achievements(guild_id, user_id)
        return (f"Daily reward claimed: {fmt(amount)} (streak: **{streak}** day{'s' if streak != 1 else ''})"
                + mission_suffix(done) + unlock_suffix(newly)), False

    def claim_weekly(self, guild_id: int, user_id: int) -> tuple[str, bool]:
        user = db.get_user(guild_id, user_id)
        weekly_cfg = cfg_for(guild_id)["weekly"]
        remaining = user["weekly_last"] + weekly_cfg["cooldown_seconds"] - time.time()
        if remaining > 0:
            days, hours = int(remaining // 86400), int((remaining % 86400) // 3600)
            return f"Weekly reward already claimed. Next one in **{days}d {hours}h**.", True
        amount = weekly_cfg["amount"]
        db.update(guild_id, user_id, weekly_last=time.time())
        db.add_wallet(guild_id, user_id, amount, earned=True)
        return f"Weekly reward claimed: {fmt(amount)}", False

    def do_work(self, guild_id: int, user_id: int) -> tuple[str, bool]:
        user = db.get_user(guild_id, user_id)
        work_cfg = cfg_for(guild_id)["work"]
        remaining = user["work_last"] + work_cfg["cooldown_seconds"] - time.time()
        if remaining > 0:
            mins, secs = int(remaining // 60), int(remaining % 60)
            return f"You're still tired from your last shift. Rest **{mins}m {secs}s** more.", True
        job = random.choice(work_cfg["jobs"])
        amount = random.randint(job["min"], job["max"])
        db.update(guild_id, user_id, work_last=time.time())
        db.add_wallet(guild_id, user_id, amount, earned=True)
        line = random.choice(job["lines"]).format(amount=f"{amount:,}")
        done = bump_missions(guild_id, user_id, "work")
        newly = check_achievements(guild_id, user_id)
        return f"**{job['name']}** — {line}" + mission_suffix(done) + unlock_suffix(newly), False

    def do_deposit(self, guild_id: int, user_id: int, amount: int) -> tuple[str, bool]:
        """Move AHC wallet -> bank. Returns (text, refused), shared by
        /deposit and the prefix command."""
        user = db.get_user(guild_id, user_id)
        if amount <= 0 or amount > user["wallet"]:
            return "You don't have that much in your wallet.", True
        cur = family.effective_bank(guild_id, user_id)
        family.set_effective_bank(guild_id, user_id, cur + amount)
        db.update(guild_id, user_id, wallet=user["wallet"] - amount)
        return f"Deposited {fmt(amount)} into your bank.", False

    def do_withdraw(self, guild_id: int, user_id: int, amount: int) -> tuple[str, bool]:
        """Move AHC bank -> wallet. Returns (text, refused), shared by
        /withdraw and the prefix command."""
        user = db.get_user(guild_id, user_id)
        cur = family.effective_bank(guild_id, user_id)
        if amount <= 0 or amount > cur:
            return "You don't have that much in your bank.", True
        family.set_effective_bank(guild_id, user_id, cur - amount)
        db.update(guild_id, user_id, wallet=user["wallet"] + amount)
        return f"Withdrew {fmt(amount)} into your wallet.", False

    def do_pay(self, guild_id: int, giver, target, amount: int) -> tuple[str, bool]:
        """Send AHC from the giver's wallet straight into the target's
        BANK (Grimm's call): the receiver never has to deposit it, and
        for a merged couple it lands in the joint bank, credited the
        same way /deposit credits. giver/target only need .id (and
        target .bot / .mention). Returns (text, refused), shared by
        /pay and the prefix command."""
        if target.bot or target.id == giver.id:
            return "You can't pay that member.", True
        user = db.get_user(guild_id, giver.id)
        if amount <= 0 or amount > user["wallet"]:
            return "You don't have that much in your wallet.", True
        db.add_wallet(guild_id, giver.id, -amount)
        family.set_effective_bank(guild_id, target.id,
                                  family.effective_bank(guild_id, target.id) + amount)
        return f"You sent {fmt(amount)} to {target.mention} — it landed in their bank.", False

    def payment_embed(self, giver, target, amount: int) -> discord.Embed:
        """The /pay confirmation box, shared by the slash command and
        the prefix command. Callers send the target's mention as the
        message content alongside it — the ping lives outside the
        embed, the details inside."""
        embed = ui.embed(title="💸 Payment sent", color=ui.SUCCESS)
        ui.stats(embed, [
            ("Amount", ui.money(amount)),
            ("From", giver.mention),
            ("To", target.mention),
            ("Lands in", "🏦 Their bank"),
        ])
        return embed

    @app_commands.command(name="balance", description="Check your wallet and bank balance")
    async def balance(self, interaction: discord.Interaction, member: discord.Member | None = None):
        member = member or interaction.user
        await interaction.response.send_message(embed=self.balance_embed(interaction.guild_id, member))

    @app_commands.command(name="daily", description="Claim your daily reward (streaks earn bonuses)")
    async def daily(self, interaction: discord.Interaction):
        text, already = self.claim_daily(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=ui.result(text, already, title="📅 Daily reward"), ephemeral=already)

    @app_commands.command(name="weekly", description="Claim your weekly reward")
    async def weekly(self, interaction: discord.Interaction):
        text, already = self.claim_weekly(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=ui.result(text, already, title="📅 Weekly reward"), ephemeral=already)

    @app_commands.command(name="work", description="Work a random night job for AHC")
    async def work(self, interaction: discord.Interaction):
        text, tired = self.do_work(interaction.guild_id, interaction.user.id)
        await interaction.response.send_message(embed=ui.result(text, tired, title="💼 Work"), ephemeral=tired)

    @app_commands.command(name="deposit", description="Move AHC from your wallet to your bank")
    async def deposit(self, interaction: discord.Interaction, amount: int):
        text, refused = self.do_deposit(interaction.guild_id, interaction.user.id, amount)
        await interaction.response.send_message(embed=ui.result(text, refused, title="🏦 Deposit"), ephemeral=refused)

    @app_commands.command(name="withdraw", description="Move AHC from your bank to your wallet")
    async def withdraw(self, interaction: discord.Interaction, amount: int):
        text, refused = self.do_withdraw(interaction.guild_id, interaction.user.id, amount)
        await interaction.response.send_message(embed=ui.result(text, refused, title="🏦 Withdraw"), ephemeral=refused)

    @app_commands.command(name="pay", description="Send AHC from your wallet straight into another member's bank")
    async def pay(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        text, refused = self.do_pay(interaction.guild_id, interaction.user, member, amount)
        if refused:
            await interaction.response.send_message(
                embed=ui.result(text, refused=True, title="💸 Payment"), ephemeral=True)
            return
        await interaction.response.send_message(
            content=member.mention, embed=self.payment_embed(interaction.user, member, amount))

    @app_commands.command(name="transfer", description="Transfer AHC from your wallet straight into another member's bank")
    async def transfer(self, interaction: discord.Interaction, member: discord.Member, amount: int):
        """The same member transfer as /pay under the other name
        members reach for — /give is the staff mint, so the member
        send lives under /pay and /transfer both."""
        text, refused = self.do_pay(interaction.guild_id, interaction.user, member, amount)
        if refused:
            await interaction.response.send_message(
                embed=ui.result(text, refused=True, title="💸 Transfer"), ephemeral=True)
            return
        await interaction.response.send_message(
            content=member.mention, embed=self.payment_embed(interaction.user, member, amount))


async def setup(bot: commands.Bot):
    await bot.add_cog(Economy(bot))
