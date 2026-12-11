"""Prefix commands: "ahc cf 200" typed in chat runs a coinflip — no
slash menu (Theo's request, 2026-12-05). They sit ALONGSIDE the slash
commands and call the same shared helpers on the owning cogs, so every
number, cooldown and payout stays single-sourced. Parsing lives in
core/prefix.py. Every member-facing command has a prefix form; the
staff-only admin commands stay slash-only.

Rules of the layer:
- Guild messages only, bots ignored. Bare "ahc" and unknown commands
  get NO reply — the layer never spams chat.
- Bad arguments get one short error reply, in the slash style.
- A command whose phase is switched off stays silent: dispatch checks
  the target cog is actually loaded.
- Prefix invocations earn no chat XP (the levels cog skips them).
"""
import asyncio
from pathlib import Path

import discord
from discord.ext import commands

from core import db, items, loot, ui
from core.settings import cfg_for, games_channel_block, gate_channel_id, log_gate_bounce
from core.config import CONFIG
from core.prefix import canonical, parse
from cogs.catalogue import CatalogueView, parse_query
from cogs.gambling import (dice_frames, highlow_frames, roulette_frames,
                           roulette_label, slots_frames)
from cogs.minigames import QUIZ_TIERS, DifficultyView, QuizView, quiz_pick_embed
from cogs.rpg import RecruitView, ShopView
from cogs.shop import CATEGORIES
from cogs.trading import parse_trade_spec

CODE = CONFIG["currency_code"]
ASSETS = Path(__file__).resolve().parent.parent / "assets"

SIDES = {"heads": "heads", "h": "heads", "tails": "tails", "t": "tails"}
ROULETTE_PICKS = {"red", "black", "even", "odd"}
HL_GUESSES = {"higher": "higher", "high": "higher", "lower": "lower", "low": "lower"}
LB_WORDS = {"richest": "richest", "rich": "richest", "level": "level", "levels": "level",
            "earned": "total_earned", "earnings": "total_earned", "active": "msg_count",
            "messages": "msg_count", "won": "total_won", "winners": "total_won",
            "rep": "rep", "reputation": "rep"}


def parse_bet(args: list[str], usage: str) -> tuple[int | None, str | None]:
    """(bet, error) — exactly one of them is None."""
    if not args:
        return None, f"Give a bet amount — {usage}"
    try:
        return int(args[0]), None
    except ValueError:
        return None, f"That bet isn't a number — {usage}"


def parse_amount(args: list[str], usage: str) -> tuple[int | None, str | None]:
    """(amount, error) — the first plain-integer token in args, skipping
    mention tokens, for pay / deposit / withdraw."""
    for tok in args:
        if tok.startswith("<@"):
            continue
        try:
            return int(tok), None
        except ValueError:
            continue
    return None, f"Give an amount — {usage}"


# The gambling suite's canonical prefix names — the games-channel
# gate in dispatch applies to exactly these (see core/settings).
GAMBLING_PREFIX = {"cf", "slots", "dice", "hl", "bj", "roulette", "mine"}


class Prefix(commands.Cog):
    def __init__(self, bot: commands.Bot):
        self.bot = bot

    async def _error(self, message: discord.Message, text: str):
        await message.reply(embed=ui.result(text, refused=True), mention_author=False)

    async def _result(self, message: discord.Message, text: str, refused: bool = False,
                      title: str | None = None):
        await message.reply(embed=ui.result(text, refused, title), mention_author=False)

    @commands.Cog.listener()
    async def on_message(self, message: discord.Message):
        if message.author.bot or message.guild is None:
            return
        parsed = parse(message.content)
        if parsed is None:
            return
        word, args = parsed
        name = canonical(word)
        if name is None:
            return  # unknown command: silence, never spam
        if name in GAMBLING_PREFIX:
            block = games_channel_block(message.guild.id, gate_channel_id(message.channel))
            if block is not None:
                return await self._error(
                    message, f"The tables live in <#{block}> — gambling "
                             "commands run there.")
        await getattr(self, f"cmd_{name}")(message, args)

    # ---- gambling (phase 3) ----

    async def cmd_cf(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc cf <bet> [heads|tails]`")
        if err:
            return await self._error(message, err)
        side = "heads"
        if len(args) > 1:
            side = SIDES.get(args[1].lower())
            if side is None:
                return await self._error(message, "Pick a side: `heads` or `tails` — `ahc cf 200 tails`.")
        err, bet, result, text = gambling.flip_coin(message.guild.id, message.author.id, side, bet)
        if err:
            return await self._error(message, err)
        flip_embed = ui.embed(
            title="🪙 Flipping...",
            description=f"{message.author.mention} called **{side}** for **{bet:,}** {CODE}...")
        flip_file = discord.File(ASSETS / "coin_flip.gif", filename="coin_flip.gif")
        flip_embed.set_image(url="attachment://coin_flip.gif")
        sent = await message.reply(embed=flip_embed, file=flip_file, mention_author=False)
        await asyncio.sleep(1.4)
        result_embed = ui.result(text, title="🪙 Coinflip")
        result_file = discord.File(ASSETS / f"coin_{result}.png", filename=f"coin_{result}.png")
        result_embed.set_image(url=f"attachment://coin_{result}.png")
        await sent.edit(embed=result_embed, attachments=[result_file])

    async def cmd_bj(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc bj <bet>`")
        if err:
            return await self._error(message, err)
        err, bet, view, text = gambling.start_blackjack(message.guild.id, message.author.id, bet)
        if err:
            return await self._error(message, err)
        if text is not None:
            return await self._result(message, text, title="🃏 Blackjack")
        sent = await message.reply(
            embed=ui.embed(title="🃏 Blackjack", description="Shuffling the deck..."),
            mention_author=False)
        await asyncio.sleep(0.7)
        await sent.edit(embed=ui.embed(title="🃏 Blackjack", description="Dealing..."))
        await asyncio.sleep(0.7)
        await sent.edit(content=view.table_text(reveal=False), embed=None, view=view)
        view.message = sent

    async def cmd_roulette(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        usage = "`ahc roulette <bet> <red|black|even|odd|0-36>`"
        bet, err = parse_bet(args, usage)
        if err:
            return await self._error(message, err)
        if len(args) < 2:
            return await self._error(message, f"What are you betting on? {usage}")
        raw = args[1].lower()
        number = None
        if raw in ROULETTE_PICKS:
            pick = raw
        elif raw == "number" and len(args) > 2 and args[2].lstrip("-").isdigit():
            pick, number = "number", int(args[2])
        elif raw.lstrip("-").isdigit():
            pick, number = "number", int(raw)
        else:
            return await self._error(message, "Pick red, black, even, odd, or a number 0–36 — `ahc roulette 200 red`.")
        err, bet, spin, text = gambling.spin_roulette(message.guild.id, message.author.id, bet, pick, number)
        if err:
            return await self._error(message, err)
        frames = roulette_frames(spin)
        sent = await message.reply(
            embed=ui.embed(title="🎡 Spinning...", description=roulette_label(frames[0])),
            mention_author=False)
        for i, n in enumerate(frames[1:], start=1):
            await asyncio.sleep(0.13 + i * 0.06)
            await sent.edit(embed=ui.embed(title="🎡 Spinning...", description=roulette_label(n)))
        await asyncio.sleep(0.25)
        await sent.edit(embed=ui.result(text, title="🎡 Roulette"))

    async def cmd_slots(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc slots <bet>`")
        if err:
            return await self._error(message, err)
        err, bet, reels, text = gambling.play_slots(message.guild.id, message.author.id, bet)
        if err:
            return await self._error(message, err)
        frames = slots_frames(reels)
        sent = await message.reply(
            embed=ui.embed(title="🎰 Spinning...", description=f"**{frames[0]}**"),
            mention_author=False)
        for frame in frames[1:]:
            await asyncio.sleep(0.35)
            await sent.edit(embed=ui.embed(title="🎰 Spinning...", description=f"**{frame}**"))
        await asyncio.sleep(0.25)
        await sent.edit(embed=ui.result(text, title="🎰 Slots"))

    async def cmd_dice(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc dice <bet>`")
        if err:
            return await self._error(message, err)
        err, bet, rolls, text = gambling.play_dice(message.guild.id, message.author.id, bet)
        if err:
            return await self._error(message, err)
        frames = dice_frames(*rolls)
        sent = await message.reply(
            embed=ui.embed(title="🎲 Rolling...", description=f"**{frames[0]}**"),
            mention_author=False)
        for frame in frames[1:]:
            await asyncio.sleep(0.28)
            await sent.edit(embed=ui.embed(title="🎲 Rolling...", description=f"**{frame}**"))
        await asyncio.sleep(0.25)
        await sent.edit(embed=ui.result(text, title="🎲 Dice"))

    async def cmd_hl(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        usage = "`ahc hl <bet> <higher|lower>`"
        guess, bet = None, None
        for tok in args:
            low = tok.lower()
            if low in HL_GUESSES and guess is None:
                guess = HL_GUESSES[low]
            elif bet is None:
                try:
                    bet = int(tok)
                except ValueError:
                    pass
        if bet is None:
            return await self._error(message, f"Give a bet amount — {usage}")
        if guess is None:
            return await self._error(message, f"Higher or lower? {usage}")
        err, bet, numbers, text = gambling.play_highlow(message.guild.id, message.author.id, guess, bet)
        if err:
            return await self._error(message, err)
        frames = highlow_frames(*numbers)
        sent = await message.reply(
            embed=ui.embed(title="🔢 Drawing...", description=frames[0]),
            mention_author=False)
        for frame in frames[1:]:
            await asyncio.sleep(0.3)
            await sent.edit(embed=ui.embed(title="🔢 Drawing...", description=frame))
        await asyncio.sleep(0.25)
        await sent.edit(embed=ui.result(text, title="🔢 High or Low"))

    async def cmd_mine(self, message: discord.Message, args: list[str]):
        gambling = self.bot.get_cog("Gambling")
        if gambling is None:
            return
        bet, err = parse_bet(args, "`ahc mine <bet>`")
        if err:
            return await self._error(message, err)
        err, bet, view = gambling.start_mines(message.guild.id, message.author.id, bet)
        if err:
            return await self._error(message, err)
        sent = await message.reply(
            embed=ui.embed(title="💣 Mines", description="Placing the mines..."),
            mention_author=False)
        await asyncio.sleep(0.9)
        await sent.edit(content=view.board_text(), embed=None, view=view)
        view.message = sent

    # ---- economy (phase 1) ----

    async def cmd_bal(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        await message.reply(embed=economy.balance_embed(message.guild.id, target), mention_author=False)

    async def cmd_daily(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, refused = economy.claim_daily(message.guild.id, message.author.id)
        await self._result(message, text, refused, "📅 Daily reward")

    async def cmd_weekly(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, refused = economy.claim_weekly(message.guild.id, message.author.id)
        await self._result(message, text, refused, "📅 Weekly reward")

    async def cmd_work(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        text, refused = economy.do_work(message.guild.id, message.author.id)
        await self._result(message, text, refused, "💼 Work")

    async def cmd_pay(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        if not message.mentions:
            return await self._error(message, "Who are you paying? `ahc pay @member 200`.")
        amount, err = parse_amount(args, "`ahc pay @member 200`")
        if err:
            return await self._error(message, err)
        target = message.mentions[0]
        text, refused = economy.do_pay(message.guild.id, message.author, target, amount)
        if refused:
            return await self._error(message, text)
        await message.reply(content=target.mention,
                            embed=economy.payment_embed(message.author, target, amount),
                            mention_author=False)

    async def cmd_deposit(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        amount, err = parse_amount(args, "`ahc deposit 200`")
        if err:
            return await self._error(message, err)
        text, refused = economy.do_deposit(message.guild.id, message.author.id, amount)
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="🏦 Deposit")

    async def cmd_withdraw(self, message: discord.Message, args: list[str]):
        economy = self.bot.get_cog("Economy")
        if economy is None:
            return
        amount, err = parse_amount(args, "`ahc withdraw 200`")
        if err:
            return await self._error(message, err)
        text, refused = economy.do_withdraw(message.guild.id, message.author.id, amount)
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="🏦 Withdraw")

    async def cmd_rank(self, message: discord.Message, args: list[str]):
        levels = self.bot.get_cog("Levels")
        if levels is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        embed, file = await levels.rank_payload(message.guild.id, target)
        await message.reply(embed=embed, file=file, mention_author=False)

    # ---- TEMPORARY TEST TOOL — delete with the levels test hook ----
    async def cmd_testlevel(self, message: discord.Message, args: list[str]):
        levels = self.bot.get_cog("Levels")
        if levels is None:
            return
        if not await self._test_owner(message.author):
            return  # silent for everyone else, like an unknown command
        await levels.fire_test_level_up(message)

    async def _test_owner(self, user) -> bool:
        """Same gate as the RPG test tools: the configured test owner
        (by user id OR by username), or the bot's application owner."""
        rpg_cfg = CONFIG.get("rpg", {})
        owner_id = rpg_cfg.get("test_owner_id") or CONFIG.get("test_owner_id") or 0
        if owner_id and user.id == owner_id:
            return True
        owner_name = (rpg_cfg.get("test_owner_username")
                      or CONFIG.get("test_owner_username") or "").strip().lower()
        if owner_name and user.name.lower() == owner_name:
            return True
        try:
            return await self.bot.is_owner(user)
        except Exception:
            return False

    # ---- gathering + inventory (phase 4) ----

    async def cmd_fish(self, message: discord.Message, args: list[str]):
        fishing = self.bot.get_cog("Fishing")
        if fishing is None:
            return
        text, cooling = fishing.do_fish(message.guild.id, message.author.id)
        await self._result(message, text, cooling, "🎣 Fishing")

    async def cmd_mining(self, message: discord.Message, args: list[str]):
        mining = self.bot.get_cog("Mining")
        if mining is None:
            return
        text, cooling = mining.do_mining(message.guild.id, message.author.id)
        await self._result(message, text, cooling, "⛏️ Mining")

    async def cmd_inv(self, message: discord.Message, args: list[str]):
        inventory = self.bot.get_cog("Inventory")
        if inventory is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        await message.reply(embed=inventory.inventory_embed(message.guild.id, target), mention_author=False)

    async def cmd_sell(self, message: discord.Message, args: list[str]):
        inventory = self.bot.get_cog("Inventory")
        if inventory is None:
            return
        usage = "`ahc sell <item> [amount]` — see `ahc inv` for your pack"
        if not args:
            return await self._error(message, f"What are you selling? {usage}")
        item_id = args[0].lower()
        if item_id not in loot.catalog():
            return await self._error(message, f"No item called `{item_id}` — {usage}")
        quantity = 1
        if len(args) > 1:
            raw = args[1].lower().lstrip("x")
            if not raw.isdigit():
                return await self._error(message, f"That amount isn't a number — {usage}")
            quantity = int(raw)
        text, refused = inventory.sell_item(message.guild.id, message.author.id, item_id, quantity)
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="💰 Sold")

    async def cmd_sellall(self, message: discord.Message, args: list[str]):
        inventory = self.bot.get_cog("Inventory")
        if inventory is None:
            return
        text, refused = inventory.sell_everything(message.guild.id, message.author.id)
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="💰 Sold everything")

    async def cmd_trade(self, message: discord.Message, args: list[str]):
        trading = self.bot.get_cog("Trading")
        if trading is None:
            return
        usage = ("`ahc trade @member <your side> for <their side>` — "
                 "e.g. `ahc trade @member moonfish x2, 500 ahc for coal x5`")
        if not message.mentions:
            return await self._error(message, f"Who are you trading with? {usage}")
        target = message.mentions[0]
        spec_text = " ".join(tok for tok in args if not tok.startswith("<@"))
        spec = parse_trade_spec(spec_text)
        if spec is None:
            return await self._error(message, f"I can't read that trade — {usage}")
        offer, request = spec
        err, view = trading.make_offer(message.guild.id, message.author, target,
                                       offer["ahc"], request["ahc"], offer["items"], request["items"])
        if err:
            return await self._error(message, err)
        sent = await message.reply(content=target.mention, embed=view.embed(), view=view,
                                   mention_author=False)
        view.message = sent

    # ---- minigames (phase 3) ----

    async def cmd_quiz(self, message: discord.Message, args: list[str]):
        games = self.bot.get_cog("Minigames")
        if games is None:
            return
        tier = args[0].lower() if args and args[0].lower() in QUIZ_TIERS else None
        err, view = games.start_quiz(message.guild.id, message.author, tier)
        if err:
            return await self._error(message, err)
        if isinstance(view, DifficultyView):
            sent = await message.reply(embed=quiz_pick_embed(games.tiers_for(message.guild.id)),
                                       view=view, mention_author=False)
        else:
            sent = await message.reply(embed=view.embed(), view=view, mention_author=False)
        view.message = sent
        if isinstance(view, QuizView):
            view.start_timer()

    async def cmd_riddle(self, message: discord.Message, args: list[str]):
        games = self.bot.get_cog("Minigames")
        if games is None:
            return
        err, view = games.start_riddle(message.guild.id, message.author)
        if err:
            return await self._error(message, err)
        sent = await message.reply(embed=view.embed(), view=view, mention_author=False)
        view.message = sent
        view.start_timer()

    async def cmd_reaction(self, message: discord.Message, args: list[str]):
        games = self.bot.get_cog("Minigames")
        if games is None:
            return
        err, view = games.start_reaction(message.guild.id, message.author)
        if err:
            return await self._error(message, err)
        sent = await message.reply("🎯 **Reaction test** — click the button the instant it turns green...",
                                   view=view, mention_author=False)
        view.message = sent
        view.start()

    async def cmd_ttt(self, message: discord.Message, args: list[str]):
        games = self.bot.get_cog("Minigames")
        if games is None:
            return
        if not message.mentions:
            return await self._error(message, "Challenge someone — `ahc ttt @member`.")
        opponent = message.mentions[0]
        err, view = games.challenge_tictactoe(message.guild.id, message.author, opponent)
        if err:
            return await self._error(message, err)
        sent = await message.reply(
            f"🎮 {message.author.mention} challenges {opponent.mention} to **tic-tac-toe**! "
            f"Winner takes **{games.ttt_prize(message.guild.id):,}** {CODE}.", view=view, mention_author=False)
        view.message = sent

    # ---- info & social (phases 2 + 3) ----

    async def cmd_profile(self, message: discord.Message, args: list[str]):
        profile = self.bot.get_cog("Profile")
        if profile is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        embed, file = await profile.profile_payload(message.guild, target)
        await message.reply(embed=embed, file=file, mention_author=False)

    async def cmd_rep(self, message: discord.Message, args: list[str]):
        profile = self.bot.get_cog("Profile")
        if profile is None:
            return
        if not message.mentions:
            return await self._error(message, "Who gets the rep? `ahc rep @member`.")
        text, refused = profile.give_rep(message.guild.id, message.author, message.mentions[0])
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="⭐ Reputation")

    async def cmd_lb(self, message: discord.Message, args: list[str]):
        board = self.bot.get_cog("Leaderboard")
        if board is None:
            return
        value = LB_WORDS.get(args[0].lower()) if args else "richest"
        if value is None:
            return await self._error(message, "Boards: `richest`, `level`, `earned`, `active`, `won`, `rep` — e.g. `ahc lb level`.")
        await message.reply(embed=board.leaderboard_embed(message.guild.id, value, guild=message.guild),
                            mention_author=False)

    async def cmd_missions(self, message: discord.Message, args: list[str]):
        missions = self.bot.get_cog("Missions")
        if missions is None:
            return
        await message.reply(embed=missions.missions_embed(message.guild.id, message.author.id), mention_author=False)

    async def cmd_ach(self, message: discord.Message, args: list[str]):
        achievements = self.bot.get_cog("Achievements")
        if achievements is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        embed = achievements.achievements_embed(message.guild.id, target, message.author.id)
        await message.reply(embed=embed, mention_author=False)

    async def cmd_colors(self, message: discord.Message, args: list[str]):
        help_cog = self.bot.get_cog("Help")
        if help_cog is None:
            return
        await message.reply(embed=help_cog.colors_embed(), mention_author=False)

    async def cmd_help(self, message: discord.Message, args: list[str]):
        help_cog = self.bot.get_cog("Help")
        if help_cog is None:
            return
        await message.reply(embed=help_cog.help_embed(), mention_author=False)

    # ---- shop (phase 2) ----

    async def cmd_shop(self, message: discord.Message, args: list[str]):
        shop = self.bot.get_cog("Shop")
        if shop is None:
            return
        category = None
        if args:
            wanted = " ".join(args).lower()
            category = next((c for c in CATEGORIES if c.lower() == wanted), None)
            if category is None:
                return await self._error(message, "Categories: " + ", ".join(f"`{c}`" for c in CATEGORIES)
                                         + " — plain `ahc shop` shows them all.")
        book = shop.shop_book(message.guild.id, category, message.author.id)
        await message.reply(embed=book.embed(), view=book, mention_author=False)

    async def cmd_buy(self, message: discord.Message, args: list[str]):
        shop = self.bot.get_cog("Shop")
        if shop is None:
            return
        if not args:
            return await self._error(message, "Buy what? `ahc buy <item>` — see `ahc catalogue`.")
        # Resolution goes through the item registry (the same list
        # /catalogue shows): the item may be a catalogue number, an id
        # or a name — names take several words, so the LONGEST leading
        # run of words that resolves to one item is the item, and the
        # rest of the line is its details.
        entry, details, matches = None, None, []
        for k in range(len(args), 0, -1):
            found, found_matches = items.resolve(" ".join(args[:k]), message.guild.id)
            if found is not None:
                entry, details = found, (" ".join(args[k:]) or None)
                break
            if k == len(args):
                matches = found_matches
        if entry is None:
            if matches:
                return await self._error(message, items.ambiguous_text(" ".join(args), matches))
            return await self._error(message, f"No item matches `{' '.join(args)}` — "
                                              f"browse `ahc catalogue` for names, ids and #numbers.")
        item_id = entry["id"]
        text, refused, view = await shop.purchase(message.guild, message.author, item_id, details)
        if view is not None:
            # The role self-claim picker is an ephemeral select menu —
            # a plain chat message has no private surface for it, and the
            # listed roles are the buyer's own. Nothing was charged.
            return await self._error(message,
                                     f"That step needs the role picker, which only works with the slash command — "
                                     f"run `/buy {item_id}` once to claim your role. Nothing was charged.")
        if refused:
            return await self._error(message, text)
        await self._result(message, text, title="🛒 Purchase")

    async def cmd_catalogue(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Catalogue")
        if cog is None:
            return
        category, search = parse_query(args)
        entries = items.search(search, category, message.guild.id)
        if not entries:
            return await self._error(message, "No items match that — try `ahc catalogue` on its own.")
        view = CatalogueView(entries, message.author.id, cog.heading_for(category, search))
        await message.reply(embed=view.embed(), view=view, mention_author=False)

    # ---- phase 5: marriage & family ----

    async def cmd_marryrequest(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention your partner: `ahc marryrequest @partner`")
        partner = message.mentions[0]
        # No ring picking on this surface either: the proposal sends
        # the default pick (bought first, then oldest), whatever other
        # words ride along in the line.
        text, refused = await cog.file_marry_request(message.guild, message.author, partner)
        if refused:
            return await self._error(message, text)
        embed = cog.marry_request_embed(message.guild.id, message.author, partner, text, refused)
        await message.reply(embed=embed, mention_author=False)

    async def cmd_havechild(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention the child: `ahc havechild @member`")
        refusal = await cog.begin_havechild(message.channel, message.author, message.mentions[0])
        if refusal:
            return await self._error(message, refusal)

    async def cmd_adopt(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention who to adopt: `ahc adopt @member`")
        refusal = await cog.begin_adopt(message.channel, message.author, message.mentions[0])
        if refusal:
            return await self._error(message, refusal)

    async def cmd_disown(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention your child: `ahc disown @member`")
        child = message.mentions[0]
        text, refused = cog.do_disown(message.guild.id, message.author, child)
        if refused:
            return await self._error(message, text)
        embed = ui.embed(title="✂️ Disowned", description=text)
        await message.reply(content=child.mention, embed=embed, mention_author=False)

    async def cmd_sibling(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention who to ask: `ahc sibling @member brother`")
        relation = next((a.lower() for a in args if a.lower() in ("brother", "sister")), None)
        if relation is None:
            return await self._error(message, "Say which: `ahc sibling @member brother` (or `sister`)")
        refusal = await cog.begin_sibling(message.channel, message.author, message.mentions[0], relation)
        if refusal:
            return await self._error(message, refusal)

    async def cmd_disownsibling(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        if not message.mentions:
            return await self._error(message, "Mention your sibling: `ahc disownsibling @member`")
        other = message.mentions[0]
        text, refused = cog.do_disown_sibling(message.guild.id, message.author, other)
        if refused:
            return await self._error(message, text)
        embed = ui.embed(title="✂️ Sibling disowned", description=text)
        await message.reply(content=other.mention, embed=embed, mention_author=False)

    async def cmd_divorcerequest(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        text, refused = await cog.file_divorce_request(message.guild, message.author)
        if refused:
            return await self._error(message, text)
        embed = cog.divorce_request_embed(message.guild, message.author, text, refused)
        await message.reply(embed=embed, mention_author=False)

    async def cmd_mergebank(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        refusal = await cog.begin_mergebank(message.channel, message.author)
        if refusal:
            return await self._error(message, refusal)

    # ---- RPG (phase 6) ----

    async def cmd_rpg(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("RPG")
        if cog is None:
            return
        # The RPG channel gate (Amendment J) binds the prefix mirror
        # exactly as it binds the slash group.
        rpg_channel_id = cfg_for(message.guild.id).get("rpg_channel_id")
        if rpg_channel_id and gate_channel_id(message.channel) != rpg_channel_id:
            log_gate_bounce("rpg", message.guild.id,
                            gate_channel_id(message.channel), rpg_channel_id)
            return await self._error(
                message, f"The guild's adventure runs in <#{rpg_channel_id}> — "
                         "your quests, party and gear wait for you there.")
        await cog._ensure_adventurer(message.guild, message.author)
        usage = ("`ahc rpg <profile|characters|party|recruit|quest <rank>|boss [id]|shop|titles|lb>` "
                 "— e.g. `ahc rpg quest e`")
        sub = args[0].lower() if args else "profile"
        rest = args[1:]
        guild_id, author = message.guild.id, message.author
        if sub == "profile":
            embeds, refused = cog.profile_embeds(guild_id, author)
            return await message.reply(embeds=embeds,
                                       files=cog.profile_files(guild_id, author.id),
                                       mention_author=False)
        if sub == "characters":
            embed, refused = cog.characters_embed(guild_id, author)
            return await message.reply(embed=embed, mention_author=False)
        if sub == "party":
            embed, refused = cog.party_embed(guild_id, author)
            return await message.reply(embed=embed, mention_author=False)
        if sub == "recruit":
            embed, refused = cog.do_recruit(guild_id, author)
            if refused:
                return await message.reply(embed=embed, mention_author=False)
            return await message.reply(embed=embed, view=RecruitView(cog, author.id),
                                       mention_author=False)
        if sub == "quest":
            if not rest or rest[0].upper() not in ("E", "D", "C", "B", "A", "S"):
                return await self._error(message, f"Give a quest rank E to S — {usage}")
            embed, refused = cog.do_quest(guild_id, author, rest[0].upper())
            return await message.reply(embed=embed, mention_author=False)
        if sub == "boss":
            if not rest:
                embed, refused = cog.boss_list_embed(guild_id, author)
                return await message.reply(embed=embed, mention_author=False)
            token = rest[0].lower()
            rank_map = {"e": "boss_e", "d": "boss_d", "c": "boss_c",
                        "b": "boss_b", "a": "boss_a", "s": "boss_s"}
            boss_id = rank_map.get(token, token)
            embed, refused = await cog.do_boss(guild_id, message.guild, author, boss_id)
            return await message.reply(embed=embed, mention_author=False)
        if sub == "shop":
            if db.rpg_main_character(guild_id, author.id) is None:
                return await self._error(message, "Start your adventure first with /rpg start.")
            embed = cog.shop_embed(guild_id, author.id)
            return await message.reply(embed=embed, view=ShopView(cog, guild_id, author.id),
                                       files=cog.shop_files(), mention_author=False)
        if sub == "titles":
            embed, refused = cog.titles_embed(guild_id, author)
            return await message.reply(embed=embed, mention_author=False)
        if sub == "lb":
            return await message.reply(embed=cog.leaderboard_embed(guild_id, guild=message.guild),
                                       mention_author=False)
        return await self._error(message, f"I don't know that RPG command — {usage}")

    async def cmd_familytree(self, message: discord.Message, args: list[str]):
        cog = self.bot.get_cog("Marriage")
        if cog is None:
            return
        target = message.mentions[0] if message.mentions else message.author
        embed, file = await cog.tree_payload(message.guild, target)
        await message.reply(embed=embed, file=file, mention_author=False)


# ---- phase 5: interact prefix commands, generated from the config ----
# One cmd_<action> per interact action, all funnelling into the Interact
# cog's engine — dispatch is getattr-based, so setattr is enough.

def _make_interact_cmd(action: str):
    async def cmd(self, message: discord.Message, args: list[str], _action=action):
        cog = self.bot.get_cog("Interact")
        if cog is None:
            return
        target = message.mentions[0] if message.mentions else None
        embed, error = await cog.do_interact(message.guild.id, message.author, target, _action)
        if error is not None:
            return await self._error(message, error)
        await message.reply(embed=embed, mention_author=False)
    return cmd


for _action in CONFIG["interact"]["actions"]:
    setattr(Prefix, f"cmd_{_action}", _make_interact_cmd(_action))


async def setup(bot: commands.Bot):
    await bot.add_cog(Prefix(bot))
