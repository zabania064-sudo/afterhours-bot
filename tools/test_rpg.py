"""RPG assertion harness: levels/stats, market, rotation, recruitment,
the battle engine and boss effects, the Hero's Diary, the RPG DB layer,
and the item registry's RPG shelf.

Standalone (no pytest in this repo):  python3 tools/test_rpg.py
Uses a throwaway SQLite DB in a temp dir — never the production data/.
Exits non-zero on the first failed guarantee.
"""
import datetime
import random
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import items as registry  # noqa: E402
from core import rpg  # noqa: E402
from core import rpg_battle as rb  # noqa: E402

G, A, B, C = 111, 4001, 4002, 4003  # guild, users A/B/C
PASS = []


def _downed_by_check() -> bool:
    """A lone weak fighter downed by a named enemy: the engine's
    result records who dealt the final blow."""
    weak = rb.party_combatant("Weak", "warrior",
                              {"hp": 10, "atk": 1, "def": 0, "spd": 1, "crit": 0}, 777)
    ogre = rb.enemy_combatant({"name": "Ogre", "slot": 1, "batch": 1, "hp": 500,
                               "atk": 300, "def": 0, "spd": 50, "crit": 0})
    result = rb.run_battle([weak], [ogre], random.Random(11))
    return result["party_hp"][777] == 0 and result["downed_by"].get(777) == "Ogre"


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def approx(a, b, tol=0.01):
    return abs(a - b) <= tol


def main():
    print("== levels & stats ==")
    check("xp_to_next(1) is 150", rpg.xp_to_next(1) == 150)
    check("xp_to_next follows 100 + 45L + 5L^2",
          rpg.xp_to_next(2) == 210 and rpg.xp_to_next(10) == 1050
          and rpg.xp_to_next(49) == 14310)
    check("add_xp exact level-up leaves no progress",
          rpg.add_xp(1, 0, 150) == (2, 0, 1))
    check("add_xp rolls over into the next level's progress",
          rpg.add_xp(1, 100, 200) == (2, 150, 1))
    check("add_xp chains multiple level-ups",
          rpg.add_xp(1, 0, 150 + 210 + 280) == (4, 0, 3))
    check("add_xp at the cap eats all overflow",
          rpg.add_xp(49, 0, 14310 + 99999) == (50, 0, 1)
          and rpg.add_xp(50, 0, 500) == (50, 0, 0))
    check("add_xp ignores negative amounts", rpg.add_xp(1, 10, -50) == (1, 10, 0))

    base_w = rpg.base_stats("warrior", "common")
    check("warrior common base stats are the class block",
          base_w == {"hp": 120, "atk": 14, "def": 10, "spd": 6, "crit": 5}, str(base_w))
    check("rarity scales base stats (legendary assassin x1.8)",
          rpg.base_stats("assassin", "legendary")
          == {"hp": 162, "atk": 32, "def": 11, "spd": 22, "crit": 20})
    grown50 = rpg.grown_stats(base_w, 50)
    check("level-50 warrior grown stats",
          grown50 == {"hp": 590, "atk": 55, "def": 34, "spd": 12, "crit": 9.9}, str(grown50))
    check("level-50 growth is roughly 4-5x level 1",
          4.0 <= grown50["hp"] / base_w["hp"] <= 5.0
          and 3.5 <= grown50["atk"] / base_w["atk"] <= 4.5)
    check("the fruit multiplies the grown base by 1.2",
          rpg.grown_stats(base_w, 1, fruit=1.2)
          == {"hp": 144, "atk": 17, "def": 12, "spd": 7, "crit": 5.0})

    hero = {"class_id": "warrior", "rarity": "common", "level": 1, "fruit": 1.0}
    kit = {"weapon": "rpg_knights_sword", "armor": "rpg_knight_armor",
           "accessory": "rpg_vitality_pendant"}
    plain = rpg.character_stats(hero, kit)
    check("character_stats stacks gear on the grown base",
          plain == {"hp": 170, "atk": 49, "def": 35, "spd": 6, "crit": 5.0, "dmg_pct": 0},
          str(plain))
    buffed = rpg.character_stats(hero, kit, "title_wyvern_hunter")
    check("the worn Wyvern Hunter title adds +5% to every stat",
          buffed == {"hp": 178, "atk": 51, "def": 37, "spd": 6, "crit": 5.0, "dmg_pct": 0},
          str(buffed))
    check("a cosmetic title changes nothing",
          rpg.character_stats(hero, kit, "title_slimebane") == plain)
    check("the Demon's Crown flows through gear stats (atk/crit/dmg_pct)",
          rpg.character_stats(hero, {"accessory": "rpg_demons_crown"})
          == {"hp": 120, "atk": 104, "def": 10, "spd": 6, "crit": 13.0, "dmg_pct": 20})

    t0 = 1_000_000.0
    check("regen: 0 HP stored 20 minutes ago is full again",
          rpg.effective_hp(0, t0, 200, t0 + 20 * 60) == 200.0)
    check("regen: 0 HP stored 10 minutes ago is at ~50%",
          rpg.effective_hp(0, t0, 200, t0 + 10 * 60) == 100.0)
    check("regen stacks on the stored value and caps at max",
          rpg.effective_hp(50, t0, 200, t0 + 10 * 60) == 150.0
          and rpg.effective_hp(250, t0, 200, t0) == 200.0
          and rpg.effective_hp(0, t0, 200, t0 + 999 * 60) == 200.0)
    check("regen rate is a parameter (a guild's /edit value rides in)",
          rpg.effective_hp(0, t0, 200, t0 + 10 * 60, regen_per_minute=0.10) == 200.0
          and rpg.effective_hp(0, t0, 200, t0 + 10 * 60, regen_per_minute=0.0) == 0.0)
    check("party slots unlock at levels 20 and 40",
          [rpg.party_slots(lv) for lv in (1, 19, 20, 39, 40, 50)] == [1, 1, 2, 2, 3, 3])

    print("== the daily market ==")
    day1 = datetime.date(2026, 12, 6)
    board = rpg.market_for_date(day1)
    check("market_for_date is deterministic (same date, identical board)",
          board == rpg.market_for_date(day1))
    check("the 2026-12-06 board is the seeded board",
          board == {"Weapons": 1.11, "Armor": 1.46, "Accessories": 0.75,
                    "Consumables": 1.13, "index": 1.113}, str(board))
    sweep_ok = True
    for offset in range(60):
        m = rpg.market_for_date(day1 + datetime.timedelta(days=offset))
        sweep_ok &= all(0.7 <= m[c] <= 1.5 for c in rpg.MARKET_CATEGORIES)
        sweep_ok &= m["index"] == round(
            sum(m[c] for c in rpg.MARKET_CATEGORIES) / len(rpg.MARKET_CATEGORIES), 3)
    check("every category stays in [0.7, 1.5] and index is the mean (60 days)", sweep_ok)
    check("two different dates give different boards",
          rpg.market_for_date(day1) != rpg.market_for_date(datetime.date(2026, 12, 7)))
    check("market_price applies the category multiplier with rounding",
          rpg.market_price(100, "Weapons", board) == 111
          and rpg.market_price(333, "Armor", board) == 486)
    check("market_price never drops below 1",
          rpg.market_price(10, "Weapons", {"Weapons": 0.01}) == 1)
    narrow = rpg.market_for_date(day1, swing_min=0.9, swing_max=1.2)
    check("market swing bounds are parameters (a guild's /edit values ride in)",
          all(0.9 <= narrow[c] <= 1.2 for c in rpg.MARKET_CATEGORIES)
          and narrow == rpg.market_for_date(day1, swing_min=0.9, swing_max=1.2))

    print("== monthly rotation & ranks ==")
    check("batch_for is anchored on Dec 2026 and wraps after batch 6",
          rpg.batch_for(datetime.datetime(2026, 12, 15)) == 1
          and rpg.batch_for(datetime.datetime(2027, 1, 15)) == 2
          and rpg.batch_for(datetime.datetime(2027, 2, 15)) == 3
          and rpg.batch_for(datetime.datetime(2027, 6, 15)) == 1)
    check("the batch override wins over the calendar",
          rpg.batch_for(datetime.datetime(2026, 12, 15), override=5) == 5)
    check("enemy_for(1, 1) is the template Slime",
          rpg.enemy_for(1, 1) == {"name": "Slime", "slot": 1, "batch": 1, "hp": 30,
                                  "atk": 5, "def": 0, "spd": 6, "crit": 5})
    check("enemy_for(1, 8) is the Ancient Dragon on the T8 template",
          rpg.enemy_for(1, 8) == {"name": "Ancient Dragon", "slot": 8, "batch": 1,
                                  "hp": 800, "atk": 70, "def": 25, "spd": 13, "crit": 5})
    check("enemy_for reskins keep the template stats",
          rpg.enemy_for(2, 4) == {"name": "Mutated Brute", "slot": 4, "batch": 2,
                                  "hp": 110, "atk": 16, "def": 5, "spd": 9, "crit": 5}
          and rpg.enemy_for(3, 7) == {"name": "Death Knight", "slot": 7, "batch": 3,
                                      "hp": 350, "atk": 45, "def": 18, "spd": 12, "crit": 5}
          and rpg.enemy_for(6, 3) == {"name": "Shadow Wolf", "slot": 3, "batch": 6,
                                      "hp": 75, "atk": 12, "def": 3, "spd": 8, "crit": 5})
    check("RANK_BOSS maps every rank to its boss",
          rpg.RANK_BOSS == {"E": "boss_e", "D": "boss_d", "C": "boss_c", "B": "boss_b",
                            "A": "boss_a", "S": "boss_s", "S+": "dragon"})
    check("rank E unlocks at level 1 with no boss gate",
          rpg.rank_unlocked(1, "E", set()) == (True, ""))
    check("rank D is level-gated below 6",
          rpg.rank_unlocked(5, "D", {"boss_e"})[0] is False)
    check("rank D is boss-gated until King Slime falls",
          rpg.rank_unlocked(6, "D", set())[0] is False
          and rpg.rank_unlocked(6, "D", {"boss_e"}) == (True, ""))
    check("rank S+ needs level 41 and the S boss beaten",
          rpg.rank_unlocked(41, "S+", {"boss_e", "boss_d", "boss_c", "boss_b",
                                       "boss_a"})[0] is False
          and rpg.rank_unlocked(41, "S+", {"boss_e", "boss_d", "boss_c", "boss_b",
                                           "boss_a", "boss_s"}) == (True, ""))

    print("== recruitment ==")

    class CommonRng(random.Random):
        """uniform() always lands at 10% of the range: inside the
        common band (0-55) on a normal pull, and inside Rare's slice
        of the renormalized Rare+ pool on a forced pull."""

        def uniform(self, a, b):
            return a + 0.10 * (b - a)

    class RareRng(random.Random):
        """uniform() lands at 89% of the range: the Rare band (83-95)."""

        def uniform(self, a, b):
            return a + 0.89 * (b - a)

    rng = CommonRng(7)
    pity = 0
    pulls_ok = True
    for expected_pity in range(1, 10):
        entry, pity, forced = rpg.roll_recruit(rng, pity)
        pulls_ok &= (entry["rarity"] == "common" and pity == expected_pity
                     and forced is False)
    check("rigged-common pulls stay common and pity climbs 1..9", pulls_ok)
    entry, pity, forced = rpg.roll_recruit(rng, pity)
    check("the 10th dry pull is forced Rare+ and resets pity",
          forced is True and entry["rarity"] in ("rare", "epic", "legendary")
          and pity == 0, f"{entry['rarity']} pity={pity} forced={forced}")
    entry, pity, forced = rpg.roll_recruit(RareRng(3), 5)
    check("a natural Rare+ roll resets pity without being forced",
          entry["rarity"] == "rare" and pity == 0 and forced is False)
    check("dup_exp pays the config values per rarity",
          [rpg.dup_exp(r) for r in ("common", "uncommon", "rare", "epic", "legendary")]
          == [40, 80, 160, 320, 640])
    entry, pity, forced = rpg.roll_recruit(CommonRng(7), 2, pity_pulls=3)
    check("the pity window is a parameter (3 pulls forces the third)",
          forced is True and entry["rarity"] in ("rare", "epic", "legendary") and pity == 0)
    custom_rarities = {name: {**rpg.RARITIES[name], "dup_exp": 7}
                       for name in rpg.RARITIES}
    check("dup_exp reads a passed rarity table (a guild's /edit values ride in)",
          rpg.dup_exp("epic", custom_rarities) == 7
          and rpg.dup_exp("epic") == 320)
    check("vendor hints stage at the lifetime thresholds",
          rpg.hint_line("shopkeeper", 49, 0) == (None, 0)
          and rpg.hint_line("shopkeeper", 50, 0) == (rpg.SHOPKEEPER_HINTS[0], 1)
          and rpg.hint_line("shopkeeper", 79, 1) == (None, 1)
          and rpg.hint_line("shopkeeper", 80, 1) == (rpg.SHOPKEEPER_HINTS[1], 2)
          and rpg.hint_line("blacksmith", 30, 0) == (rpg.BLACKSMITH_HINTS[0], 1)
          and rpg.hint_line("blacksmith", 60, 1) == (rpg.BLACKSMITH_HINTS[1], 2))
    check("Bram's third hint waits at 100 lifetime purchases",
          rpg.hint_line("blacksmith", 99, 2) == (None, 2)
          and rpg.hint_line("blacksmith", 100, 2) == (rpg.BLACKSMITH_HINTS[2], 3)
          and len(rpg.BLACKSMITH_HINTS) == 3)
    check("Bram's sword hint never names the King",
          "Demon King" not in rpg.BLACKSMITH_HINTS[2])

    print("== battle engine ==")

    def member(name, cls, cid, **over):
        stats = {"hp": 2000, "atk": 250, "def": 60, "spd": 25, "crit": 10, "dmg_pct": 0}
        stats.update(over)
        return rb.party_combatant(name, cls, stats, cid)

    party = [member("Warda", "warrior", 101), member("Ash", "assassin", 102),
             member("Mira", "mage", 103)]
    pack = [rb.enemy_combatant(rpg.enemy_for(1, 1)) for _ in range(3)]
    result = rb.run_battle(party, pack, random.Random(123))
    check("a strong party beats a pack of T1 slimes",
          result["winner"] == "party", str(result["winner"]))
    check("the result shape: party_hp keyed by char id, enemies carry dead flags",
          set(result["party_hp"]) == {101, 102, 103}
          and len(result["enemies"]) == 3
          and all(e["dead"] is True and e["hp"] == 0.0 and e["name"] == "Slime"
                  for e in result["enemies"])
          and all(hp > 0 for hp in result["party_hp"].values()))

    mage = rb.party_combatant("Mira", "mage",
                              {"hp": 500, "atk": 100, "def": 5, "spd": 9,
                               "crit": 0, "dmg_pct": 0}, 201)
    dragon = rb.boss_combatant("dragon")
    duel = rb.Battle([mage], [dragon], random.Random(1))
    dealt = duel.deal_damage(mage, dragon, mage.atk, "magic")
    check("Magic Cancel: a mage's spell deals 0 to the dragon",
          dealt == 0.0 and dragon.hp == dragon.max_hp == 800)

    bruiser = rb.party_combatant("Warda", "warrior",
                                 {"hp": 5000, "atk": 100, "def": 10, "spd": 6,
                                  "crit": 0, "dmg_pct": 0}, 202)
    dragon2 = rb.boss_combatant("dragon")
    duel2 = rb.Battle([bruiser], [dragon2], random.Random(5))
    dealt = duel2.deal_damage(bruiser, dragon2, 100, "physical")
    check("Damage Reflect: the attacker loses 30% of the damage dealt",
          dealt > 0 and approx(5000 - bruiser.hp, dealt * 0.30),
          f"dealt={dealt} lost={5000 - bruiser.hp}")

    dummy = rb.party_combatant("Dummy", "warrior",
                               {"hp": 100000, "atk": 600, "def": 10, "spd": 6,
                                "crit": 0, "dmg_pct": 0}, 203)
    dragon3 = rb.boss_combatant("dragon")
    duel3 = rb.Battle([dummy], [dragon3], random.Random(5))
    duel3.deal_damage(dummy, dragon3, 600, "physical")
    check("Dragon Second Phase: below 50% HP its atk_mult rises to 1.3x",
          0 < dragon3.hp_pct <= 0.5 and approx(dragon3.atk_mult, 1.3, tol=1e-9),
          f"hp_pct={dragon3.hp_pct} atk_mult={dragon3.atk_mult}")
    duel3.deal_damage(dummy, dragon3, 10, "physical")
    check("Dragon Second Phase fires only once",
          approx(dragon3.atk_mult, 1.3, tol=1e-9))

    check("dragon_effects() is exactly the 6-effect kit",
          [type(e).__name__ for e in rb.dragon_effects()]
          == ["MagicCancel", "DamageReflect", "LifeDrain", "StunBreath",
              "HPInflation", "DragonSecondPhase"])
    check("king_effects() is exactly the 10-effect kit",
          [type(e).__name__ for e in rb.king_effects()]
          == ["MagicCancel", "DamageReflect", "LifeDrain", "Silence", "Curse",
              "Charm", "Corruption", "SummonAdds", "Enrage", "KingSecondPhase"])

    king = rb.boss_combatant("dk")
    healer = rb.party_combatant("Mira", "mage",
                                {"hp": 500, "atk": 50, "def": 5, "spd": 9,
                                 "crit": 0, "dmg_pct": 0}, 401)
    court = rb.Battle([healer], [king], random.Random(2))
    rb.Silence().turn_start(court, king, 1)
    check("Silence at round 1 sets the mage's silenced to 2", healer.silenced == 2)
    healer.silenced = 0
    rb.Silence().turn_start(court, king, 2)
    check("Silence does not fire on round 2", healer.silenced == 0)

    king.hp = king.max_hp * 0.6
    adds = rb.SummonAdds()
    adds.after_damage(court, king)
    check("SummonAdds at <=66% HP adds exactly 2 Demon Minions",
          len(court.enemies) == 3
          and [e.name for e in court.enemies[1:]] == ["Demon Minion", "Demon Minion"])
    adds.after_damage(court, king)
    check("SummonAdds does not re-add at the same threshold", len(court.enemies) == 3)

    phase = [e for e in king.effects if isinstance(e, rb.KingSecondPhase)][0]
    king.hp = 0.0
    revived = phase.on_death(court, king)
    check("King Second Phase revives him at exactly 50% HP, once",
          revived is True and king.hp == king.max_hp * 0.5 == 1250.0)
    check("King Second Phase's second call returns False, HP untouched",
          phase.on_death(court, king) is False and king.hp == 1250.0)

    def giant(name, side, cls, ref, spd):
        return rb.Combatant(name, side, cls,
                            {"hp": 1000000, "atk": 1, "def": 0, "spd": spd, "crit": 0},
                            ref=ref)

    p1 = giant("P", "party", "warrior", 301, 10)
    e1 = giant("E", "enemy", "monster", (1, 1), 5)
    p1.hp = 999000.0  # party starts a hair under full: the enemy wins the % tiebreak
    capped = rb.run_battle([p1], [e1], random.Random(9))
    check("turn cap: the stalemate ends at round 100, higher HP % (enemy) wins",
          capped["rounds"] == 100 and capped["winner"] == "enemy",
          f"rounds={capped['rounds']} winner={capped['winner']}")
    p2 = giant("P", "party", "warrior", 301, 10)
    e2 = giant("E", "enemy", "monster", (1, 1), 5)
    e2.hp = 999000.0
    capped2 = rb.run_battle([p2], [e2], random.Random(9))
    check("turn cap: with the enemy pre-damaged the party wins the % tiebreak",
          capped2["rounds"] == 100 and capped2["winner"] == "party",
          f"rounds={capped2['rounds']} winner={capped2['winner']}")

    print("== the Hero's Diary ==")

    def snap(**over):
        base = {"slime_kills": 0, "batch2_kills": 0, "batch3_kills": 0,
                "dragon_kills": 0, "knight_sword": False, "knight_armor": False,
                "epic_companion": False}
        base.update(over)
        return base

    check("the slime gate opens at exactly 200 kills",
          rpg.gate_status(snap(slime_kills=199))["slimes"] is False
          and rpg.gate_status(snap(slime_kills=200))["slimes"] is True)
    check("the batch gates open at exactly 150 kills",
          rpg.gate_status(snap(batch2_kills=149))["mutated"] is False
          and rpg.gate_status(snap(batch2_kills=150))["mutated"] is True
          and rpg.gate_status(snap(batch3_kills=150))["undead"] is True)
    check("the dragon gate needs 2 kills",
          rpg.gate_status(snap(dragon_kills=1))["dragon"] is False
          and rpg.gate_status(snap(dragon_kills=2))["dragon"] is True)
    check("the knight_gear gate needs BOTH the sword and the armor",
          rpg.gate_status(snap(knight_sword=True))["knight_gear"] is False
          and rpg.gate_status(snap(knight_armor=True))["knight_gear"] is False
          and rpg.gate_status(snap(knight_sword=True, knight_armor=True))["knight_gear"]
          is True)

    pages = rpg.render_diary(snap())
    check("an untouched reader gets 8 pages, every passage unsealed",
          len(pages) == 8 and all(p["sealed"] is False for p in pages[1:7])
          and all(p["body"] == plain for p, (_, plain, _) in zip(pages[1:7],
                                                                 rpg.DIARY_PASSAGES)))
    check("the final page starts sealed and offers no summon",
          pages[7]["sealed"] is True and pages[7]["can_summon"] is False
          and pages[7]["body"].endswith(rpg.DIARY_FINAL_LINE_SEALED))

    pages = rpg.render_diary(snap(slime_kills=200))
    check("kills before the book: only the slime passage is sealed",
          pages[1]["sealed"] is True and pages[1]["body"] == rpg.DIARY_PASSAGES[0][2]
          and all(p["sealed"] is False for p in pages[2:7])
          and pages[7]["can_summon"] is False)

    full = snap(slime_kills=200, batch2_kills=150, batch3_kills=150, dragon_kills=2,
                knight_sword=True, knight_armor=True, epic_companion=True)
    pages = rpg.render_diary(full)
    check("a complete reader sees every passage sealed",
          all(p["sealed"] is True for p in pages[1:7])
          and all(p["body"] == sealed for p, (_, _, sealed) in zip(pages[1:7],
                                                                    rpg.DIARY_PASSAGES)))
    check("the final line reads plain and the summon opens",
          pages[7]["body"] == rpg.DIARY_FINAL_BODY + "\n\n" + rpg.DIARY_FINAL_LINE_PLAIN
          and pages[7]["sealed"] is False and pages[7]["can_summon"] is True)

    print("== DB layer ==")
    main_id = db.rpg_create_character(G, A, "tomas", "warrior", "common", 120,
                                      is_main=True)
    recruit_id = db.rpg_create_character(G, A, "nyx", "assassin", "epic", 135)
    check("create returns ids and the characters read back",
          main_id > 0 and recruit_id > main_id
          and [r["roster_id"] for r in db.rpg_get_characters(G, A)] == ["tomas", "nyx"])
    row = db.rpg_get_character(main_id)
    check("the main character row carries its fields",
          row["class_id"] == "warrior" and row["rarity"] == "common"
          and row["level"] == 1 and row["xp"] == 0 and row["hp"] == 120
          and row["is_main"] == 1 and row["fruit"] == 1.0)
    check("find/main lookups resolve the right rows",
          db.rpg_find_character(G, A, "nyx")["id"] == recruit_id
          and db.rpg_main_character(G, A)["id"] == main_id
          and db.rpg_find_character(G, A, "nobody") is None)

    check("a fresh party is empty", db.rpg_get_party(G, A) == {})
    db.rpg_set_party_slot(G, A, 2, recruit_id)
    check("party slot set/get", db.rpg_get_party(G, A) == {2: recruit_id})
    db.rpg_set_party_slot(G, A, 3, recruit_id)
    check("a character moving slots leaves the old slot empty",
          db.rpg_get_party(G, A) == {3: recruit_id})
    db.rpg_clear_party_slot(G, A, 3)
    check("party slot clear", db.rpg_get_party(G, A) == {})

    check("a fresh character wears no equipment",
          db.rpg_get_equipment(G, A, main_id) == {})
    db.rpg_set_equipment(G, A, main_id, "weapon", "rpg_iron_sword")
    db.rpg_set_equipment(G, A, main_id, "armor", "rpg_iron_armor")
    check("equipment set/get",
          db.rpg_get_equipment(G, A, main_id)
          == {"weapon": "rpg_iron_sword", "armor": "rpg_iron_armor"})
    db.rpg_set_equipment(G, A, main_id, "weapon", "rpg_steel_sword")
    check("equipment replace in the same slot",
          db.rpg_get_equipment(G, A, main_id)["weapon"] == "rpg_steel_sword")
    db.rpg_set_equipment(G, A, main_id, "weapon", None)
    check("equipment clear with None leaves the other slots",
          db.rpg_get_equipment(G, A, main_id) == {"armor": "rpg_iron_armor"})

    check("an unset cooldown reads 0.0", db.rpg_cooldown_until(G, A, "quest:E") == 0.0)
    db.rpg_set_cooldown(G, A, "quest:E", 1234.5)
    check("cooldown set/read round-trips", db.rpg_cooldown_until(G, A, "quest:E") == 1234.5)
    db.rpg_set_cooldown(G, A, "quest:E", 999.0)
    check("cooldown overwrite wins", db.rpg_cooldown_until(G, A, "quest:E") == 999.0)

    db.rpg_add_kill(G, A, 1, 1, 3)
    db.rpg_add_kill(G, A, 1, 1)
    db.rpg_add_kill(G, A, 1, 2, 2)
    db.rpg_add_kill(G, A, 2, 1, 5)
    check("kill counts: unfiltered total", db.rpg_kill_count(G, A) == 11)
    check("kill counts: filtered by batch",
          db.rpg_kill_count(G, A, batch=1) == 6 and db.rpg_kill_count(G, A, batch=2) == 5
          and db.rpg_kill_count(G, A, batch=3) == 0)
    check("kill counts: filtered by slot",
          db.rpg_kill_count(G, A, slot=1) == 9 and db.rpg_kill_count(G, A, slot=2) == 2)
    check("kill counts: filtered by batch and slot",
          db.rpg_kill_count(G, A, batch=1, slot=1) == 4
          and db.rpg_kill_count(G, A, batch=2, slot=2) == 0)

    check("an unrecorded boss has no record and no last_at",
          db.rpg_boss_record(G, A, "boss_e") is None
          and db.rpg_boss_last_at(G, A, "boss_e") == 0.0)
    check("the first boss kill returns count 1",
          db.rpg_record_boss_kill(G, A, "boss_e") == 1)
    check("the second boss kill returns count 2 and stamps last_at",
          db.rpg_record_boss_kill(G, A, "boss_e") == 2
          and db.rpg_boss_record(G, A, "boss_e")["count"] == 2
          and db.rpg_boss_last_at(G, A, "boss_e") > 0
          and db.rpg_boss_last_at(G, A, "boss_e")
          == db.rpg_boss_record(G, A, "boss_e")["last_at"])

    check("titles: first grant is True, the repeat is False",
          db.rpg_add_title(G, A, "title_slimebane") is True
          and db.rpg_add_title(G, A, "title_slimebane") is False)
    db.rpg_add_title(G, A, "title_dragonslayer")
    check("titles read back in earn order",
          db.rpg_get_titles(G, A) == ["title_slimebane", "title_dragonslayer"])

    state = db.rpg_get_state(G, B)
    check("state defaults: pity 0, diary flags 0, no worn title",
          state["pity"] == 0 and state["diary_owned"] == 0 and state["diary_read"] == 0
          and state["worn_title"] is None and state["vendor_shopkeeper"] == 0
          and state["dk_last_clear"] == 0)
    db.rpg_update_state(G, B, pity=7, diary_owned=1, worn_title="title_hero")
    state = db.rpg_get_state(G, B)
    check("state update round-trips",
          state["pity"] == 7 and state["diary_owned"] == 1
          and state["worn_title"] == "title_hero")

    check("rpg_server: a missing key reads None", db.rpg_server_get(G, "dk_first") is None)
    db.rpg_server_set(G, "dk_first", str(B))
    check("rpg_server set/get round-trips", db.rpg_server_get(G, "dk_first") == str(B))
    db.rpg_server_set(G, "dk_first", str(C))
    check("rpg_server overwrite wins", db.rpg_server_get(G, "dk_first") == str(C))

    db.rpg_update_character(main_id, level=10, xp=50)
    b_main = db.rpg_create_character(G, B, "berta", "warrior", "uncommon", 134,
                                     is_main=True)
    db.rpg_update_character(b_main, level=10, xp=200)
    c_main = db.rpg_create_character(G, C, "orin", "mage", "epic", 128, is_main=True)
    db.rpg_update_character(c_main, level=12, xp=0)
    db.rpg_update_character(recruit_id, level=50, xp=0)  # a recruit must never rank
    board_rows = db.rpg_leaderboard(G)
    check("the leaderboard orders mains by level, then xp, and skips recruits",
          [r["user_id"] for r in board_rows] == [C, B, A]
          and all(r["is_main"] == 1 for r in board_rows),
          str([r["user_id"] for r in board_rows]))

    print("== item registry: the RPG shelf ==")
    reg = registry.registry()
    gear_ids = [g["id"] for g in rpg.CFG["gear"]]
    special_ids = [g["id"] for g in rpg.CFG["special_items"]]
    rpg_ids = gear_ids + special_ids
    check("the registry contains every RPG gear and special item id",
          all(i in reg for i in rpg_ids),
          str([i for i in rpg_ids if i not in reg]))
    sword = registry.get(rpg.SWORD_ITEM)
    check("the Sword of Death sits in the registry as a weapon",
          sword is not None and sword["name"] == "Demon King Sword of Death"
          and sword["emoji"] == "🗡️"
          and rpg.SPECIAL_ITEMS[rpg.SWORD_ITEM]["slot"] == "weapon")
    check("the sword's stats match the spec (ATK +100, CRIT +5, +10% damage)",
          rpg.item_stats(rpg.SWORD_ITEM) == {"atk": 100, "crit": 5, "dmg_pct": 10})
    check("the sword out-cuts every weapon the forge sells",
          all(rpg.item_stats(gid).get("atk", 0) < 100
              for gid, g in rpg.GEAR.items() if g.get("slot") == "weapon"))
    wielder = rb.Combatant("Wielder", "party", "warrior",
                           {"hp": 200, "atk": 50, "def": 0, "spd": 5, "crit": 0}, ref=991)
    dummy = rb.Combatant("Dummy", "enemy", "monster",
                         {"hp": 500, "atk": 5, "def": 0, "spd": 1, "crit": 0}, ref=992)
    drain_battle = rb.Battle([wielder], [dummy], random.Random(7))
    wielder.hp = 100.0
    rb.LifeDrain(rpg.SWORD_DRAIN_PCT).damage_dealt(
        drain_battle, wielder, dummy, 200, "physical")
    check("Death's Drain heals the wielder for 15% of damage dealt",
          approx(wielder.hp, 130.0))
    check("RPG entries sit in the RPG category and are not tradeable",
          all(reg[i]["category"] == "RPG" and reg[i]["tradeable"] is False
              for i in rpg_ids))
    check("pre-existing items are untouched: personal_role is #1 and tradeable",
          reg["personal_role"]["number"] == 1 and reg["personal_role"]["tradeable"] is True)
    non_rpg = sum(1 for i in reg if i not in rpg_ids)
    check("the registry grew by exactly len(gear) + len(special_items)",
          len(reg) - non_rpg == len(gear_ids) + len(special_ids),
          f"total={len(reg)} non_rpg={non_rpg} expected_growth={len(rpg_ids)}")

    check("fortune gate: a dominant party gets 5 faces",
          rpg.quest_win_faces(300, 100, 0) == 5)
    check("fortune gate: an even match gets 4 faces",
          rpg.quest_win_faces(100, 100, 0) == 4)
    check("fortune gate: a stretched party gets 3 faces",
          rpg.quest_win_faces(70, 100, 0) == 3)
    check("fortune gate: an outmatched party gets 2 faces",
          rpg.quest_win_faces(40, 100, 0) == 2)
    check("fortune gate: each defeat adds a face",
          rpg.quest_win_faces(100, 100, 1) == 5)
    check("fortune gate: defeats stack to a guaranteed clear at 6",
          rpg.quest_win_faces(40, 100, 4) == 6)
    check("fortune gate: faces never exceed 6",
          rpg.quest_win_faces(300, 100, 9) == 6)

    print("== the Guild Hall ==")
    hall_day = datetime.date(2026, 12, 6)
    check("guild_hall_for is deterministic for the same day",
          rpg.guild_hall_for(hall_day) == rpg.guild_hall_for(hall_day)
          and rpg.guild_hall_for(hall_day, 3) == rpg.guild_hall_for(hall_day, 3))
    sweep = [rpg.guild_hall_for(hall_day + datetime.timedelta(days=o))
             for o in range(60)]
    check("the hall changes across days: both speakers and several lines in 60 days",
          len({x[0] for x in sweep}) == 2 and len({x[2] for x in sweep}) >= 5,
          f"speakers={sorted({x[0] for x in sweep})} lines={len({x[2] for x in sweep})}")
    check("guild hall stages map batch 1/2/3, capped at 3",
          rpg.guild_hall_stage(datetime.datetime(2026, 12, 15)) == 1
          and rpg.guild_hall_stage(datetime.datetime(2027, 1, 15)) == 2
          and rpg.guild_hall_stage(datetime.datetime(2027, 2, 15)) == 3
          and rpg.guild_hall_stage(datetime.datetime(2027, 4, 15)) == 3)
    check("a diary owner always finds the master on duty",
          all(rpg.guild_hall_for(hall_day, sealed)[0] == "guildmaster"
              for sealed in (0, 1, 2, 3, 4, 5, 6)))
    check("the progress line counts sealed passages",
          "2 of its six pages" in rpg.guild_hall_for(hall_day, 2)[2]
          and "5 pages sealed" in rpg.guild_hall_for(hall_day, 5)[2]
          and "Every page sealed" in rpg.guild_hall_for(hall_day, 6)[2]
          and "still speaks in words" in rpg.guild_hall_for(hall_day, 0)[2])
    hall_texts = [line for pool in list(rpg.GUILD_MASTER_LINES.values())
                  + list(rpg.CLERK_LINES.values()) for line in pool]
    hall_texts += [rpg.guild_master_progress_line(n) for n in range(7)]
    hall_texts.append(rpg.REGISTRATION_LINE)
    check("no guild hall line names the Demon King",
          all("Demon King" not in t for t in hall_texts))
    check("no guild hall line carries an em-dash",
          all("—" not in t for t in hall_texts))
    check("the registration line is Grimm's pick",
          "last page blank" in rpg.REGISTRATION_LINE)

    # ---- Amendment J: the RPG channel + Adventurer role settings ----
    from core import settings as settings_mod
    from cogs.admin import settings_lines
    check("the RPG channel and role are /edit-able",
          "rpg_channel_id" in settings_mod.EDITABLE
          and "rpg_role_id" in settings_mod.EDITABLE)
    base_cfg = settings_mod.cfg_for(G)
    check("both default to unset (the adventure runs anywhere)",
          base_cfg.get("rpg_channel_id") is None and base_cfg.get("rpg_role_id") is None)
    db.set_override(G, "rpg_channel_id", "424242")
    db.set_override(G, "rpg_role_id", "434343")
    set_cfg = settings_mod.cfg_for(G)
    check("overrides resolve to the saved IDs",
          set_cfg["rpg_channel_id"] == 424242 and set_cfg["rpg_role_id"] == 434343)
    rpg_lines = settings_lines(set_cfg, db.get_overrides(G), "RPG")
    check("both show in the /settings RPG section",
          any("RPG channel" in line for line in rpg_lines)
          and any("Adventurer role" in line for line in rpg_lines))
    db.clear_override(G, "rpg_channel_id")
    db.clear_override(G, "rpg_role_id")

    # ---- Amendments H + I: the death die, causes, resurrection ----
    print("== death & resurrection ==")
    check("the death die kills on the bottom face only",
          rpg.death_roll_kills(1) and not any(rpg.death_roll_kills(r) for r in (2, 3, 4, 5, 6)))
    check("the return is five hours after the death, never negative",
          rpg.death_returns_in(1000.0, 1000.0) == rpg.RESURRECT_SECONDS
          and rpg.death_returns_in(1000.0, 1000.0 + rpg.RESURRECT_SECONDS) == 0
          and rpg.RESURRECT_SECONDS == 5 * 3600)
    check("the quest cause pool holds 15 lines, all templated with the killer",
          len(rpg.QUEST_DEATH_CAUSES) == 15
          and all("{enemy}" in line for line in rpg.QUEST_DEATH_CAUSES))
    check("a quest cause fills the killer's name in",
          "Slime" in rpg.quest_death_cause(random.Random(3), "Slime"))
    check("the King's pool holds 30 causes",
          len(rpg.KING_DEATH_CAUSES) == 30)
    drawn = rpg.king_death_causes(random.Random(5), 12)
    check("a wave's causes never repeat while the pool can supply them",
          len(drawn) == 12 and len(set(drawn)) == 12)
    check("a downed party member's killer is recorded by the engine",
          _downed_by_check())
    from types import SimpleNamespace
    import time as _time
    from cogs.rpg import RPG as RPGCog
    cog = RPGCog(SimpleNamespace())
    member_a = SimpleNamespace(id=A, display_name="Ash")
    db.rpg_create_character(G, A, "main", "warrior", "common", 120.0, is_main=True)
    hero_row = db.rpg_main_character(G, A)
    fighters = [{"row": hero_row, "name": "Ash"}]
    result = {"party_hp": {hero_row["id"]: 0.0}, "downed_by": {hero_row["id"]: "Slime"}}

    class RiggedRng:
        def __init__(self, roll):
            self.roll = roll

        def randint(self, lo, hi):
            return self.roll

        def choice(self, seq):
            return seq[0]

    lines = cog._roll_deaths(G, A, fighters, result, RiggedRng(1), "Slime")
    dead_row = db.rpg_get_character(hero_row["id"])
    check("a bottom-face roll kills: died_at stamps and the cause names the killer",
          dead_row["died_at"] > 0 and len(lines) == 1 and "Slime" in lines[0])
    check("no report line ever mentions the die or the roll",
          "die" not in lines[0].lower() and "roll" not in lines[0].lower())
    still = cog._revive_due(G, A)
    check("a fresh death stays dead, with the clock running",
          hero_row["id"] in still and still[hero_row["id"]] > 4 * 3600)
    refused = cog.assemble_party(G, member_a)[1]
    check("a dead main cannot assemble a party",
          refused is not None and "dead" in refused.lower())
    db.rpg_update_character(hero_row["id"],
                            died_at=_time.time() - rpg.RESURRECT_SECONDS - 5)
    cog._revive_due(G, A)
    revived = db.rpg_get_character(hero_row["id"])
    check("after five hours the character returns at full health",
          revived["died_at"] == 0 and revived["hp"] > 0)
    fighters2, refusal2 = cog.assemble_party(G, member_a)
    check("the returned character fights again", refusal2 is None and len(fighters2) == 1)
    db.rpg_create_character(G, B, "main", "mage", "common", 85.0, is_main=True)
    mage_row = db.rpg_main_character(G, B)
    lines = cog._roll_deaths(G, B, [{"row": mage_row, "name": "Bee"}],
                             {"party_hp": {mage_row["id"]: 0.0}, "downed_by": {}},
                             RiggedRng(4), "Wild Goblin")
    check("any other face is a knockout: no death, no lines",
          lines == [] and db.rpg_get_character(mage_row["id"])["died_at"] == 0)

    # ---- Amendments D/E/F: gates, windows, lockouts, Fury ----
    print("== the endgame clocks ==")
    W = rpg.WINDOW_SECONDS
    L = rpg.LOCKOUT_SECONDS
    check("a fresh gate is ready, with no clock running",
          rpg.window_status(0, 0, 1000.0) == ("ready", 0.0))
    status, left = rpg.window_status(1000.0, 0, 1000.0 + W - 60)
    check("inside the window it reads open, with the time left",
          status == "open" and abs(left - 60) < 1)
    status, left = rpg.window_status(1000.0, 0, 1000.0 + W + 60)
    check("a lapsed window reads as its lockout",
          status == "locked" and abs(left - (L - 60)) < 1)
    check("after window + lockout the gate is ready again",
          rpg.window_status(1000.0, 0, 1000.0 + W + L + 1) == ("ready", 0.0))
    check("a stamped lockout wins over everything",
          rpg.window_status(0, 5000.0, 1000.0) == ("locked", 4000.0))
    check("the lockout span matches the farm cooldown (60 days)",
          L == 60 * 86400 and W == 3 * 86400)
    G2 = 222
    cog._set_fury(G2, 3)
    check("fury round-trips through the server store", cog._fury(G2) == 3)
    cog._set_fury(G2, 99)
    check("fury caps at five stacks", cog._fury(G2) == 5)
    cog._set_fury(G2, 0)
    full = {"slime_kills": 999, "batch2_kills": 999, "batch3_kills": 999,
            "dragon_kills": 9, "knight_sword": True, "knight_armor": True,
            "epic_companion": True}
    empty = {"slime_kills": 0, "batch2_kills": 0, "batch3_kills": 0,
             "dragon_kills": 0, "knight_sword": False, "knight_armor": False,
             "epic_companion": False}
    cog.diary_snapshot = lambda g, u: full if u == A else empty
    check("an unprepared reader is offered the ruins",
          cog.diary_action(G2, B) == "ruins")
    check("the first prepared reader is offered the Opening",
          cog.diary_action(G2, A) == "opening")
    db.rpg_server_set(G2, "opening_done", "1")
    check("once the way stands open, a prepared reader opens their own gate",
          cog.diary_action(G2, A) == "open_gate")
    db.rpg_update_state(G2, A, gate_open=1)
    check("an open gate offers the challenge itself",
          cog.diary_action(G2, A) == "challenge")
    db.rpg_update_state(G2, A, dk_window_start=100.0)
    db.rpg_update_state(G2, B, dk_window_start=100.0, dk_lockout_until=999.0)
    db.rpg_close_all_windows(G2)
    closed_a = db.rpg_get_state(G2, A)
    closed_b = db.rpg_get_state(G2, B)
    check("the purge closes every window and lockout in the guild",
          closed_a["dk_window_start"] == 0 and closed_b["dk_window_start"] == 0
          and closed_b["dk_lockout_until"] == 0)
    check("the empty desk line never names the King",
          "Demon King" not in rpg.EMPTY_DESK_LINE)

    # ---- Amendments F/G/I/J: the King's calendar and his waves ----
    print("== the attack calendar ==")
    D = datetime.date
    check("attack days land on the 1st of every second month from the breakout",
          rpg.is_attack_day(D(2027, 2, 1)) and rpg.is_attack_day(D(2027, 4, 1))
          and rpg.is_attack_day(D(2028, 2, 1)) and not rpg.is_attack_day(D(2027, 3, 1))
          and not rpg.is_attack_day(D(2027, 2, 2)) and not rpg.is_attack_day(D(2026, 2, 1)))
    check("the next attack day resolves across the cycle",
          rpg.next_attack_day(D(2027, 1, 20)) == D(2027, 2, 1)
          and rpg.next_attack_day(D(2027, 2, 1)) == D(2027, 2, 1)
          and rpg.next_attack_day(D(2027, 2, 2)) == D(2027, 4, 1))
    check("the phases walk sealed -> omen -> attack -> loose, and purge ends it",
          rpg.king_phase(D(2027, 1, 24), False) == "sealed"
          and rpg.king_phase(D(2027, 1, 25), False) == "omen"
          and rpg.king_phase(D(2027, 1, 31), False) == "omen"
          and rpg.king_phase(D(2027, 2, 1), False) == "attack"
          and rpg.king_phase(D(2027, 2, 2), False) == "loose"
          and rpg.king_phase(D(2027, 3, 24), False) == "loose"
          and rpg.king_phase(D(2027, 3, 25), False) == "omen"
          and rpg.king_phase(D(2027, 2, 1), True) == "purged")
    check("omen monsters scale with Fury, from 1.3x to 1.7x",
          approx(rpg.omen_stat_multiplier(0), 1.3)
          and approx(rpg.omen_stat_multiplier(5), 1.7))
    calm = [rpg.strike_outcome(random.Random(1000 + i), 1, 0) for i in range(400)]
    storm = [rpg.strike_outcome(random.Random(2000 + i), 5, 5) for i in range(400)]
    check("wave outcomes stay inside {0, 1, 2, all}",
          all(o in (0, 1, 2, -1) for o in calm + storm))
    check("a calm first wave spares most parties; a furious fifth does not",
          calm.count(0) / len(calm) > 0.55 and storm.count(0) / len(storm) < 0.25)
    check("corpse sprites exist for all three classes",
          all((Path(__file__).resolve().parent.parent / "assets" / f"{c}_corpse.png").exists()
              for c in ("warrior", "assassin", "mage")))
    G3 = 333
    db.rpg_create_character(G3, A, "main", "warrior", "common", 120.0, is_main=True)
    db.rpg_create_character(G3, B, "main", "mage", "common", 85.0, is_main=True)

    class WaveRng:
        """Every roll lands in the heaviest bucket: the wave takes all."""

        def uniform(self, lo, hi):
            return hi - 0.001

        def sample(self, seq, k):
            return list(seq[:k])

        def shuffle(self, seq):
            pass

        def choice(self, seq):
            return seq[0]

    fallen, stats = cog._strike_wave(G3, 5, WaveRng())
    check("a heaviest wave fells every standing party, causes attached",
          stats["deaths"] == 2 and stats["wiped"] and set(fallen) == {A, B}
          and all(len(entries) == 1 and entries[0][2] in rpg.KING_DEATH_CAUSES
                  for entries in fallen.values()))
    check("the struck mains are dead in the store",
          db.rpg_main_character(G3, A)["died_at"] > 0
          and db.rpg_main_character(G3, B)["died_at"] > 0)
    fallen2, stats2 = cog._strike_wave(G3, 5, WaveRng())
    check("a later wave cannot strike the already dead",
          stats2["deaths"] == 0 and fallen2 == {})

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
