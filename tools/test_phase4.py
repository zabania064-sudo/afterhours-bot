"""Phase 4 assertion harness: inventory, atomic trades, loot rolls, config.

Standalone (no pytest in this repo):  python3 tools/test_phase4.py
Uses a throwaway SQLite DB in a temp dir — never the production data/.
Exits non-zero on the first failed guarantee.
"""
import os
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

G, A, B = 111, 1001, 2002  # guild, user A, user B
PASS = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def totals():
    """(total AHC across A+B, total moonfish, total coal) for conservation."""
    ua, ub = db.get_user(G, A), db.get_user(G, B)
    return (
        ua["wallet"] + ub["wallet"],
        db.inventory_qty(G, A, "moonfish") + db.inventory_qty(G, B, "moonfish"),
        db.inventory_qty(G, A, "coal") + db.inventory_qty(G, B, "coal"),
    )


def main():
    print("== inventory ==")
    check("empty inventory qty is 0", db.inventory_qty(G, A, "moonfish") == 0)
    db.add_inventory(G, A, "moonfish", 3)
    db.add_inventory(G, A, "moonfish", 2)
    db.add_inventory(G, A, "coal", 5)
    check("add stacks quantities", db.inventory_qty(G, A, "moonfish") == 5)
    inv = {r["item_id"]: r["qty"] for r in db.get_inventory(G, A)}
    check("get_inventory lists both items", inv == {"moonfish": 5, "coal": 5}, str(inv))
    check("remove partial works", db.remove_inventory(G, A, "moonfish", 2) is True
          and db.inventory_qty(G, A, "moonfish") == 3)
    check("remove too many refused, nothing taken",
          db.remove_inventory(G, A, "moonfish", 99) is False
          and db.inventory_qty(G, A, "moonfish") == 3)
    check("remove exact empties the row", db.remove_inventory(G, A, "moonfish", 3) is True
          and db.inventory_qty(G, A, "moonfish") == 0
          and "moonfish" not in {r["item_id"] for r in db.get_inventory(G, A)})
    db.add_inventory(G, A, "moonfish", 4)  # restock for the trade tests

    print("== trades ==")
    db.add_wallet(G, A, 1000)
    db.add_wallet(G, B, 200)
    before = totals()
    ok, why = db.execute_trade(G, A, B,
                               giver_items={"moonfish": 2}, receiver_items={"coal": 0} if False else {},
                               giver_ahc=300, receiver_ahc=0)
    # B gives nothing back in this one: pure gift-with-price shape is A->B items+ahc
    check("one-sided trade succeeds", ok, why)
    check("giver debited", db.get_user(G, A)["wallet"] == 700)
    check("receiver credited", db.get_user(G, B)["wallet"] == 500)
    check("items moved", db.inventory_qty(G, A, "moonfish") == 2
          and db.inventory_qty(G, B, "moonfish") == 2)
    check("conservation after trade", totals() == before)

    ok, why = db.execute_trade(G, A, B,
                               giver_items={"coal": 5}, receiver_items={"moonfish": 1},
                               giver_ahc=0, receiver_ahc=100)
    check("two-sided swap succeeds", ok, why)
    check("swap landed both ways",
          db.inventory_qty(G, B, "coal") == 5 and db.inventory_qty(G, A, "coal") == 0
          and db.inventory_qty(G, A, "moonfish") == 3 and db.inventory_qty(G, B, "moonfish") == 1
          and db.get_user(G, A)["wallet"] == 800 and db.get_user(G, B)["wallet"] == 400)
    check("conservation after swap", totals() == before)

    # state changed between proposal and accept: A no longer holds the goods
    ok, why = db.execute_trade(G, A, B,
                               giver_items={"coal": 1}, receiver_items={},
                               giver_ahc=0, receiver_ahc=0)
    check("stale offer refused (item gone)", not ok and db.inventory_qty(G, B, "coal") == 5)
    # insufficient AHC on the receiver side
    ok, why = db.execute_trade(G, A, B,
                               giver_items={}, receiver_items={},
                               giver_ahc=0, receiver_ahc=10_000)
    check("insufficient AHC refused, balances untouched",
          not ok and db.get_user(G, A)["wallet"] == 800 and db.get_user(G, B)["wallet"] == 400)
    # negative / self trade guards
    ok, _ = db.execute_trade(G, A, B, giver_items={}, receiver_items={}, giver_ahc=-5, receiver_ahc=0)
    check("negative AHC refused", not ok)
    ok, _ = db.execute_trade(G, A, A, giver_items={}, receiver_items={}, giver_ahc=1, receiver_ahc=0)
    check("self trade refused", not ok)
    ok, _ = db.execute_trade(G, A, B, giver_items={"moonfish": -1}, receiver_items={}, giver_ahc=0, receiver_ahc=0)
    check("negative item qty refused", not ok)
    check("conservation after all refusals", totals() == before)

    print("== loot rolls + catalog ==")
    from core import loot
    cat = loot.catalog()
    check("catalog covers fish and ores", "moonfish" in cat and "coal" in cat)
    check("catalog entries carry sell prices", all(e["sell_price"] > 0 for e in cat.values()))
    from core.config import CONFIG
    rng = random.Random(42)
    seen = {loot.roll(CONFIG["fishing"]["catches"], rng)["id"] for _ in range(300)}
    check("seeded fishing rolls stay in the table",
          seen <= {c["id"] for c in CONFIG["fishing"]["catches"]} and len(seen) >= 4, str(seen))
    rng2 = random.Random(42)
    again = [loot.roll(CONFIG["fishing"]["catches"], rng2)["id"] for _ in range(10)]
    rng3 = random.Random(42)
    check("same seed, same rolls", again == [loot.roll(CONFIG["fishing"]["catches"], rng3)["id"] for _ in range(10)])
    check("every catch/ore id is in the catalog",
          all(c["id"] in cat for c in CONFIG["fishing"]["catches"])
          and all(o["id"] in cat for o in CONFIG["mining"]["ores"]))

    print("== config wiring ==")
    check("phase 4 enabled", 4 in CONFIG["enabled_phases"])
    check("fishing/mining numbers live in config",
          CONFIG["fishing"]["cooldown_seconds"] > 0 and CONFIG["mining"]["cooldown_seconds"] > 0
          and CONFIG["fishing"]["xp"]["max"] >= CONFIG["fishing"]["xp"]["min"])
    stats = {a["stat"] for a in CONFIG["achievements"]}
    check("phase 4 achievements use real stat columns",
          {"fish_caught", "ores_mined", "trades_done"} <= stats, str(stats))
    kinds = {m["kind"] for m in CONFIG["missions"]["pool"]}
    check("fish/mine mission kinds exist", {"fish", "mine"} <= kinds, str(kinds))
    user = db.get_user(G, A)
    check("new user columns exist", user["fish_caught"] == 0 and user["ores_mined"] == 0
          and user["fish_last"] == 0 and user["mine_last"] == 0)
    check("trades_done counted both completed trades", user["trades_done"] == 2)

    print("== pickaxes: config ladder ==")
    from core import pickaxes
    from core import items as registry
    C = 3003  # a fresh user for the pickaxe storage checks
    ladder = [("pickaxe_wooden", 500, 270, 1.15, 1.1, 25),
              ("pickaxe_stone", 2500, 240, 1.3, 1.25, 50),
              ("pickaxe_iron", 12500, 210, 1.5, 1.45, 100),
              ("pickaxe_golden", 62500, 180, 1.75, 1.7, 200),
              ("pickaxe_diamond", 250000, 150, 2.0, 2.0, 400),
              ("pickaxe_obsidian", 1000000, 120, 2.5, 2.5, 800)]
    shop_by_id = {i["id"]: i for i in CONFIG["shop"]["items"]}
    check("six pickaxe tiers are shop items at ladder prices",
          all(shop_by_id[pid]["price"] == price and shop_by_id[pid]["kind"] == "pickaxe"
              and shop_by_id[pid]["category"] == "Tools"
              for pid, price, *_ in ladder))
    tiers = pickaxes.tiers(CONFIG)
    check("mining.pickaxes carries the stat ladder (cooldown down, XP/luck up)",
          [(t["id"], t["cooldown_seconds"], t["xp_mult"], t["luck"], t["durability"]) for t in tiers]
          == [(pid, cd, xp, luck, dur) for pid, _, cd, xp, luck, dur in ladder])
    check("stats: bare hands are exactly the base rates",
          pickaxes.stats(CONFIG, None) == (CONFIG["mining"]["cooldown_seconds"], 1.0, 1.0))
    check("stats: a tier returns its own numbers",
          pickaxes.stats(CONFIG, tiers[-1]) == (120, 2.5, 2.5))

    print("== pickaxes: luck weights ==")
    ores = CONFIG["mining"]["ores"]
    raw = [o["weight"] for o in ores]
    check("luck 1.0 leaves the ore weights untouched",
          pickaxes.ore_weights(ores, 1.0) == raw)
    scaled = pickaxes.ore_weights(ores, 2.0)
    by_id = {o["id"]: (o, w) for o, w in zip(ores, scaled)}
    check("luck scales only the better half (above the median sell price)",
          all(by_id[i][1] == by_id[i][0]["weight"] for i in ("stone", "coal", "copper_ore", "iron_ore", "silver_ore"))
          and all(by_id[i][1] == by_id[i][0]["weight"] * 2.0 for i in ("gold_ore", "amethyst", "emerald", "ruby", "diamond")),
          str(scaled))
    rngp = random.Random(7)
    check("a lucked roll still lands inside the table",
          loot.roll(ores, rngp, weights=pickaxes.ore_weights(ores, 2.5))["id"] in {o["id"] for o in ores})

    print("== pickaxes: storage, durability, fallback ==")
    check("a fresh member holds no pickaxes", db.get_pickaxes(G, C) == [])
    row = db.add_pickaxe(G, C, "pickaxe_wooden", 25)
    check("first pickaxe starts in hand at full durability",
          row["qty"] == 1 and row["active_uses"] == 25)
    row = db.add_pickaxe(G, C, "pickaxe_wooden", 25)
    check("repeat purchase stacks quantity, in-hand uses untouched",
          row["qty"] == 2 and row["active_uses"] == 25)
    state = db.consume_pickaxe(G, C, "pickaxe_wooden", 25)
    check("a swing costs exactly 1 durability",
          state == {"broke": False, "qty": 2, "active_uses": 24})
    for _ in range(23):
        state = db.consume_pickaxe(G, C, "pickaxe_wooden", 25)
    check("durability counts down to the last use",
          state == {"broke": False, "qty": 2, "active_uses": 1})
    state = db.consume_pickaxe(G, C, "pickaxe_wooden", 25)
    check("at zero it breaks and the spare takes over at full durability",
          state == {"broke": True, "qty": 1, "active_uses": 25})
    for _ in range(25):
        state = db.consume_pickaxe(G, C, "pickaxe_wooden", 25)
    rows = {r["tier_id"]: r for r in db.get_pickaxes(G, C)}
    check("the last break empties the stack and drops the row",
          state == {"broke": True, "qty": 0, "active_uses": 0} and "pickaxe_wooden" not in rows)
    check("consuming from an empty stack is a clean no-op",
          db.consume_pickaxe(G, C, "pickaxe_wooden", 25) == {"broke": False, "qty": 0, "active_uses": 0})
    db.add_pickaxe(G, C, "pickaxe_wooden", 25)
    db.add_pickaxe(G, C, "pickaxe_diamond", 400)
    rows = db.get_pickaxes(G, C)
    check("best owned is the highest tier held, not the biggest stack",
          pickaxes.best_owned(CONFIG, rows)["id"] == "pickaxe_diamond")
    check("best owned is None bare-handed", pickaxes.best_owned(CONFIG, []) is None)

    print("== pickaxes: registry ==")
    tools = registry.search(category="Tools")
    total = len(registry.all_items())
    check("the registry lists the six pickaxes under Tools at shop prices",
          [e["id"] for e in tools] == [pid for pid, *_ in ladder]
          and all(e["buy_price"] == price for e, (_, price, *_) in zip(tools, ladder)))
    rpg_count = len(CONFIG["rpg"]["gear"]) + len(CONFIG["rpg"]["special_items"])
    check("Tools numbers come after the original categories, RPG shelf last",
          [e["number"] for e in tools] == list(range(total - rpg_count - 5, total - rpg_count + 1))
          and registry.by_number(total - rpg_count)["id"] == "pickaxe_obsidian"
          and registry.by_number(total - rpg_count - 6)["category"] == "Mining"
          and registry.by_number(total)["category"] == "RPG")
    check("pickaxes resolve by name and by number like everything else",
          registry.resolve("Obsidian Pickaxe")[0]["id"] == "pickaxe_obsidian"
          and registry.resolve(f"#{total - rpg_count - 5}")[0]["id"] == "pickaxe_wooden"
          and registry.obtain_text(tools[0]) == "Buy in /shop (Tools shelf)")

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
