"""Gambling suite. Bets come out of the wallet only — bank money is safe."""
import asyncio
import random
import secrets
import time
from pathlib import Path
from types import SimpleNamespace

import discord
from discord import app_commands
from discord.ext import commands

from core import db, ui
from core.config import CONFIG
from core.family import is_restricted, restriction_text
from core.progress import bump_missions, check_achievements, mission_suffix, unlock_suffix
from core.settings import cfg_for, games_channel_block, gate_channel_id

CODE = CONFIG["currency_code"]
ASSETS = Path(__file__).resolve().parent.parent / "assets"

SLOT_SYMBOLS = ["🍋", "🍒", "🔔", "⭐", "🌙", "💎"]
SLOT_PAYOUTS = {"💎": 10, "🌙": 8, "⭐": 5, "🔔": 4, "🍒": 3, "🍋": 2}  # 3 of a kind, x bet
DICE_FACES = ["⚀", "⚁", "⚂", "⚃", "⚄", "⚅"]


# ---------------- animation frames ----------------
# Every gambling game plays a short edit animation before the reveal,
# the coinflip pattern: an in-progress embed flips through frames and
# the last frame lands on the true result. The frame builders are pure
# so both command surfaces and the tests share them.

def slots_frames(final: list[str]) -> list[str]:
    """Reels blur, then lock left to right onto the final symbols."""
    frames = [" | ".join(random.choice(SLOT_SYMBOLS) for _ in range(3))
              for _ in range(3)]
    frames.append(f"{final[0]} | " + " | ".join(
        random.choice(SLOT_SYMBOLS) for _ in range(2)))
    frames.append(f"{final[0]} | {final[1]} | {random.choice(SLOT_SYMBOLS)}")
    frames.append(" | ".join(final))
    return frames


def dice_frames(mine: int, house: int) -> list[str]:
    """Dice tumble through random faces, then settle on the rolls."""
    frames = [f"{random.choice(DICE_FACES)} vs {random.choice(DICE_FACES)}"
              for _ in range(4)]
    frames.append(f"{DICE_FACES[mine - 1]} vs {DICE_FACES[house - 1]}")
    return frames


def roulette_frames(spin: int) -> list[int]:
    """Numbers the wheel ticks past before it stops on the spin."""
    frames = [random.randint(0, 36) for _ in range(6)]
    frames.append(spin)
    return frames


def roulette_label(n: int) -> str:
    color = "🟢" if n == 0 else ("🔴" if n in RED_NUMBERS else "⚫")
    return f"{color} **{n}**"


def highlow_frames(first: int, second: int) -> list[str]:
    """The first number holds while the next one cycles, then lands."""
    frames = [f"First number: **{first}** → next: **{random.randint(1, 100)}**"
              for _ in range(4)]
    frames.append(f"First number: **{first}** → next: **{second}**")
    return frames


class Gambling(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot
        self._last_bet: dict[int, float] = {}

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        """The tables gate, twin of the RPG channel gate. Once a guild
        names a games channel, every gambling command runs only there;
        anywhere else earns a private pointer at the channel. Unset
        means the tables run anywhere, as they always have."""
        guild = interaction.guild
        if guild is None:
            return True
        here = (gate_channel_id(interaction.channel)
                if interaction.channel is not None else interaction.channel_id)
        block = games_channel_block(guild.id, here)
        if block is not None:
            await interaction.response.send_message(
                embed=ui.result(f"The tables live in <#{block}> — coinflip, "
                                "slots, blackjack and the rest wait for you "
                                "there.", refused=True), ephemeral=True)
            return False
        return True

    def _place_bet(self, interaction: discord.Interaction, bet: int) -> tuple[str | None, int]:
        """Validates and deducts a bet. Returns (error, effective_bet); error
        is None on success. A bet above the max is CLAMPED to the max, never
        rejected (Grimm's rule): the game runs on the clamped amount, which
        every game message displays, and the wallet check uses it too."""
        if is_restricted(interaction.guild_id, interaction.user.id):
            return restriction_text(interaction.guild_id, interaction.user.id), bet
        limits = cfg_for(interaction.guild_id)["gambling"]
        if bet < limits["min_bet"]:
            return f"Minimum bet is **{limits['min_bet']:,}** {CODE}.", bet
        bet = min(bet, limits["max_bet"])
        now = time.time()
        if now - self._last_bet.get(interaction.user.id, 0) < limits["cooldown_seconds"]:
            return "Slow down — wait a few seconds between bets.", bet
        user = db.get_user(interaction.guild_id, interaction.user.id)
        if bet > user["wallet"]:
            return "Not enough in your wallet (bank money can't be gambled — withdraw first).", bet
        self._last_bet[interaction.user.id] = now
        db.add_wallet(interaction.guild_id, interaction.user.id, -bet)
        db.update(interaction.guild_id, interaction.user.id,
                  total_gambled=user["total_gambled"] + bet)
        return None, bet

    def _payout(self, interaction: discord.Interaction, amount: int) -> None:
        if amount <= 0:
            return
        user = db.get_user(interaction.guild_id, interaction.user.id)
        db.add_wallet(interaction.guild_id, interaction.user.id, amount)
        db.update(interaction.guild_id, interaction.user.id,
                  total_won=user["total_won"] + amount)

    def _settle(self, interaction: discord.Interaction, wager: int, payout: int) -> str:
        """Record stats, advance missions, check achievements after a game.
        Returns a suffix announcing anything newly earned."""
        gid, uid = interaction.guild_id, interaction.user.id
        db.record_game(gid, uid, wager, payout)
        done = bump_missions(gid, uid, "gamble_play")
        if payout > wager:
            done += bump_missions(gid, uid, "gamble_win")
        return mission_suffix(done) + unlock_suffix(check_achievements(gid, uid))

    async def _reject(self, interaction: discord.Interaction, error: str):
        await interaction.response.send_message(embed=ui.result(error, refused=True), ephemeral=True)

    @staticmethod
    def _ctx(guild_id: int, user_id: int):
        """A minimal interaction stand-in carrying the two fields the
        bet/payout/settle helpers read — the same duck-typing the views
        already use when they settle outside an interaction."""
        return SimpleNamespace(guild_id=guild_id, user=SimpleNamespace(id=user_id))

    def flip_coin(self, guild_id: int, user_id: int, choice: str, bet: int):
        """One full coinflip round (bet, flip, payout, settle) with no
        Discord I/O, shared by /coinflip and the prefix command.
        Returns (error, bet, result, text); on error the rest is unused."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        result = random.choice(["heads", "tails"])
        if result == choice:
            self._payout(ctx, bet * 2)
            payout = bet * 2
            msg = f"🪙 The coin landed on **{result}** — you won **{bet * 2:,}** {CODE}!"
        else:
            payout = 0
            msg = f"🪙 The coin landed on **{result}**. You lost **{bet:,}** {CODE}."
        return None, bet, result, msg + self._settle(ctx, bet, payout)

    def spin_roulette(self, guild_id: int, user_id: int, bet: int, pick: str,
                      number: int | None = None):
        """One roulette spin (validate, bet, spin, payout, settle) with
        no Discord I/O, shared by /roulette and the prefix command.
        Returns (error, bet, spin, text); spin feeds the animation."""
        if pick == "number" and (number is None or not 0 <= number <= 36):
            return "For a single-number bet, give a number from 0 to 36.", bet, None, None
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        spin = random.randint(0, 36)
        color = "🟢 green" if spin == 0 else ("🔴 red" if spin in RED_NUMBERS else "⚫ black")
        if pick == "number":
            won, mult, label = (spin == number), 36, f"number {number}"
        elif pick == "red":
            won, mult, label = spin in RED_NUMBERS, 2, "red"
        elif pick == "black":
            won, mult, label = spin != 0 and spin not in RED_NUMBERS, 2, "black"
        elif pick == "even":
            won, mult, label = spin != 0 and spin % 2 == 0, 2, "even"
        else:
            won, mult, label = spin % 2 == 1, 2, "odd"
        if won:
            payout = bet * mult
            self._payout(ctx, payout)
            msg = f"🎡 The ball lands on **{spin}** ({color}) — your **{label}** bet wins **{payout:,}** {CODE}!"
        else:
            payout = 0
            msg = f"🎡 The ball lands on **{spin}** ({color}). Your **{label}** bet lost **{bet:,}** {CODE}."
        return None, bet, spin, msg + self._settle(ctx, bet, payout)

    def start_blackjack(self, guild_id: int, user_id: int, bet: int):
        """Deal a blackjack hand, shared by /blackjack and the prefix
        command. Returns (error, bet, view, text): text is set when the
        hand settles on the deal (blackjack or push) — the caller just
        sends it; otherwise the caller sends the live view and stores
        the sent message on view.message."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        deck = [(r, s) for s in SUITS for r in RANKS]
        random.shuffle(deck)
        player = [deck.pop(), deck.pop()]
        dealer = [deck.pop(), deck.pop()]
        view = BlackjackView(self, ctx, bet, player, dealer, deck)
        if hand_value(player) == 21:
            view.settled = True
            if hand_value(dealer) == 21:
                self._payout(ctx, bet)
                return None, bet, view, (view.table_text(reveal=True, result="Both blackjack — push, bet refunded.")
                                         + self._settle(ctx, bet, bet))
            payout = int(bet * 2.5)
            self._payout(ctx, payout)
            return None, bet, view, (view.table_text(reveal=True, result=f"**BLACKJACK!** You win **{payout:,}** {CODE}!")
                                     + self._settle(ctx, bet, payout))
        return None, bet, view, None

    def play_slots(self, guild_id: int, user_id: int, bet: int):
        """One slots spin (bet, reels, payout, settle) with no Discord
        I/O, shared by /slots and the prefix command.
        Returns (error, bet, reels, text); reels feed the animation."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        reels = [random.choice(SLOT_SYMBOLS) for _ in range(3)]
        display = " | ".join(reels)
        payout = 0
        if reels[0] == reels[1] == reels[2]:
            payout = bet * SLOT_PAYOUTS[reels[0]]
            self._payout(ctx, payout)
            msg = f"🎰 {display}\n**JACKPOT!** Three {reels[0]} — you won **{payout:,}** {CODE}!"
        elif reels[0] == reels[1] or reels[1] == reels[2] or reels[0] == reels[2]:
            payout = int(bet * 1.2)
            self._payout(ctx, payout)
            msg = f"🎰 {display}\nA pair! You won **{payout:,}** {CODE}."
        else:
            msg = f"🎰 {display}\nNo match. You lost **{bet:,}** {CODE}."
        return None, bet, reels, msg + self._settle(ctx, bet, payout)

    def play_dice(self, guild_id: int, user_id: int, bet: int):
        """One dice roll against the house, shared by /dice and the
        prefix command. Returns (error, bet, (mine, house), text);
        the rolls feed the animation."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        mine, house = random.randint(1, 6), random.randint(1, 6)
        if mine > house:
            payout = bet * 2
            self._payout(ctx, payout)
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}** — you won **{payout:,}** {CODE}!"
        elif mine == house:
            payout = bet
            self._payout(ctx, payout)
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}** — tie, bet refunded."
        else:
            payout = 0
            msg = f"🎲 You rolled **{mine}**, house rolled **{house}**. You lost **{bet:,}** {CODE}."
        return None, bet, (mine, house), msg + self._settle(ctx, bet, payout)

    def play_highlow(self, guild_id: int, user_id: int, guess: str, bet: int):
        """One high-low round; guess is "higher" or "lower". Shared by
        /highlow and the prefix command. Returns (error, bet,
        (first, second), text); the numbers feed the animation."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None, None
        first = random.randint(1, 100)
        second = random.randint(1, 100)
        while second == first:
            second = random.randint(1, 100)
        correct = (second > first) == (guess == "higher")
        if correct:
            payout = int(bet * 1.9)
            self._payout(ctx, payout)
            msg = (f"🔢 First number: **{first}** → next: **{second}**. "
                   f"You guessed right — won **{payout:,}** {CODE}!")
        else:
            payout = 0
            msg = (f"🔢 First number: **{first}** → next: **{second}**. "
                   f"Wrong call — lost **{bet:,}** {CODE}.")
        return None, bet, (first, second), msg + self._settle(ctx, bet, payout)

    def start_mines(self, guild_id: int, user_id: int, bet: int):
        """Place the bet and build the mines board, shared by /mine and
        the prefix command. Returns (error, bet, view): the caller sends
        view.board_text() with the view and stores the sent message on
        view.message."""
        ctx = self._ctx(guild_id, user_id)
        err, bet = self._place_bet(ctx, bet)
        if err:
            return err, bet, None
        return None, bet, MinesView(self, ctx, bet, MINES_COUNT)

    @app_commands.command(name="coinflip", description="Bet on heads or tails — win double")
    @app_commands.choices(choice=[
        app_commands.Choice(name="Heads", value="heads"),
        app_commands.Choice(name="Tails", value="tails"),
    ])
    async def coinflip(self, interaction: discord.Interaction, choice: app_commands.Choice[str], bet: int):
        err, bet, result, msg = self.flip_coin(interaction.guild_id, interaction.user.id, choice.value, bet)
        if err:
            return await self._reject(interaction, err)
        flip_embed = ui.embed(
            title="🪙 Flipping...",
            description=f"{interaction.user.mention} called **{choice.value}** for **{bet:,}** {CODE}...",
        )
        flip_file = discord.File(ASSETS / "coin_flip.gif", filename="coin_flip.gif")
        flip_embed.set_image(url="attachment://coin_flip.gif")
        await interaction.response.send_message(embed=flip_embed, file=flip_file)
        await asyncio.sleep(1.4)
        result_embed = ui.result(msg, title="🪙 Coinflip")
        result_file = discord.File(ASSETS / f"coin_{result}.png", filename=f"coin_{result}.png")
        result_embed.set_image(url=f"attachment://coin_{result}.png")
        await interaction.edit_original_response(embed=result_embed, attachments=[result_file])

    @app_commands.command(name="slots", description="Spin the slot machine")
    async def slots(self, interaction: discord.Interaction, bet: int):
        err, bet, reels, msg = self.play_slots(interaction.guild_id, interaction.user.id, bet)
        if err:
            return await self._reject(interaction, err)
        frames = slots_frames(reels)
        await interaction.response.send_message(
            embed=ui.embed(title="🎰 Spinning...", description=f"**{frames[0]}**"))
        for frame in frames[1:]:
            await asyncio.sleep(0.35)
            await interaction.edit_original_response(
                embed=ui.embed(title="🎰 Spinning...", description=f"**{frame}**"))
        await asyncio.sleep(0.25)
        await interaction.edit_original_response(embed=ui.result(msg, title="🎰 Slots"))

    @app_commands.command(name="dice", description="Roll a die against the house — higher roll wins double")
    async def dice(self, interaction: discord.Interaction, bet: int):
        err, bet, rolls, msg = self.play_dice(interaction.guild_id, interaction.user.id, bet)
        if err:
            return await self._reject(interaction, err)
        frames = dice_frames(*rolls)
        await interaction.response.send_message(
            embed=ui.embed(title="🎲 Rolling...", description=f"**{frames[0]}**"))
        for frame in frames[1:]:
            await asyncio.sleep(0.28)
            await interaction.edit_original_response(
                embed=ui.embed(title="🎲 Rolling...", description=f"**{frame}**"))
        await asyncio.sleep(0.25)
        await interaction.edit_original_response(embed=ui.result(msg, title="🎲 Dice"))

    @app_commands.command(name="highlow", description="A number is drawn (1-100). Guess if the next is higher or lower")
    @app_commands.choices(guess=[
        app_commands.Choice(name="Higher", value="higher"),
        app_commands.Choice(name="Lower", value="lower"),
    ])
    async def highlow(self, interaction: discord.Interaction, guess: app_commands.Choice[str], bet: int):
        err, bet, numbers, msg = self.play_highlow(interaction.guild_id, interaction.user.id, guess.value, bet)
        if err:
            return await self._reject(interaction, err)
        frames = highlow_frames(*numbers)
        await interaction.response.send_message(
            embed=ui.embed(title="🔢 Drawing...", description=frames[0]))
        for frame in frames[1:]:
            await asyncio.sleep(0.3)
            await interaction.edit_original_response(
                embed=ui.embed(title="🔢 Drawing...", description=frame))
        await asyncio.sleep(0.25)
        await interaction.edit_original_response(embed=ui.result(msg, title="🔢 High or Low"))

    @app_commands.command(name="blackjack", description="Play blackjack against the dealer — blackjack pays 3:2")
    async def blackjack(self, interaction: discord.Interaction, bet: int):
        err, bet, view, text = self.start_blackjack(interaction.guild_id, interaction.user.id, bet)
        if err:
            return await self._reject(interaction, err)
        if text is not None:
            await interaction.response.send_message(embed=ui.result(text, title="🃏 Blackjack"))
            return
        await interaction.response.send_message(
            embed=ui.embed(title="🃏 Blackjack", description="Shuffling the deck..."))
        await asyncio.sleep(0.7)
        await interaction.edit_original_response(
            embed=ui.embed(title="🃏 Blackjack", description="Dealing..."))
        await asyncio.sleep(0.7)
        await interaction.edit_original_response(
            content=view.table_text(reveal=False), embed=None, view=view)
        view.message = await interaction.original_response()

    @app_commands.command(name="roulette", description="Bet on red/black/even/odd (2x) or a single number (36x)")
    @app_commands.choices(pick=[
        app_commands.Choice(name="Red", value="red"),
        app_commands.Choice(name="Black", value="black"),
        app_commands.Choice(name="Even", value="even"),
        app_commands.Choice(name="Odd", value="odd"),
        app_commands.Choice(name="Single number (use the number option)", value="number"),
    ])
    async def roulette(self, interaction: discord.Interaction, bet: int,
                       pick: app_commands.Choice[str], number: int | None = None):
        err, bet, spin, msg = self.spin_roulette(interaction.guild_id, interaction.user.id, bet, pick.value, number)
        if err:
            return await self._reject(interaction, err)
        frames = roulette_frames(spin)
        await interaction.response.send_message(
            embed=ui.embed(title="🎡 Spinning...", description=roulette_label(frames[0])))
        for i, n in enumerate(frames[1:], start=1):
            await asyncio.sleep(0.13 + i * 0.06)
            await interaction.edit_original_response(
                embed=ui.embed(title="🎡 Spinning...", description=roulette_label(n)))
        await asyncio.sleep(0.25)
        await interaction.edit_original_response(embed=ui.result(msg, title="🎡 Roulette"))

    @app_commands.command(name="mine", description="Mines: reveal tiles, dodge the mines, cash out before you hit one")
    async def mine(self, interaction: discord.Interaction, bet: int):
        err, bet, view = self.start_mines(interaction.guild_id, interaction.user.id, bet)
        if err:
            return await self._reject(interaction, err)
        await interaction.response.send_message(
            embed=ui.embed(title="💣 Mines", description="Placing the mines..."))
        await asyncio.sleep(0.9)
        await interaction.edit_original_response(
            content=view.board_text(), embed=None, view=view)
        view.message = await interaction.original_response()


# ---------------- blackjack ----------------

SUITS = ["♠", "♥", "♦", "♣"]
RANKS = ["A", "2", "3", "4", "5", "6", "7", "8", "9", "10", "J", "Q", "K"]


def hand_value(cards: list[tuple[str, str]]) -> int:
    total, aces = 0, 0
    for rank, _ in cards:
        if rank == "A":
            aces += 1
            total += 11
        elif rank in ("J", "Q", "K"):
            total += 10
        else:
            total += int(rank)
    while total > 21 and aces:
        total -= 10
        aces -= 1
    return total


def fmt_hand(cards: list[tuple[str, str]], hide_second: bool = False) -> str:
    shown = [f"{r}{s}" for r, s in cards]
    if hide_second and len(shown) > 1:
        shown[1] = "🂠"
    return " ".join(shown)


class BlackjackView(discord.ui.View):
    def __init__(self, cog: "Gambling", interaction: discord.Interaction, bet: int,
                 player: list, dealer: list, deck: list):
        super().__init__(timeout=180)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.bet = bet
        self.player = player
        self.dealer = dealer
        self.deck = deck
        self.settled = False
        self.message: discord.Message | None = None

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=ui.result("This isn't your hand — start your own with /blackjack.", refused=True),
                ephemeral=True)
            return False
        return True

    def table_text(self, reveal: bool, result: str = "") -> str:
        pv = hand_value(self.player)
        dv = hand_value(self.dealer) if reveal else "?"
        text = (f"🃏 **Blackjack** — bet **{self.bet:,}** {CODE}\n"
                f"Dealer: {fmt_hand(self.dealer, hide_second=not reveal)} ({dv})\n"
                f"You: {fmt_hand(self.player)} (**{pv}**)")
        return text + (f"\n\n{result}" if result else "")

    async def _finish(self, interaction: discord.Interaction | None, result: str, payout: int):
        if self.settled:
            return
        self.settled = True
        for child in self.children:
            child.disabled = True
        self.stop()
        fake = type("I", (), {"guild_id": self.guild_id, "user": type("U", (), {"id": self.user_id})()})()
        self.cog._payout(fake, payout)
        suffix = self.cog._settle(fake, self.bet, payout)
        text = self.table_text(reveal=True, result=result)
        rewards = ui.result(suffix, title="🎉 Rewards earned") if suffix.strip() else None
        try:
            if interaction is not None:
                await interaction.response.edit_message(content=text, embed=rewards, view=self)
            elif self.message is not None:
                await self.message.edit(content=text, embed=rewards, view=self)
        except discord.HTTPException:
            pass

    def _dealer_play(self):
        while hand_value(self.dealer) < 17:
            self.dealer.append(self.deck.pop())

    async def _stand_flow(self, interaction: discord.Interaction | None):
        self._dealer_play()
        pv, dv = hand_value(self.player), hand_value(self.dealer)
        if dv > 21:
            await self._finish(interaction, f"Dealer busts with {dv} — you win **{self.bet * 2:,}** {CODE}!", self.bet * 2)
        elif pv > dv:
            await self._finish(interaction, f"{pv} beats {dv} — you win **{self.bet * 2:,}** {CODE}!", self.bet * 2)
        elif pv == dv:
            await self._finish(interaction, f"Push at {pv} — bet refunded.", self.bet)
        else:
            await self._finish(interaction, f"Dealer's {dv} beats your {pv}. You lost **{self.bet:,}** {CODE}.", 0)

    @discord.ui.button(label="Hit", style=discord.ButtonStyle.primary)
    async def hit(self, interaction: discord.Interaction, button: discord.ui.Button):
        self.player.append(self.deck.pop())
        pv = hand_value(self.player)
        self.children[2].disabled = True  # no doubling after a hit
        if pv > 21:
            await self._finish(interaction, f"Bust with {pv}. You lost **{self.bet:,}** {CODE}.", 0)
        elif pv == 21:
            await self._stand_flow(interaction)
        else:
            await interaction.response.edit_message(content=self.table_text(reveal=False), view=self)

    @discord.ui.button(label="Stand", style=discord.ButtonStyle.secondary)
    async def stand(self, interaction: discord.Interaction, button: discord.ui.Button):
        await self._stand_flow(interaction)

    @discord.ui.button(label="Double", style=discord.ButtonStyle.success)
    async def double(self, interaction: discord.Interaction, button: discord.ui.Button):
        user = db.get_user(self.guild_id, self.user_id)
        if user["wallet"] < self.bet:
            await interaction.response.send_message(
                embed=ui.result("Not enough in your wallet to double.", refused=True), ephemeral=True)
            return
        db.add_wallet(self.guild_id, self.user_id, -self.bet)
        db.update(self.guild_id, self.user_id, total_gambled=user["total_gambled"] + self.bet)
        self.bet *= 2
        self.player.append(self.deck.pop())
        pv = hand_value(self.player)
        if pv > 21:
            await self._finish(interaction, f"Doubled… and bust with {pv}. You lost **{self.bet:,}** {CODE}.", 0)
        else:
            await self._stand_flow(interaction)

    async def on_timeout(self):
        if not self.settled:
            self._dealer_play()
            pv, dv = hand_value(self.player), hand_value(self.dealer)
            if dv > 21 or pv > dv:
                result, payout = f"Timed out (auto-stand). You win **{self.bet * 2:,}** {CODE}!", self.bet * 2
            elif pv == dv:
                result, payout = "Timed out (auto-stand). Push — bet refunded.", self.bet
            else:
                result, payout = f"Timed out (auto-stand). Dealer wins. You lost **{self.bet:,}** {CODE}.", 0
            await self._finish(None, result, payout)


RED_NUMBERS = {1, 3, 5, 7, 9, 12, 14, 16, 18, 19, 21, 23, 25, 27, 30, 32, 34, 36}


# ---------------- mines ----------------

MINES_TILES = 9           # 3x3 grid: 9 tile buttons + cash out below
MINES_COUNT = 3           # fixed mine count — players do not choose it
MINES_MAX_PAYOUT = 9_000_000  # just above a max-bet full clear (300,000 x 29.93), so the table always pays true
# Payout multiplier by safe picks, set by Grimm (2026-12-05). Index = picks;
# 0 picks is a plain refund. Deliberately flatter than fair odds — his table.
MINES_MULTIPLIERS = [1.0, 1.43, 2.00, 2.99, 4.99, 9.98, 29.93]


class MinesView(discord.ui.View):
    def __init__(self, cog: "Gambling", interaction: discord.Interaction, bet: int, mines_count: int):
        super().__init__(timeout=180)
        self.cog = cog
        self.guild_id = interaction.guild_id
        self.user_id = interaction.user.id
        self.bet = bet
        self.mines_count = mines_count
        # Mine placement uses the OS CSPRNG (secrets.SystemRandom): no seed,
        # no pattern, nothing to predict or reproduce.
        self.mines = set(secrets.SystemRandom().sample(range(MINES_TILES), mines_count))
        self.revealed: set[int] = set()
        self.settled = False
        self.message: discord.Message | None = None
        self.tile_buttons: list[discord.ui.Button] = []
        for i in range(MINES_TILES):
            btn = discord.ui.Button(style=discord.ButtonStyle.secondary, emoji="⬜",
                                    row=i // 3, custom_id=f"mine_tile_{i}")
            btn.callback = self._make_tile_callback(i)
            self.tile_buttons.append(btn)
            self.add_item(btn)
        self.cashout_button = discord.ui.Button(label="✖ Cancel — refund bet",
                                                style=discord.ButtonStyle.danger, row=3)
        self.cashout_button.callback = self._cashout
        self.add_item(self.cashout_button)

    async def interaction_check(self, interaction: discord.Interaction) -> bool:
        if interaction.user.id != self.user_id:
            await interaction.response.send_message(
                embed=ui.result("This isn't your board — start your own with /mine.", refused=True),
                ephemeral=True)
            return False
        return True

    def _current_payout(self) -> int:
        mult = MINES_MULTIPLIERS[len(self.revealed)]
        return min(int(self.bet * mult), MINES_MAX_PAYOUT)

    def board_text(self, result: str = "") -> str:
        picks = len(self.revealed)
        mult = MINES_MULTIPLIERS[picks]
        text = (f"💣 **Mines** — bet **{self.bet:,}** {CODE} · **{self.mines_count}** mines hidden in {MINES_TILES} tiles\n"
                f"Tiles found: **{picks}** · Multiplier: **{mult:.2f}×** · Cash out now: **{self._current_payout():,}** {CODE}")
        if picks < MINES_TILES - self.mines_count:
            nxt = MINES_MULTIPLIERS[picks + 1]
            text += f"\nNext safe tile: **{nxt:.2f}×** → **{min(int(self.bet * nxt), MINES_MAX_PAYOUT):,}** {CODE}"
        return text + (f"\n\n{result}" if result else "")

    def _refresh_cashout(self):
        if self.revealed:
            self.cashout_button.label = f"💰 Cash Out — {self._current_payout():,} {CODE}"
            self.cashout_button.style = discord.ButtonStyle.success

    def _make_tile_callback(self, idx: int):
        async def cb(interaction: discord.Interaction):
            if self.settled or idx in self.revealed:
                return
            if idx in self.mines:
                await self._finish(interaction, f"💣 **BOOM!** That tile was a mine. You lost **{self.bet:,}** {CODE}.", 0, hit=idx)
                return
            self.revealed.add(idx)
            btn = self.tile_buttons[idx]
            btn.emoji = "💎"
            btn.style = discord.ButtonStyle.success
            btn.disabled = True
            if len(self.revealed) == MINES_TILES - self.mines_count:
                payout = self._current_payout()
                mult = MINES_MULTIPLIERS[len(self.revealed)]
                await self._finish(interaction,
                                   f"🎉 **FULL CLEAR!** Every safe tile found at **{mult:.2f}×** — you won **{payout:,}** {CODE}!",
                                   payout)
            else:
                self._refresh_cashout()
                await interaction.response.edit_message(content=self.board_text(), view=self)
        return cb

    async def _cashout(self, interaction: discord.Interaction):
        if self.settled:
            return
        if not self.revealed:
            await self._finish(interaction, "Cancelled — bet refunded.", self.bet)
        else:
            payout = self._current_payout()
            mult = MINES_MULTIPLIERS[len(self.revealed)]
            await self._finish(interaction,
                               f"💰 Cashed out at **{mult:.2f}×** — you won **{payout:,}** {CODE}!",
                               payout)

    async def _finish(self, interaction: discord.Interaction | None, result: str, payout: int, hit: int | None = None):
        if self.settled:
            return
        self.settled = True
        for i, btn in enumerate(self.tile_buttons):
            btn.disabled = True
            if i in self.mines:
                btn.emoji = "💣"
                btn.style = discord.ButtonStyle.danger if i == hit else discord.ButtonStyle.secondary
            elif i not in self.revealed:
                btn.emoji = "💎"
                btn.style = discord.ButtonStyle.secondary
        self.cashout_button.disabled = True
        self.stop()
        fake = type("I", (), {"guild_id": self.guild_id, "user": type("U", (), {"id": self.user_id})()})()
        self.cog._payout(fake, payout)
        suffix = self.cog._settle(fake, self.bet, payout)
        text = self.board_text(result=result)
        rewards = ui.result(suffix, title="🎉 Rewards earned") if suffix.strip() else None
        try:
            if interaction is not None:
                await interaction.response.edit_message(content=text, embed=rewards, view=self)
            elif self.message is not None:
                await self.message.edit(content=text, embed=rewards, view=self)
        except discord.HTTPException:
            pass

    async def on_timeout(self):
        if self.settled:
            return
        if not self.revealed:
            await self._finish(None, "⏰ Timed out — bet refunded.", self.bet)
        else:
            payout = self._current_payout()
            mult = MINES_MULTIPLIERS[len(self.revealed)]
            await self._finish(None,
                               f"⏰ Timed out — auto cash out at **{mult:.2f}×** for **{payout:,}** {CODE}.",
                               payout)


async def setup(bot: commands.Bot):
    await bot.add_cog(Gambling(bot))
