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

from core.config import CONFIG  # noqa: E402
from core.prefix import canonical, is_command, parse  # noqa: E402
from cogs.prefix import parse_bet  # noqa: E402
from cogs.gambling import Gambling  # noqa: E402
from cogs.economy import Economy  # noqa: E402
from cogs.fishing import Fishing  # noqa: E402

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
    check("unknown word has no canonical", canonical("frobnicate") is None)

    print("== xp-skip predicate (levels cog gate) ==")
    check("known commands are commands", is_command("ahc cf 200") and is_command("Ahc Bj 50")
          and is_command("ahc daily") and is_command("ahc inv"))
    check("unknown command is chat, not a command", not is_command("ahc frobnicate"))
    check("out-of-scope slash games are not prefix commands", not is_command("ahc slots 100"))
    check("bare ahc earns its XP like any word", not is_command("ahc"))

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
    err, eff_bet, text = Gambling(None).spin_roulette(G, U, 100, "red")
    check("red spin settles", err is None and text)
    check_game_math("roulette", before, ledger(U), 100)
    err, _, _ = Gambling(None).spin_roulette(G, U, 100, "number", None)
    check("number bet without a number refused pre-bet", err is not None)
    err, _, _ = Gambling(None).spin_roulette(G, U, 100, "number", 40)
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
    member = SimpleNamespace(id=U, display_name="Tester")
    embed = Economy(None).balance_embed(G, member)
    fields = {f.name: f.value for f in embed.fields}
    check("balance embed shows the wallet", "1,234" in fields["Wallet"], str(fields))
    check("balance embed titles the member", embed.title == "Tester's balance")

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

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
