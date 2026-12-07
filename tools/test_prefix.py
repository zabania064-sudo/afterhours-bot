"""Prefix command assertion harness: parser, bet args, coinflip and
balance end to end, plus the shared helpers the layer dispatches to.

Standalone:  .venv/bin/python tools/test_prefix.py   (needs discord.py,
unlike the Phase 4 harness). Uses a throwaway SQLite DB in a temp dir —
never the production data/. Exits non-zero on the first failed check.
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import family, loot, ui  # noqa: E402
from core import items as registry  # noqa: E402
from core.config import CONFIG  # noqa: E402
from core.prefix import canonical, is_command, parse  # noqa: E402
from core.progress import mission_suffix, unlock_suffix  # noqa: E402
from core.settings import items_for  # noqa: E402
from cogs.prefix import Prefix, parse_amount, parse_bet  # noqa: E402
from cogs.gambling import (Gambling, dice_frames, highlow_frames,  # noqa: E402
                           roulette_frames, roulette_label, slots_frames)
from cogs.economy import Economy  # noqa: E402
from cogs.fishing import Fishing  # noqa: E402
from cogs.mining import Mining  # noqa: E402
from cogs.inventory import Inventory  # noqa: E402
from cogs.trading import Trading, parse_side, parse_trade_spec  # noqa: E402
from cogs.minigames import QUIZ_BANK, QUIZ_TIERS, ChallengeView, DifficultyView, Minigames, QuizView, ReactionView, RiddleView, quiz_pick_embed  # noqa: E402
from cogs.profile import Profile  # noqa: E402
from cogs.leaderboard import Leaderboard  # noqa: E402
from cogs.missions import Missions  # noqa: E402
from cogs.achievements import Achievements  # noqa: E402
from cogs.levels import Levels, level_up_embed, xp_for_next  # noqa: E402
from cogs.help import Help  # noqa: E402
from cogs.shop import CATEGORIES, Shop, _item_suggestions  # noqa: E402
from cogs.catalogue import CatalogueView, parse_query  # noqa: E402

G = 111
PASS = []
MAX_BET = CONFIG["gambling"]["max_bet"]
MIN_BET = CONFIG["gambling"]["min_bet"]


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def wallet(user_id):
    return db.get_user(G, user_id)["wallet"]


def ledger(user_id):
    """(wallet, total_gambled, total_won, total_earned) snapshot. The
    game ledger (gambled/won) is exact; mission payouts ride in through
    total_earned, so wallet math is asserted as
    delta == -wager + won + earned instead of a bare number."""
    u = db.get_user(G, user_id)
    return u["wallet"], u["total_gambled"], u["total_won"], u["total_earned"]


def check_game_math(name, before, after, wager):
    bw, bg, bwon, bearn = before
    aw, ag, awon, aearn = after
    check(f"{name}: wager ledger exact", ag - bg == wager, f"{ag - bg} != {wager}")
    check(f"{name}: wallet delta reconciles",
          aw - bw == -wager + (awon - bwon) + (aearn - bearn),
          f"delta {aw - bw} != {-wager + (awon - bwon) + (aearn - bearn)}")


def member(uid, name="Tester", bot=False):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>", bot=bot,
                           display_avatar=SimpleNamespace(url="https://example.com/a.png"), roles=[])


FAKE_GUILD = SimpleNamespace(
    id=G,
    get_role=lambda role_id: None,
    get_channel=lambda channel_id: None,
    me=SimpleNamespace(top_role=SimpleNamespace(position=99)),
    roles=[],
)


def main():
    print("== parser ==")
    check("basic invocation parses", parse("ahc cf 200") == ("cf", ["200"]))
    check("case-insensitive prefix and command", parse("Ahc CF 200 Heads") == ("cf", ["200", "Heads"]))
    check("extra whitespace tolerated", parse("  ahc   roulette   200   red ") == ("roulette", ["200", "red"]))
    check("bare ahc is not an invocation", parse("ahc") is None)
    check("plain chat is not an invocation", parse("hello ahc cf 200") is None and parse("cf 200") is None)
    check("prefix must be its own word", parse("ahccf 200") is None)
    check("unknown command still parses", parse("ahc frobnicate 3") == ("frobnicate", ["3"]))
    check("canonical resolves aliases", canonical("coinflip") == "cf" and canonical("balance") == "bal"
          and canonical("inventory") == "inv" and canonical("blackjack") == "bj")
    check("canonical resolves the new set", canonical("slots") == "slots" and canonical("highlow") == "hl"
          and canonical("tictactoe") == "ttt" and canonical("leaderboard") == "lb"
          and canonical("achievements") == "ach" and canonical("dep") == "deposit"
          and canonical("wd") == "withdraw" and canonical("mine") == "mine" and canonical("mining") == "mining")
    check("unknown word has no canonical", canonical("frobnicate") is None)

    print("== xp-skip predicate (levels cog gate) ==")
    check("known commands are commands", is_command("ahc cf 200") and is_command("Ahc Bj 50")
          and is_command("ahc daily") and is_command("ahc inv"))
    check("unknown command is chat, not a command", not is_command("ahc frobnicate"))
    check("the full set counts as commands now", is_command("ahc slots 100") and is_command("ahc hl 100 higher")
          and is_command("ahc trade @x 5") and is_command("ahc buy night_vip") and is_command("ahc lb"))
    check("staff commands stay slash-only", not is_command("ahc settings") and not is_command("ahc setupranks")
          and not is_command("ahc give 100"))
    check("bare ahc earns its XP like any word", not is_command("ahc"))

    print("== level-up announcement card ==")
    fake_member = SimpleNamespace(
        display_name="Theo",
        display_avatar=SimpleNamespace(url="https://example.com/avatar.png"))
    xp11 = sum(xp_for_next(l) for l in range(11)) + 40
    card = level_up_embed(fake_member, 10, 11, 1100, "Lv 10 Night Walker", xp11)
    fields = {f.name: f.value for f in card.fields}
    check("level-up card is gold on a rank change and carries the avatar",
          card.color.value == 0xFFD700 and card.thumbnail.url == "https://example.com/avatar.png")
    check("level-up card names the climb, the bonus and the new rank",
          "Level 10" in card.description and "Level 11" in card.description
          and "1,100" in fields["Level-up bonus"] and "Night Walker" in fields["New rank"])
    check("level-up card shows the progress bar to the next level",
          "40 / 1,255 XP" in fields["Next: Level 12"] and "░" in fields["Next: Level 12"])
    plain = level_up_embed(fake_member, 11, 12, 1200, None,
                           sum(xp_for_next(l) for l in range(12)))
    check("level-up card without a rank change stays green, no rank field",
          plain.color.value != 0xFFD700 and "New rank" not in {f.name for f in plain.fields})

    print("== bet parsing ==")
    bet, err = parse_bet(["200"], "`ahc cf <bet>`")
    check("numeric bet parses", bet == 200 and err is None)
    bet, err = parse_bet([], "`ahc cf <bet>`")
    check("missing bet is an error", bet is None and err is not None and "bet" in err)
    bet, err = parse_bet(["lots"], "`ahc cf <bet>`")
    check("non-numeric bet is an error", bet is None and err is not None)

    print("== coinflip end to end ==")
    U = 3001
    db.add_wallet(G, U, 1000)
    before = ledger(U)
    err, eff_bet, result, text = Gambling(None).flip_coin(G, U, "heads", 200)
    check("flip runs clean", err is None and result in ("heads", "tails") and text)
    check("win pays double, loss pays nothing",
          db.get_user(G, U)["total_won"] == (400 if result == "heads" else 0))
    check_game_math("flip", before, ledger(U), 200)

    U = 3002
    db.add_wallet(G, U, 1000)
    err, _, _, _ = Gambling(None).flip_coin(G, U, "heads", MIN_BET - 1)
    check("below-min bet refused, wallet untouched", err is not None and wallet(U) == 1000)
    err, _, _, _ = Gambling(None).flip_coin(G, U, "heads", 2000)
    check("over-wallet bet refused, wallet untouched", err is not None and wallet(U) == 1000)

    U = 3003
    db.add_wallet(G, U, MAX_BET + 200_000)
    before = ledger(U)
    err, eff_bet, result, _ = Gambling(None).flip_coin(G, U, "tails", MAX_BET + 100_000)
    check("over-max bet clamps to max", err is None and eff_bet == MAX_BET, f"effective={eff_bet}")
    check_game_math("clamped flip", before, ledger(U), MAX_BET)

    print("== roulette helper ==")
    U = 3004
    db.add_wallet(G, U, 1000)
    before = ledger(U)
    err, eff_bet, spin, text = Gambling(None).spin_roulette(G, U, 100, "red")
    check("red spin settles", err is None and text)
    check_game_math("roulette", before, ledger(U), 100)
    err, _, _, _ = Gambling(None).spin_roulette(G, U, 100, "number", None)
    check("number bet without a number refused pre-bet", err is not None)
    err, _, _, _ = Gambling(None).spin_roulette(G, U, 100, "number", 40)
    check("out-of-range number refused pre-bet", err is not None)
    check("refusals never took a bet", db.get_user(G, U)["total_gambled"] == 100)

    print("== blackjack start ==")
    U = 3005
    db.add_wallet(G, U, 1000)
    err, eff_bet, view, text = Gambling(None).start_blackjack(G, U, 100)
    check("hand dealt", err is None and view is not None)
    if text is None:
        check("live hand holds the bet", wallet(U) == 900 and not view.settled)
    else:
        check("instant settle never just loses the bet",
              db.get_user(G, U)["total_gambled"] == 100 and wallet(U) >= 900,
              f"wallet={wallet(U)}")

    print("== balance + claims ==")
    U = 3006
    db.add_wallet(G, U, 1234)
    fake_member = SimpleNamespace(id=U, display_name="Tester")
    embed = Economy(None).balance_embed(G, fake_member)
    fields = {f.name: f.value for f in embed.fields}
    check("balance embed shows the wallet", "1,234" in fields["Wallet"], str(fields))
    check("balance embed titles the member", embed.title == "💰 Tester's balance")

    text, already = Economy(None).claim_daily(G, U)
    base = CONFIG["daily"]["base"]
    check("daily pays the config base", not already and wallet(U) == 1234 + base, f"wallet={wallet(U)}")
    text, already = Economy(None).claim_daily(G, U)
    check("second daily refused, no double pay", already and wallet(U) == 1234 + base)

    print("== fishing helper ==")
    U = 3007
    text, cooling = Fishing(None).do_fish(G, U)
    held = sum(r["qty"] for r in db.get_inventory(G, U))
    check("first cast lands a catch", not cooling and held == 1, f"held={held}")
    text, cooling = Fishing(None).do_fish(G, U)
    check("second cast hits the cooldown", cooling
          and sum(r["qty"] for r in db.get_inventory(G, U)) == 1)

    print("== amount parsing (pay / deposit / withdraw) ==")
    amount, err = parse_amount(["<@123>", "200"], "`ahc pay @member 200`")
    check("amount found past the mention token", amount == 200 and err is None)
    amount, err = parse_amount(["abc"], "`ahc pay @member 200`")
    check("no amount is an error", amount is None and err is not None)

    print("== slots / dice / highlow helpers ==")
    U = 4201
    db.add_wallet(G, U, 10_000)
    for i in range(3):
        before = ledger(U)
        err, eff_bet, reels, text = Gambling(None).play_slots(G, U, 100)
        check(f"slots spin {i + 1} settles", err is None and text)
        check_game_math(f"slots {i + 1}", before, ledger(U), 100)
    U = 4202
    db.add_wallet(G, U, 10_000)
    for i, guess in enumerate(("higher", "lower")):
        before = ledger(U)
        err, eff_bet, numbers, text = Gambling(None).play_highlow(G, U, guess, 100)
        check(f"highlow {guess} settles", err is None and text)
        check_game_math(f"highlow {guess}", before, ledger(U), 100)
    U = 4203
    db.add_wallet(G, U, 10_000)
    for i in range(2):
        before = ledger(U)
        err, eff_bet, rolls, text = Gambling(None).play_dice(G, U, 100)
        check(f"dice roll {i + 1} settles", err is None and text)
        check_game_math(f"dice {i + 1}", before, ledger(U), 100)
    U = 4204
    db.add_wallet(G, U, 1000)
    err, eff_bet, reels, text = Gambling(None).play_slots(G, U, MIN_BET - 1)
    check("slots below-min refused, wallet untouched", err is not None and text is None and wallet(U) == 1000)

    print("== gambling animation frames ==")
    final_reels = ["🍒", "🍒", "💎"]
    sframes = slots_frames(final_reels)
    check("slots frames blur then lock left to right onto the result",
          len(sframes) == 6 and sframes[-1] == "🍒 | 🍒 | 💎"
          and sframes[-2].startswith("🍒 | 🍒 | ") and sframes[-3].startswith("🍒 | "))
    dframes = dice_frames(3, 5)
    check("dice frames settle on the rolled faces",
          len(dframes) == 5 and dframes[-1] == "⚂ vs ⚄")
    rframes = roulette_frames(17)
    check("roulette frames stop on the spin and label its color",
          len(rframes) == 7 and rframes[-1] == 17 and roulette_label(17) == "⚫ **17**"
          and roulette_label(0) == "🟢 **0**")
    hframes = highlow_frames(40, 72)
    check("highlow frames hold the first number and land on the second",
          len(hframes) == 5 and all(f.startswith("First number: **40**") for f in hframes)
          and hframes[-1].endswith("next: **72**"))

    print("== mines start ==")
    U = 4205
    db.add_wallet(G, U, 1000)
    err, eff_bet, view = Gambling(None).start_mines(G, U, 200)
    check("mines board built, bet held", err is None and view is not None and view.bet == 200
          and len(view.mines) == 3 and not view.settled and wallet(U) == 800)
    U = 4206
    db.add_wallet(G, U, 1000)
    err, eff_bet, view = Gambling(None).start_mines(G, U, MIN_BET - 1)
    check("mines below-min refused, wallet untouched", err is not None and view is None and wallet(U) == 1000)

    print("== pay / deposit / withdraw ==")
    A, B = member(4301, "Payer"), member(4302, "Payee")
    db.add_wallet(G, A.id, 1000)
    check("transfer is a member word for pay",
          canonical("transfer") == "pay" and is_command("ahc transfer @x 5"))
    check("transfer is a slash command beside pay",
          "transfer" in [c.name for c in Economy(None).__cog_app_commands__])
    text, refused = Economy(None).do_pay(G, A, B, 300)
    check("pay moves the money into the target's bank",
          not refused and wallet(A.id) == 700 and wallet(B.id) == 0
          and db.get_user(G, B.id)["bank"] == 300 and "bank" in text)
    text, refused = Economy(None).do_pay(G, A, B, 701)
    check("over-wallet pay refused, nothing moved",
          refused and wallet(A.id) == 700 and db.get_user(G, B.id)["bank"] == 300)
    text, refused = Economy(None).do_pay(G, A, A, 10)
    check("self-pay refused", refused and wallet(A.id) == 700)
    text, refused = Economy(None).do_pay(G, A, member(4303, "Bot", bot=True), 10)
    check("bot-pay refused", refused and wallet(A.id) == 700)
    text, refused = Economy(None).do_deposit(G, A.id, 200)
    ua = db.get_user(G, A.id)
    check("deposit moves wallet to bank", not refused and ua["wallet"] == 500 and ua["bank"] == 200)
    text, refused = Economy(None).do_deposit(G, A.id, 501)
    check("over-wallet deposit refused", refused and db.get_user(G, A.id)["wallet"] == 500)
    text, refused = Economy(None).do_withdraw(G, A.id, 50)
    ua = db.get_user(G, A.id)
    check("withdraw moves bank to wallet", not refused and ua["wallet"] == 550 and ua["bank"] == 150)
    text, refused = Economy(None).do_withdraw(G, A.id, 151)
    check("over-bank withdraw refused", refused and db.get_user(G, A.id)["bank"] == 150)

    print("== sell / sellall helpers ==")
    U = 4401
    price = loot.catalog()["moonfish"]["sell_price"]
    db.add_inventory(G, U, "moonfish", 3)
    bw, be = wallet(U), db.get_user(G, U)["total_earned"]
    text, refused = Inventory(None).sell_item(G, U, "moonfish", 2)
    aw, ae = wallet(U), db.get_user(G, U)["total_earned"]
    check("sell credits the sale (wallet delta == earned delta)",
          not refused and db.inventory_qty(G, U, "moonfish") == 1
          and aw - bw == ae - be and ae - be >= 2 * price,
          f"dw={aw - bw} de={ae - be} price={price}")
    text, refused = Inventory(None).sell_item(G, U, "moonfish", 5)
    check("oversell refused, stock untouched", refused and db.inventory_qty(G, U, "moonfish") == 1)
    text, refused = Inventory(None).sell_everything(G, U)
    check("sellall empties the pack", not refused and db.get_inventory(G, U) == [])
    text, refused = Inventory(None).sell_everything(G, U)
    check("sellall on an empty pack refused", refused)

    print("== trade spec parsing ==")
    check("side with items and ahc", parse_side("moonfish x2, 500 ahc") == {"items": {"moonfish": 2}, "ahc": 500})
    check("bare number side is ahc", parse_side("250") == {"items": {}, "ahc": 250})
    check("empty side parses empty", parse_side("") == {"items": {}, "ahc": 0})
    check("unknown item side is malformed", parse_side("junkitem x1") is None)
    offer, request = parse_trade_spec("moonfish x2, 500 ahc for coal x5")
    check("full spec splits on 'for'", offer == {"items": {"moonfish": 2}, "ahc": 500}
          and request == {"items": {"coal": 5}, "ahc": 0})
    offer, request = parse_trade_spec("250")
    check("no 'for' means a gift offer", offer == {"items": {}, "ahc": 250}
          and request == {"items": {}, "ahc": 0})
    check("double 'for' is malformed", parse_trade_spec("moonfish x1 for coal x1 for stone x1") is None)

    print("== trade offers end to end ==")
    A, B = member(4101, "Giver"), member(4102, "Taker")
    db.add_wallet(G, A.id, 1000)
    db.add_wallet(G, B.id, 500)
    db.add_inventory(G, A.id, "moonfish", 2)
    err, view = Trading(None).make_offer(G, A, B, 0, 100, {"moonfish": 1}, {})
    check("offer builds a view", err is None and view is not None)
    check("nothing moves at proposal time", db.inventory_qty(G, A.id, "moonfish") == 2
          and wallet(A.id) == 1000 and wallet(B.id) == 500)
    ok, why = db.execute_trade(G, A.id, B.id, giver_items=view.offer["items"],
                               receiver_items=view.request["items"],
                               giver_ahc=view.offer["ahc"], receiver_ahc=view.request["ahc"])
    check("accept executes the swap", ok and db.inventory_qty(G, A.id, "moonfish") == 1
          and db.inventory_qty(G, B.id, "moonfish") == 1
          and wallet(A.id) == 1100 and wallet(B.id) == 400, why)
    err, view = Trading(None).make_offer(G, A, A, 0, 0, None, None)
    check("self-trade refused at offer time", err is not None and view is None)
    err, view = Trading(None).make_offer(G, A, member(4103, "Bot", bot=True), 0, 0, {"moonfish": 1}, {})
    check("bot trade refused at offer time", err is not None and view is None)
    err, view = Trading(None).make_offer(G, A, B, 0, 0, "junkitem x2", None)
    check("malformed item spec refused", err is not None and view is None)
    err, view = Trading(None).make_offer(G, A, B, 0, 0, None, None)
    check("empty trade refused", err is not None and view is None)

    print("== minigame starters ==")
    games = Minigames(None)
    U = member(4501, "Player")
    err, view = games.start_quiz(G, U)
    check("quiz without a tier offers the difficulty pick", err is None and isinstance(view, DifficultyView))
    check("the pick does not burn the cooldown", games._cooldown_left(G, U.id, "quiz", 300) == 0)
    err, view = games.start_quiz(G, U, "hard")
    check("quiz with a tier serves a question", err is None and isinstance(view, QuizView))
    check("hard tier carries its reward and clock", view.reward == 250 and view.time_limit == 10)
    check("quiz card shows the tier, prize and time bar",
          "Hard" in view.embed().title and "250" in view.embed().description
          and view.embed().fields[0].name == "⏳ Time left")
    err, view = games.serve_quiz(G, U, "easy")
    check("quiz cooldown refuses the restart", err is not None and view is None)
    bank_questions = [q for pool in QUIZ_BANK.values() for q, _o, _a in pool]
    check("quiz bank is wide and tiered", set(QUIZ_BANK) == {"easy", "medium", "hard"}
          and all(len(pool) >= 20 for pool in QUIZ_BANK.values())
          and len(bank_questions) == len(set(bank_questions)))
    check("every bank answer is among its options",
          all(a in opts and len(opts) == 4 for pool in QUIZ_BANK.values() for _q, opts, a in pool))
    check("tier rewards scale with difficulty",
          QUIZ_TIERS["easy"]["reward"] < QUIZ_TIERS["medium"]["reward"] < QUIZ_TIERS["hard"]["reward"]
          and QUIZ_TIERS["easy"]["time"] > QUIZ_TIERS["medium"]["time"] > QUIZ_TIERS["hard"]["time"])
    check("pick card lists every tier", all(spec["label"] in quiz_pick_embed().description
                                            for spec in QUIZ_TIERS.values()))
    err, view = games.start_riddle(G, U)
    check("riddle starts with a view", err is None and isinstance(view, RiddleView))
    check("riddle card carries the riddle and a time bar",
          view.riddle_text in view.embed().description
          and view.embed().fields[0].name == "⏳ Time left")
    err, view = games.start_reaction(G, U)
    check("reaction starts with a view", err is None and isinstance(view, ReactionView))
    err, view = games.challenge_tictactoe(G, U, U)
    check("tictactoe self-challenge refused", err is not None and view is None)
    err, view = games.challenge_tictactoe(G, U, member(4502, "Bot", bot=True))
    check("tictactoe bot-challenge refused", err is not None and view is None)
    err, view = games.challenge_tictactoe(G, U, member(4503, "Rival"))
    check("tictactoe challenge builds", err is None and isinstance(view, ChallengeView))

    print("== rep ==")
    A, B = member(4601, "Fan"), member(4602, "Star")
    text, refused = Profile(None).give_rep(G, A, B)
    check("rep lands", not refused and db.get_user(G, B.id)["rep"] == 1)
    text, refused = Profile(None).give_rep(G, A, B)
    check("second rep the same day refused", refused and db.get_user(G, B.id)["rep"] == 1)
    text, refused = Profile(None).give_rep(G, A, A)
    check("self-rep refused", refused)

    print("== embed builders ==")
    M = member(4701, "Embed Tester")
    check("profile embed titles the member", Profile(None).profile_embed(FAKE_GUILD, M).title == "🌙 Embed Tester")
    db.add_user_item(G, M.id, "moon_charm")
    profile_fields = {f.name: f.value for f in Profile(None).profile_embed(FAKE_GUILD, M).fields}
    check("profile renders an owned removed item by id, no crash",
          "moon_charm" in profile_fields["Collectibles"])
    check("rank embed titles the member", Levels(None).rank_embed(G, M).title == "⭐ Embed Tester's rank")
    check("richest board title", Leaderboard(None).leaderboard_embed(G, "richest").title == "🏆 Richest members")
    check("level board title", Leaderboard(None).leaderboard_embed(G, "level").title == "🏆 Leaderboard: Highest level")
    check("missions embed builds", Missions(None).missions_embed(G, M.id).title.startswith("🗺️"))
    check("achievements embed builds", "achievements" in Achievements(None).achievements_embed(G, M, M.id).title)
    help_embed = Help(None).help_embed()
    prefix_fields = [f for f in help_embed.fields if f.name.startswith("⌨️")]
    prefix_text = " ".join(f.value for f in prefix_fields)
    check("help lists the full prefix set across chunked fields",
          len(prefix_fields) >= 1 and "ahc slots" in prefix_text
          and "ahc trade" in prefix_text and "ahc buy" in prefix_text
          and all(len(f.value) <= 1024 for f in prefix_fields))
    check("colors embed builds", Help(None).colors_embed().title.startswith("🎨"))
    check("shop embed builds", Shop(None).shop_embed(G).title == "🌙 After Hours Shop")
    check("shop embed filters to one category", len(Shop(None).shop_embed(G, CATEGORIES[0]).fields) == 1)
    book = Shop(None).shop_book(G, None, 1)
    check("shop book chapters the shop by category, 3 items a page",
          len(book.pages) == 8 and book.max_page == 7
          and all(len(chunk) <= 3 for _cat, chunk in book.pages))
    first = book.embed()
    check("shop book first page is one category, items as fields",
          first.description == "**Personalization**"
          and any("Your own custom role" in f.value for f in first.fields)
          and "Page 1 of 8" in first.footer.text)
    book.page = book.max_page
    last = book.embed()
    check("shop book last page still renders items",
          any("AHC" in f.value for f in last.fields)
          and "Page 8 of 8" in last.footer.text)

    print("== drawn cards + podium boards ==")
    from core import cards as card_mod
    pdata = Profile(None).profile_data(FAKE_GUILD, M)
    check("profile data carries card fields",
          pdata["name"] == "Embed Tester" and pdata["bank_label"] == "Bank"
          and pdata["net_worth"] == pdata["wallet"] + pdata["bank"] and pdata["rank_pos"] >= 1)
    png = card_mod.render_profile_card(pdata, None)
    check("profile card renders a PNG", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 5000)
    rdata = Levels(None).rank_data(G, M)
    png = card_mod.render_rank_card(rdata, None)
    check("rank card renders a PNG", png[:8] == b"\x89PNG\r\n\x1a\n" and len(png) > 3000)
    check("rank position is 1-based and ordered",
          db.rank_position(G, M.id) >= 1)
    rich = Leaderboard(None).leaderboard_embed(G, "richest")
    check("podium board medals the top spot", rich.description.startswith("🥇"))
    check("richest board sorts by net worth",
          db.leaderboard_net_worth(G, 1)[0]["wallet"] + db.leaderboard_net_worth(G, 1)[0]["bank"]
          >= db.leaderboard_net_worth(G, 10)[-1]["wallet"] + db.leaderboard_net_worth(G, 10)[-1]["bank"])

    print("== shop purchase flow ==")
    import asyncio
    check("removed items are out of the catalog",
          all(i not in items_for(G) for i in
              ("seasonal_role", "voice_channel", "featured_member",
               "emoji_suggestion", "moon_charm", "golden_badge")))
    check("shop categories trimmed (plus the Rings and Tools shelves)",
          CATEGORIES == ["Personalization", "Roles", "Rings", "Tools"])
    U = member(4801, "Buyer")
    vip_role = SimpleNamespace(id=777, name="Night VIP")
    vip_guild = SimpleNamespace(id=G, get_role=FAKE_GUILD.get_role,
                                get_channel=FAKE_GUILD.get_channel,
                                me=FAKE_GUILD.me, roles=[vip_role])

    async def _add_roles(role):
        U.roles.append(role)
    U.add_roles = _add_roles
    vip_price = items_for(G)["night_vip"]["price"]
    db.add_wallet(G, U.id, vip_price + 100)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U, "moon_charm", None))
    check("buying a removed item refused, uncharged",
          refused and view is None and wallet(U.id) == vip_price + 100)
    text, refused, view = asyncio.run(Shop(None).purchase(vip_guild, U, "night_vip", None))
    check("instant purchase lands", not refused and view is None
          and vip_role in U.roles and wallet(U.id) == 100)
    role_price = items_for(G)["personal_role"]["price"]
    db.add_wallet(G, U.id, role_price)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U, "personal_role", "Night Owl"))
    pending = db.pending_requests(G)
    check("request purchase queues for staff", not refused and view is None
          and any(r["item_id"] == "personal_role" for r in pending) and wallet(U.id) == 100)
    U2 = member(4802, "Color Buyer")
    color_price = items_for(G)["role_color"]["price"]
    db.add_wallet(G, U2.id, color_price)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U2, "role_color", "#DCB45F"))
    check("role color without a claimable role refused, uncharged",
          refused and view is None and wallet(U2.id) == color_price)
    solo_role = SimpleNamespace(id=999, name="Solo Role", managed=False, position=1,
                                is_default=lambda: False, members=[U2])
    U2.roles = [solo_role]
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U2, "role_color", "#DCB45F"))
    check("claimable role returns the picker, still uncharged",
          not refused and view is not None and wallet(U2.id) == color_price)
    U3 = member(4803, "Broke")
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U3, "personal_role", "Night Owl"))
    check("broke buyer refused", refused and view is None and wallet(U3.id) == 0)

    print("== item catalogue: the registry ==")
    reg = registry.registry()
    check("registry aggregates shop + catches + ores + the RPG shelf, nothing duplicated",
          len(reg) == len(CONFIG["shop"]["items"]) + len(CONFIG["fishing"]["catches"])
          + len(CONFIG["mining"]["ores"])
          + len(CONFIG["rpg"]["gear"]) + len(CONFIG["rpg"]["special_items"]))
    check("shop entry carries its buy price and no sell price",
          reg["personal_role"]["buy_price"] == 5000 and reg["personal_role"]["sell_price"] is None
          and reg["personal_role"]["category"] == "Shop" and reg["personal_role"]["source"] == "Shop")
    check("all seven ring tiers sit in the Rings bucket at ladder prices",
          all(reg[t]["category"] == "Rings" and reg[t]["source"] == "Rings" for t in family.RING_TIER_IDS)
          and reg["ring_red_ruby"]["buy_price"] == 1000
          and reg["ring_obsidian_diamond"]["buy_price"] == 10000000)
    check("loot entries are not sold and carry their sell values",
          reg["moonfish"]["buy_price"] is None and reg["moonfish"]["sell_price"] == 700
          and reg["moonfish"]["category"] == "Fishing"
          and reg["diamond"]["buy_price"] is None and reg["diamond"]["sell_price"] == 1500
          and reg["diamond"]["category"] == "Mining")
    check("registry prices ARE the config prices (one source, no copies)",
          all(reg[i["id"]]["buy_price"] == i["price"] for i in CONFIG["shop"]["items"])
          and all(reg[c["id"]]["sell_price"] == c["sell_price"] for c in CONFIG["fishing"]["catches"]))
    check("search matches names and ids, case-insensitively",
          {e["id"] for e in registry.search("RUBY")} == {"ring_red_ruby", "ruby"}
          and [e["id"] for e in registry.search("moonfish")] == ["moonfish"])
    check("category filter returns one bucket only",
          len(registry.search(category="Fishing")) == len(CONFIG["fishing"]["catches"])
          and len(registry.search("ring", category="Rings")) == 7
          and all(e["category"] == "Rings" for e in registry.search("ring", category="Rings")))
    check("a search with no match is an empty list", registry.search("zzzz") == [])

    print("== item catalogue: browsing ==")
    check("prefix query splits a category word from the search text",
          parse_query(["rings"]) == ("Rings", None)
          and parse_query(["fishing", "moon"]) == ("Fishing", "moon")
          and parse_query(["ruby"]) == (None, "ruby")
          and parse_query(["all", "ring"]) == (None, "ring")
          and parse_query([]) == (None, None))
    fish_view = CatalogueView(registry.search(category="Fishing"), 4242, "Fishing")
    fish_embed = fish_view.embed()
    check("catalogue page is a table: no id lines, no stacked fields, scope on one line",
          fish_embed.title == "📖 Item catalogue" and "```" in fish_embed.description
          and "`sardine`" not in fish_embed.description and fish_embed.fields == []
          and fish_embed.description.startswith("Fishing · **13** items"))
    check("catalogue pages like the requests browser",
          fish_view.max_page == 1 and fish_embed.footer.text.startswith("Page 1 of 2"))
    fish_view.page = 1
    page2 = fish_view.embed()
    check("the second catalogue page turns to the rare catches",
          page2.footer.text.startswith("Page 2 of 2")
          and page2.description != fish_embed.description
          and "Moonfish" in page2.description and "sells 700" in page2.description)
    full_view = CatalogueView(registry.all_items(), 4242, "All items")
    check("the full catalogue spans every bucket, shop first",
          full_view.max_page == (len(registry.all_items()) - 1) // CatalogueView.PER_PAGE
          and "Personal Role" in full_view.embed().description
          and "Ivory Moon Pearl Ring" in full_view.embed().description
          and "Moonfish" not in full_view.embed().description)
    long_view = CatalogueView([{"number": 99, "name": "A" * 40, "buy_price": 5,
                                "sell_price": None, "source": "Shop"}], 4242, "All items")
    check("a name longer than the Item column truncates with an ellipsis",
          "…" in long_view.embed().description and "A" * 40 not in long_view.embed().description)
    help_embed2 = Help(None).help_embed()
    shop_field = next(f.value for f in help_embed2.fields if f.name.startswith("🛒"))
    prefix_field2 = next(f.value for f in help_embed2.fields if f.name.startswith("⌨️"))
    check("help lists /catalogue with the shop commands and its prefix form",
          "/catalogue" in shop_field and "ahc catalogue" in prefix_field2)
    check("ahc catalogue resolves and counts as a command (no chat XP)",
          canonical("catalogue") == "catalogue" and canonical("catalog") == "catalogue"
          and is_command("ahc catalogue rings"))

    print("== buy by catalogue id ==")
    suggestions = {c.value: c.name for c in _item_suggestions("")}
    check("buy autocomplete shows Name (#n) and carries the id as the value",
          suggestions["night_vip"] == f"Night VIP (#{registry.get('night_vip')['number']})"
          and suggestions["ring_red_ruby"] == f"Red Bloom Ruby Ring (#{registry.get('ring_red_ruby')['number']})")
    check("autocomplete filters by what is typed",
          [c.value for c in _item_suggestions("obsidian")] == ["ring_obsidian_diamond", "pickaxe_obsidian"])
    U4 = member(4804, "Catalogue Buyer")
    db.add_wallet(G, U4.id, 5000)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U4, "moonfish", None))
    check("buying a fish by id refuses with how it's caught, uncharged",
          refused and view is None and "/fish" in text and "700" in text and wallet(U4.id) == 5000)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U4, "diamond", None))
    check("buying an ore by id refuses with how it's mined, uncharged",
          refused and view is None and "/mining" in text and "1,500" in text and wallet(U4.id) == 5000)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U4, "ring_red_ruby", None))
    check("buying a ring by its catalogue id lands that ring",
          not refused and view is None and db.count_rings(G, U4.id, "ring_red_ruby") == 1
          and wallet(U4.id) == 4000)

    print("== catalogue numbers ==")
    entries = registry.all_items()
    check("every entry carries its catalogue number, in registry order",
          [e["number"] for e in entries] == list(range(1, len(entries) + 1))
          and entries[0]["id"] == CONFIG["shop"]["items"][0]["id"])
    check("numbers follow the buckets: shop, then rings, then fishing, then mining",
          [e["category"] for e in entries]
          == sorted((e["category"] for e in entries), key=registry.CATEGORIES.index))
    check("numbering is stable across registry rebuilds",
          [e["id"] for e in registry.all_items()] == [e["id"] for e in entries]
          and registry.by_number(3)["id"] == entries[2]["id"]
          and registry.by_number(len(entries))["id"] == entries[-1]["id"]
          and registry.by_number(len(entries) + 1) is None and registry.by_number(0) is None)
    check("resolve reads numbers with or without the hash",
          registry.resolve("#3")[0]["id"] == entries[2]["id"]
          and registry.resolve("3")[0]["id"] == entries[2]["id"]
          and registry.resolve("#999") == (None, []) and registry.resolve("zzzz") == (None, []))
    check("resolve prefers an exact id over a name fragment",
          registry.resolve("ruby")[0]["id"] == "ruby")
    sardine_no = registry.get('sardine')['number']
    check("catalogue rows lead with the number, loot sells in the price column",
          any(line.startswith(f"#{sardine_no}") and "Sardine" in line and "sells 15" in line
              and line.rstrip().endswith("Fish")
              for line in fish_embed.description.split("\n")))

    print("== buy by number, by name, by part of a name ==")
    U5 = member(4805, "Number Buyer")
    ruby_no = registry.get("ring_red_ruby")["number"]
    db.add_wallet(G, U5.id, 2000)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, f"#{ruby_no}", None))
    check("buying by #number lands that catalogue entry",
          not refused and view is None and db.count_rings(G, U5.id, "ring_red_ruby") == 1
          and wallet(U5.id) == 1000)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, str(ruby_no), None))
    check("buying by bare number works too",
          not refused and db.count_rings(G, U5.id, "ring_red_ruby") == 2 and wallet(U5.id) == 0)
    db.add_wallet(G, U5.id, 100)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "azure cascade sapphire ring", None))
    check("buying by exact name, any case, lands it",
          not refused and db.count_rings(G, U5.id, "ring_azure_sapphire") == 1 and wallet(U5.id) == 0)
    db.add_wallet(G, U5.id, 100)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "cascade", None))
    check("buying by a unique part of a name lands it",
          not refused and db.count_rings(G, U5.id, "ring_azure_sapphire") == 2 and wallet(U5.id) == 0)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "pearl", None))
    check("a part-name shared by two items (a ring, a catch) is ambiguous, uncharged",
          refused and "Ivory Moon Pearl Ring" in text and "Pearl Conch" in text and wallet(U5.id) == 0, text)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "ring", None))
    check("an ambiguous part-name refuses, lists the matches with numbers, uncharged",
          refused and view is None and wallet(U5.id) == 0
          and f"#{ruby_no}" in text and "Red Bloom Ruby Ring" in text, text)
    moon_no = registry.get("moonfish")["number"]
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, f"#{moon_no}", None))
    check("a non-sold item named by number refuses with how it's obtained",
          refused and "/fish" in text and wallet(U5.id) == 0, text)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "Moonfish", None))
    check("a non-sold item named by name refuses the same way",
          refused and "/fish" in text and wallet(U5.id) == 0, text)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, U5, "#999", None))
    check("an out-of-range number refuses as a number, uncharged",
          refused and "#999" in text and wallet(U5.id) == 0, text)

    print("== prefix buy and marry: chat-typed numbers and names ==")

    class FakeMessage:
        def __init__(self, author, mentions=None):
            self.author = author
            self.guild = FAKE_GUILD
            self.mentions = mentions or []
            self.replies = []

        async def reply(self, **kwargs):
            self.replies.append(kwargs)

    prefix_cog = Prefix(SimpleNamespace(get_cog=lambda name: Shop(None) if name == "Shop" else None))
    U6 = member(4806, "Chat Buyer")
    db.add_wallet(G, U6.id, 2000)
    msg = FakeMessage(U6)
    asyncio.run(prefix_cog.cmd_buy(msg, ["red", "bloom", "ruby", "ring"]))
    check("ahc buy with the full name buys that item",
          db.count_rings(G, U6.id, "ring_red_ruby") == 1 and wallet(U6.id) == 1000
          and msg.replies and "Purchase" in (msg.replies[-1]["embed"].title or ""))
    msg = FakeMessage(U6)
    asyncio.run(prefix_cog.cmd_buy(msg, [f"#{registry.get('ring_ivory_pearl')['number']}"]))
    check("ahc buy with a #number buys that entry",
          db.count_rings(G, U6.id, "ring_ivory_pearl") == 1 and wallet(U6.id) == 990)
    msg = FakeMessage(U6)
    asyncio.run(prefix_cog.cmd_buy(msg, ["ring"]))
    check("ahc buy with an ambiguous word lists matches and charges nothing",
          wallet(U6.id) == 990 and msg.replies
          and "could be more than one item" in (msg.replies[-1]["embed"].description or ""))
    msg = FakeMessage(U6)
    asyncio.run(prefix_cog.cmd_buy(msg, ["role_color", "#DCB45F"]))
    check("ahc buy still splits a details tail off an id",
          wallet(U6.id) == 990 and msg.replies
          and "personal role" in (msg.replies[-1]["embed"].description or ""), str(msg.replies))
    marry_calls = []

    class StubMarriage:
        async def file_marry_request(self, guild, requester, partner, *extra):
            marry_calls.append(extra)
            return "filed", False

        def marry_request_embed(self, guild_id, requester, partner, text, refused):
            return ui.embed(title="stub")

    marry_cog = Prefix(SimpleNamespace(get_cog=lambda name: StubMarriage() if name == "Marriage" else None))
    msg = FakeMessage(U6, mentions=[member(4807, "Partner")])
    asyncio.run(marry_cog.cmd_marryrequest(msg, ["<@4807>", "ruby"]))
    check("ahc marry @partner ruby files with the default pick — no tier rides along",
          marry_calls == [()] and len(msg.replies) == 1)

    print("== design pass: aliases, money, reward boxes ==")
    check("ahc marry resolves to marryrequest", canonical("marry") == "marryrequest")
    check("ahc divorce resolves to divorcerequest", canonical("divorce") == "divorcerequest")
    check("full marriage names keep working",
          canonical("marryrequest") == "marryrequest" and canonical("divorcerequest") == "divorcerequest")
    check("alias lines count as commands (no chat XP)",
          is_command("ahc marry @x") and is_command("ahc divorce"))
    check("money is a plain grouped number + AHC, no moon bullet",
          ui.money(6251) == "**6,251** AHC" and "🌙" not in ui.money(6251))
    embed = Economy(None).balance_embed(G, fake_member)
    check("balance values carry no moon glyph",
          all("🌙" not in f.value for f in embed.fields), str([f.value for f in embed.fields]))
    rich_text = ("Daily reward claimed: **500** AHC"
                 + unlock_suffix([{"name": "First Steps", "reward": 250}])
                 + mission_suffix([{"name": "Chatterbox", "reward": 100}]))
    box = ui.result(rich_text, title="📅 Daily reward")
    box_fields = {f.name: f.value for f in box.fields}
    check("result box lifts achievements out of the body",
          box.description is not None and "Achievement unlocked" not in box.description
          and "First Steps" in box_fields.get("🏆 Achievements unlocked", "")
          and "+250 AHC" in box_fields["🏆 Achievements unlocked"], str(box_fields))
    check("result box batches missions into their own field",
          "Chatterbox" in box_fields.get("🗺️ Missions complete", ""), str(box_fields))
    two = ui.rewards_embed([{"name": "First Steps", "reward": 250},
                            {"name": "Big Spender", "reward": 500}], [])
    check("rewards embed batches two unlocks into one field",
          two is not None and len(two.fields) == 1
          and "First Steps" in two.fields[0].value and "Big Spender" in two.fields[0].value)
    check("rewards embed is None when nothing was earned", ui.rewards_embed([], []) is None)
    U = 4501
    db.add_inventory(G, U, "moonfish", 2)
    db.add_inventory(G, U, "coal", 1)
    inv = Inventory(None).inventory_embed(G, member(U, "Packrat"))
    inv_names = [f.name for f in inv.fields]
    check("inventory renders items as a field grid",
          any("Moonfish" in n for n in inv_names) and any("Coal" in n for n in inv_names),
          str(inv_names))
    check("inventory footer carries the sell value",
          inv.footer.text is not None and "Sell value:" in inv.footer.text, str(inv.footer.text))
    P, T = member(4502, "Giver"), member(4503, "Taker")
    db.add_inventory(G, P.id, "moonfish", 1)
    err, view = Trading(None).make_offer(G, P, T, your_items={"moonfish": 1})
    offer_box = view.embed() if view is not None else None
    check("trade offer embed shows both sides as fields",
          err is None and offer_box is not None
          and [f.name for f in offer_box.fields] == ["Giver gives", "Taker gives"],
          str([f.name for f in offer_box.fields]) if offer_box else str(err))
    done_box = view.embed("✅ **Trade complete.**") if view is not None else None
    check("trade outcome rides as a Status field",
          done_box is not None and done_box.fields[-1].name == "Status")

    print("== ui.table: the shared monospace table renderer ==")
    block, hidden = ui.table([("A", 5), ("B", 6, "r")], [("x", "42"), ("longvalue", "1234567")])
    tlines = block.strip("`").strip("\n").split("\n")
    check("table rows are all one width (aligned columns)",
          len({len(line) for line in tlines}) == 1 and hidden == 0, str([len(line) for line in tlines]))
    check("table truncates overlong values with an ellipsis", "…" in block and "longvalue" not in block)
    check("table right-aligns numeric columns", tlines[2].endswith("42"))
    crazy = "˗ˏˋ ✘ komi ˣʰ ₊(˶ᵔᵕᵔ˶) + †|¯"
    block_c, _ = ui.table([("Name", 10)], [(crazy,), ("Bob",)])
    clines = block_c.strip("`").strip("\n").split("\n")
    check("table rows stay aligned in display width with a decorated name",
          len({ui.display_width(line) for line in clines}) == 1,
          str([ui.display_width(line) for line in clines]))
    check("clean_name strips symbol soup and keeps the readable core",
          "komi" in ui.clean_name(crazy, 12) and "✘" not in ui.clean_name(crazy, 12)
          and ui.display_width(ui.clean_name(crazy, 12)) <= 12)
    block30, hidden30 = ui.table([("A", 5)], [(f"r{i}",) for i in range(30)])
    check("table caps at 25 rows and counts the hidden rest",
          hidden30 == 5 and len(block30.strip("`").strip("\n").split("\n")) == 27)

    print("== shop board: pending requests as a table ==")

    def shop_lines(desc):
        return desc.split("```")[1].strip("\n").split("\n")

    SG, SG2, SG3 = 777001, 777002, 777003
    empty_board = Shop(None)._board_embed(SG3)
    check("shop board empty state stays the clean message",
          empty_board.description.startswith("No pending requests."))
    db.create_request(SG, 201, "nickname", "Gigganigga", 1500)
    db.create_request(SG, 202, "nickname", "", 1500)
    db.create_request(SG, 203, "role_color", "x" * 60, 750)
    shop_names = {201: "Der Geist", 202: "Theo", 203: "A buyer with a very long display name"}
    board = Shop(None)._board_embed(SG, names=shop_names)
    slines = shop_lines(board.description)
    check("shop board renders a code-block table with the three columns",
          "```" in board.description and all(h in slines[0] for h in ("ID", "Buyer", "Item"))
          and "Price" not in slines[0] and "Details" not in slines[0]
          and set(slines[1]) <= {"-", " "})
    check("shop board rows are all one width (aligned columns)",
          len({len(line) for line in slines}) == 1, str([len(line) for line in slines]))
    check("shop board shows id, buyer and item only, no price or details",
          "Der Geist" in board.description and "Custom Nickname" in board.description
          and "1,500 AHC" not in board.description and "Gigganigga" not in board.description
          and "<@" not in board.description)
    check("shop board truncates long names, rows stay aligned",
          "…" in board.description and "A buyer with a very long display name" not in board.description)
    check("shop board footer keeps the handling + refund lines",
          "/approvepurchase" in board.footer.text and "/deny" in board.footer.text
          and "refund in full" in board.footer.text)
    for i in range(30):
        db.create_request(SG2, 3000 + i, "nickname", "", 1500)
    board_full = Shop(None)._board_embed(SG2)
    check("shop board caps at 25 rows and reports the overflow",
          len(shop_lines(board_full.description)) == 27
          and "+5 more pending" in board_full.description
          and "/requests" in board_full.description)

    print("== pickaxes: purchase flow ==")
    P1 = member(9201, "Pick Buyer")
    db.add_wallet(G, P1.id, 500 + 2500)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, P1, "pickaxe_wooden", None))
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, P1.id)}
    check("pickaxe purchase lands a fresh stack at full durability",
          not refused and view is None and wallet(P1.id) == 2500
          and rows["pickaxe_wooden"]["qty"] == 1 and rows["pickaxe_wooden"]["active_uses"] == 25)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, P1, "Wooden Pickaxe", None))
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, P1.id)}
    check("repeat purchase of a tier stacks the quantity (consumable, no refusal)",
          not refused and wallet(P1.id) == 2000
          and rows["pickaxe_wooden"]["qty"] == 2 and rows["pickaxe_wooden"]["active_uses"] == 25)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, P1, "#38", None))
    check("a catalogue-number purchase still refuses when the wallet is short",
          refused and wallet(P1.id) == 2000)  # stone (#38) costs 2,500, only 2,000 left
    db.add_wallet(G, P1.id, 500)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, P1, "#38", None))
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, P1.id)}
    check("the number purchase lands once funded",
          not refused and wallet(P1.id) == 0
          and rows["pickaxe_stone"]["qty"] == 1 and rows["pickaxe_stone"]["active_uses"] == 50)
    P2 = member(9202, "Flex Buyer")
    db.add_pickaxe(G, P2.id, "pickaxe_obsidian", 800)
    db.add_wallet(G, P2.id, 500)
    text, refused, view = asyncio.run(Shop(None).purchase(FAKE_GUILD, P2, "pickaxe_wooden", None))
    check("buying below your best tier notes the better pickaxe still swings",
          not refused and "Obsidian Pickaxe" in text and "still the one that will swing" in text)

    print("== pickaxes: mining end to end ==")
    M1 = 9301
    text, cooling = Mining(None).do_mining(G, M1)
    check("bare hands swing at the old rates and say so",
          not cooling and "Bare hands" in text and db.get_user(G, M1)["ores_mined"] == 1
          and 10 <= db.get_user(G, M1)["xp"] <= 20)
    text, cooling = Mining(None).do_mining(G, M1)
    check("bare-hands cooldown is the base 300s",
          cooling and "4m" in text and db.get_user(G, M1)["ores_mined"] == 1)
    db.add_pickaxe(G, M1, "pickaxe_obsidian", 800)
    db.update(G, M1, mine_last=0)
    xp_before = db.get_user(G, M1)["xp"]
    text, cooling = Mining(None).do_mining(G, M1)
    gained = db.get_user(G, M1)["xp"] - xp_before
    check("the best pickaxe swings, is named, and its durability ticks down",
          not cooling and "Obsidian Pickaxe" in text and "799 uses left" in text)
    check("obsidian XP multiplier (2.5x) beats the bare-hands range",
          25 <= gained <= 50, f"gained {gained}")
    text, cooling = Mining(None).do_mining(G, M1)
    check("obsidian cooldown is its own 120s, not the base",
          cooling and "1m" in text)
    M2 = 9302
    db.add_pickaxe(G, M2, "pickaxe_wooden", 25)
    db.add_pickaxe(G, M2, "pickaxe_wooden", 25)
    for _ in range(24):
        db.consume_pickaxe(G, M2, "pickaxe_wooden", 25)
    text, cooling = Mining(None).do_mining(G, M2)
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, M2)}
    check("a break swaps in the spare of the same tier at full durability",
          not cooling and "broke" in text and "Another **Wooden Pickaxe** takes its place (25 uses)" in text
          and rows["pickaxe_wooden"]["qty"] == 1 and rows["pickaxe_wooden"]["active_uses"] == 25)
    M3 = 9303
    db.add_pickaxe(G, M3, "pickaxe_stone", 50)
    for _ in range(49):
        db.consume_pickaxe(G, M3, "pickaxe_stone", 50)
    db.add_pickaxe(G, M3, "pickaxe_wooden", 25)
    text, cooling = Mining(None).do_mining(G, M3)
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, M3)}
    check("when the best tier breaks, the next best tier takes over",
          not cooling and "broke" in text and "**Wooden Pickaxe** takes over (25 uses)" in text
          and "pickaxe_stone" not in rows and rows["pickaxe_wooden"]["qty"] == 1)
    M4 = 9304
    db.add_pickaxe(G, M4, "pickaxe_wooden", 25)
    for _ in range(24):
        db.consume_pickaxe(G, M4, "pickaxe_wooden", 25)
    text, cooling = Mining(None).do_mining(G, M4)
    check("the last pickaxe breaking returns you to bare hands",
          not cooling and "broke" in text and "bare hands from here" in text
          and db.get_pickaxes(G, M4) == [])
    db.update(G, M4, mine_last=0)
    text, cooling = Mining(None).do_mining(G, M4)
    check("bare hands again after the break", not cooling and "Bare hands" in text)

    print("== /edit overrides: the expanded registry flows ==")
    import time as _time

    from core.settings import EDITABLE, cfg_for
    from cogs.admin import SETTINGS_SECTIONS, field_chunks, setting_choices, settings_lines
    OG = 777001
    OU = member(9901, "Override Tester")
    # A scalar int: the weekly cooldown shrinks from a week to an hour,
    # and the claim flow itself honors it.
    db.get_user(OG, OU.id)
    db.update(OG, OU.id, weekly_last=_time.time() - 7200)
    _text, refused = Economy(None).claim_weekly(OG, OU.id)
    check("weekly still cooling at the shipped week", refused)
    db.set_override(OG, "weekly.cooldown_seconds", "3600")
    _text, refused = Economy(None).claim_weekly(OG, OU.id)
    check("weekly cooldown override lets the claim through",
          not refused and db.get_user(OG, OU.id)["wallet"] == CONFIG["weekly"]["amount"])
    # A list-index key: a catch's sell price, seen by the sell catalog.
    first_catch = CONFIG["fishing"]["catches"][0]
    db.set_override(OG, "fishing.catches.0.sell_price", "12345")
    check("catch sell price override resolves in cfg and the sell catalog",
          cfg_for(OG)["fishing"]["catches"][0]["sell_price"] == 12345
          and loot.catalog_for(OG)[first_catch["id"]]["sell_price"] == 12345)
    # The two ends of an RPG rank's pay band (a list in config).
    db.set_override(OG, "rpg.ranks.E.pay.0", "111")
    db.set_override(OG, "rpg.ranks.E.pay.1", "999")
    check("RPG rank pay band override resolves",
          cfg_for(OG)["rpg"]["ranks"]["E"]["pay"] == [111, 999])
    # The level-up announcements channel: unset by default, settable
    # per guild through /edit like every other registry value.
    check("level channel defaults to unset",
          cfg_for(G).get("level_channel_id") is None)
    db.set_override(OG, "level_channel_id", "123456789012345678")
    check("level channel override resolves",
          cfg_for(OG)["level_channel_id"] == 123456789012345678)
    # The general notification channel rides the same rails.
    check("notification channel defaults to unset",
          cfg_for(G).get("notif_channel_id") is None)
    db.set_override(OG, "notif_channel_id", "123456789012345679")
    check("notification channel override resolves",
          cfg_for(OG)["notif_channel_id"] == 123456789012345679)
    # A float key: the market swing floor.
    db.set_override(OG, "rpg.market.swing_min", "0.9")
    check("market swing override resolves as a float",
          cfg_for(OG)["rpg"]["market"]["swing_min"] == 0.9)
    # A float inside a list entry: a pickaxe's XP multiplier.
    db.set_override(OG, "mining.pickaxes.0.xp_mult", "3.5")
    check("pickaxe XP multiplier override resolves as a float",
          cfg_for(OG)["mining"]["pickaxes"][0]["xp_mult"] == 3.5)
    # Minigame values reach the served game itself.
    games2 = Minigames(None)
    db.set_override(OG, "minigames.quiz.tiers.hard.reward", "777")
    check("quiz tier override reaches the tier table",
          games2.tiers_for(OG)["hard"]["reward"] == 777)
    err, view = games2.serve_quiz(OG, OU, "hard")
    check("the served quiz carries the overridden reward",
          err is None and isinstance(view, QuizView) and view.reward == 777)
    err, view = games2.serve_quiz(OG, OU, "easy")
    check("the solo cooldown still refuses the instant restart",
          err is not None and view is None)
    # /settings: every registered value appears in exactly one section,
    # and every section fits a single embed.
    total_lines = 0
    for name in SETTINGS_SECTIONS:
        lines = settings_lines(cfg_for(OG), db.get_overrides(OG), name)
        total_lines += len(lines)
        chunks = field_chunks(lines)
        check(f"settings section fits its embed: {name}",
              all(len(c) <= 1024 for c in chunks)
              and sum(len(c) for c in chunks) <= 5000)
    check("every editable value appears in exactly one settings section",
          total_lines == len(EDITABLE), f"{total_lines} vs {len(EDITABLE)}")
    # /edit autocomplete: only real keys, never past Discord's cap.
    picks = setting_choices("quiz")
    check("edit autocomplete filters to real settings",
          0 < len(picks) <= 25 and all(p.value in EDITABLE for p in picks))
    check("edit autocomplete caps at 25 on an empty query",
          len(setting_choices("")) == 25)
    for key in ("weekly.cooldown_seconds", "fishing.catches.0.sell_price",
                "rpg.ranks.E.pay.0", "rpg.ranks.E.pay.1", "rpg.market.swing_min",
                "mining.pickaxes.0.xp_mult", "minigames.quiz.tiers.hard.reward"):
        db.clear_override(OG, key)

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
