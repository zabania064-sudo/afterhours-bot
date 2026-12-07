"""After Hours RPG — pure game logic (no Discord, no DB).

Definitions live in config.json under "rpg" (roster, gear, enemy
templates and monthly skin batches, rank bands, bosses, titles); this
module is the math over them: levels, stats, the daily market, the
monthly rotation, recruitment rolls, and the worn book's rendering.
Everything here takes plain values and returns plain values so the
test harness can drive it with fixed seeds, like the rest of the bot.
"""
import datetime
import random

from core.config import CONFIG

CFG = CONFIG["rpg"]
CODE = CONFIG["currency_code"]

CLASSES = CFG["classes"]
RARITIES = CFG["rarities"]
ROSTER = {c["id"]: c for c in CFG["roster"]}
GEAR = {g["id"]: g for g in CFG["gear"]}
SPECIAL_ITEMS = {g["id"]: g for g in CFG["special_items"]}
TEMPLATES = CFG["templates"]          # index 0..7 = slots T1..T8
BATCHES = CFG["batches"]               # 6 monthly skin batches
RANKS = CFG["ranks"]
RANK_ORDER = ["E", "D", "C", "B", "A", "S", "S+"]
BOSSES = CFG["bosses"]
TITLES = CFG["titles"]
MARKET_CATEGORIES = ["Weapons", "Armor", "Accessories", "Consumables"]

LEVEL_CAP = 50
SLOT2_LEVEL = 20
SLOT3_LEVEL = 40
REGEN_PER_MINUTE = 0.05                # of max HP, out of combat
PITY_PULLS = 10                        # a Rare+ is guaranteed within this many pulls

# Diary gate thresholds (Amendment A §6 / Amendment B passages).
GATE_SLIMES = 200        # batch 1, slot T1
GATE_BATCH2 = 150        # any kills in the month-2 batch
GATE_BATCH3 = 150        # any kills in the month-3 batch
GATE_DRAGONS = 2         # any T8, any batch

DIARY_ITEM = "rpg_heros_diary"
FRUIT_ITEM = "rpg_fruit_yggdrasil"
CROWN_ITEM = "rpg_demons_crown"
SWORD_ITEM = "rpg_demon_king_sword"
SWORD_DRAIN_PCT = 0.15   # Death's Drain: heal 15% of damage dealt
KNIGHT_SWORD = "rpg_knights_sword"
KNIGHT_ARMOR = "rpg_knight_armor"

# Vendor hint thresholds: cumulative lifetime purchases AT that vendor.
# Bram's third stage (100) teases the sword the crown's owner carried;
# he never names the King, same as his Crown lines (Amendment E).
HINT_THRESHOLDS = {"shopkeeper": (50, 80), "blacksmith": (30, 60, 100)}
SHOPKEEPER_HINTS = [
    "Did you know there's a fruit that can make you almost immortal?",
    "Aye, that fruit. They say it can cure anything, and grant you strength "
    "beyond measure. Too bad no one knows where it is.",
]
BLACKSMITH_HINTS = [
    "They say the old hero walked off that battlefield with something on his head. "
    "No forge has seen the like of it since.",
    "Whatever that crown was, no hammer made it. Some things aren't forged. They're taken.",
    "You ever ask yourself what he carried, the one who wore that crown? A sword. "
    "Black as a shut door. My grandfather's master saw it once, from a wall, "
    "and would not speak for a day.",
]
VENDOR_HINTS = {"shopkeeper": SHOPKEEPER_HINTS, "blacksmith": BLACKSMITH_HINTS}
VENDOR_NAMES = {"shopkeeper": "Marlow", "blacksmith": "Bram"}


# ---------- death & resurrection (Amendments G, H, I) ----------

# Every death, from any source, ends the same way: the character
# returns on their own after five hours, at full health. No fee, no
# item, no command. Until then they are dead: out of the party, no
# regen, cannot quest, and cannot be struck again.
RESURRECT_SECONDS = 5 * 3600

# The death die: a hidden d6 rolled for every character who ends a
# quest or boss fight at 0 HP, win or lose. The bottom face kills;
# anything else is an ordinary knockout. Like the fortune die, the
# roll itself is never shown to players.
DEATH_DIE_FACES = 6
DEATH_DIE_KILL_FACE = 1


def death_roll_kills(roll: int) -> bool:
    """True when a death-die roll takes the character, not just the
    fight. Bottom face only at the shipped tuning."""
    return roll <= DEATH_DIE_KILL_FACE


def death_returns_in(died_at: float, now: float) -> float:
    """Seconds until a dead character returns (0 when already due)."""
    return max(0.0, died_at + RESURRECT_SECONDS - now)


# Quest and boss deaths draw from this pool, templated with the
# killer: the enemy who dealt the final blow, or the encounter's
# lead enemy when no blow is recorded (Amendment I).
QUEST_DEATH_CAUSES = [
    "was slain by {enemy}.",
    "picked a fight with {enemy} and lost the argument.",
    "underestimated {enemy}. Once.",
    "was last seen charging {enemy} alone.",
    "tripped mid-fight with {enemy}. It was enough.",
    "tried to pet {enemy}.",
    "brought the wrong weapon for {enemy}.",
    "took a critical hit from {enemy} and simply lay down.",
    "forgot to heal before {enemy}.",
    "died as they lived: pulling {enemy} first.",
    "was ambushed by {enemy} during a water break.",
    "looked at {enemy} wrong. {enemy} took it personally.",
    "held the line against {enemy} so the others could run.",
    "stood between {enemy} and the party. Once was enough.",
    "was found face-down after {enemy}, cause of death: {enemy}.",
]

# The Demon King's deaths are public theater: his own pool, half
# grim, half not (Amendment G). Drawn without repeats inside a wave
# where the pool allows.
KING_DEATH_CAUSES = [
    "was unmade by the Demon King's gaze.",
    "charged the Demon King and did not come back.",
    "was crushed beneath the Demon King's heel.",
    "heard the Demon King speak their name. Once.",
    "was split from shadow to soul by the black sword.",
    "stood their ground. The ground lost.",
    "was erased by a wave of the Demon King's hand.",
    "burned in hellfire meant for the whole realm.",
    "took a blow aimed at the guild hall.",
    "was found afterwards, kneeling, turned to ash.",
    "died buying the rest of the party ten more seconds.",
    "was unraveled by the Demon King's curse.",
    "met the Demon King's second phase. Briefly.",
    "was struck down mid-prayer.",
    "forgot what fear was for. The Demon King reminded them.",
    "tried to parley with the Demon King.",
    "asked the Demon King for a rematch. Got it.",
    "brought a wooden sword to a Demon King fight.",
    "was last seen looting during the apocalypse.",
    "taunted the Demon King. The Demon King accepted.",
    "died doing a kickflip over the Demon King. Almost landed it.",
    "tried to recruit the Demon King. He declined.",
    "mistook the Demon King's attack for a light show.",
    "was AFK at the worst possible time.",
    "rolled a natural 1 against the Demon King.",
    "tried to sell the Demon King a potion.",
    "said \"he can't hit all of us.\" He could.",
    "challenged the Demon King to a dance-off. Lost catastrophically.",
    "attempted to hug the Demon King.",
    "was using the Demon King's shadow for cover.",
]


# ---------- the endgame clocks (Amendments D, E, F) ----------

# A prepared player's first attempt opens their own 3-day window of
# unlimited attempts. A window that lapses with no clear locks that
# player out for 2 months (the same span as the farm cooldown), then
# a fresh window may start. Preparation is never redone: the gates,
# once sealed for a player, stay sealed through windows and lockouts.
WINDOW_SECONDS = 3 * 86400
LOCKOUT_SECONDS = 60 * 86400

# Fury: unprepared ruins attempts feed the King, one stack each,
# never more than five. It deepens the omen and the attack; only
# the purge resets it to zero. No player-facing copy names it.
FURY_MAX = 5


def window_status(window_start: float, lockout_until: float,
                  now: float) -> tuple[str, float]:
    """A prepared player's gate clock: ("open", window seconds left),
    ("locked", lockout seconds left), or ("ready", 0) when a fresh
    window may start. Pure derivation from the stored fields, so a
    lapsed window reads as its lockout with no lazy writes."""
    if lockout_until and lockout_until > now:
        return "locked", lockout_until - now
    if window_start:
        if now - window_start < WINDOW_SECONDS:
            return "open", window_start + WINDOW_SECONDS - now
        lock_end = window_start + WINDOW_SECONDS + LOCKOUT_SECONDS
        if now < lock_end:
            return "locked", lock_end - now
    return "ready", 0.0


# ---------- the King's calendar (Amendments E + F) ----------

# The outer seal fails when the undead month opens: 2027-02-01.
# From that day he attacks every two months (2027-02-01, 04-01,
# 06-01, ...), each attack preceded by its 7-day omen week, until
# the first purge ends the cycle for good. The attack itself lands
# at 20:00 Asia/Manila on the attack day: five waves, two minutes
# apart, then he withdraws on his own.
BREAKOUT_DAY = datetime.date(2027, 2, 1)
ATTACK_HOUR_MANILA = 20
ATTACK_WAVES = 5

# The omen week is a juiced, dangerous week, not a debuff: the
# market swings wide, monsters spawn stronger, and quests pay half
# again as much. Fury deepens the monsters further.
OMEN_SWING = (0.5, 1.9)
OMEN_PAY_MULTIPLIER = 1.5


def is_attack_day(day: datetime.date) -> bool:
    """The 1st of every second month from the breakout, forever."""
    months = (day.year - BREAKOUT_DAY.year) * 12 + (day.month - BREAKOUT_DAY.month)
    return day.day == 1 and months >= 0 and months % 2 == 0


def next_attack_day(day: datetime.date) -> datetime.date:
    """The first attack day on or after `day`."""
    year, month = day.year, day.month
    for _ in range(26):
        months = (year - BREAKOUT_DAY.year) * 12 + (month - BREAKOUT_DAY.month)
        if months >= 0 and months % 2 == 0:
            candidate = datetime.date(year, month, 1)
            if candidate >= day:
                return candidate
        month += 1
        if month == 13:
            year, month = year + 1, 1
    raise AssertionError("no attack day within two years")


def king_phase(day: datetime.date, purged: bool) -> str:
    """Where the world stands on `day`: "purged" (the farm era),
    "attack" (an attack day), "omen" (the 7 days before an attack),
    "loose" (he is out, between events), or "sealed" (before the
    breakout, outside the first omen)."""
    if purged:
        return "purged"
    if is_attack_day(day):
        return "attack"
    upcoming = next_attack_day(day)
    if (upcoming - day).days <= 7:
        return "omen"
    return "loose" if day >= BREAKOUT_DAY else "sealed"


def omen_stat_multiplier(fury: int) -> float:
    """How much stronger omen-week monsters spawn, Fury included."""
    return 1.3 + 0.08 * max(0, min(FURY_MAX, fury))


def strike_outcome(rng, wave: int, fury: int) -> int:
    """How many of one player's party a wave takes: 0, 1, 2, or
    ALL (-1). Later waves and Fury push the weights heavier, until
    a full server wipe is honestly possible by wave 5. A player
    with no one left standing cannot be struck further — the dead
    are already dead."""
    zero = max(5, 70 - 12 * (wave - 1) - 6 * fury)
    one = 22
    two = 6 + 4 * (wave - 1) + 2 * fury
    everyone = 2 + 4 * (wave - 1) + 3 * fury
    roll = rng.uniform(0, zero + one + two + everyone)
    if roll < zero:
        return 0
    if roll < zero + one:
        return 1
    if roll < zero + one + two:
        return 2
    return -1


def quest_death_cause(rng, enemy_name: str) -> str:
    """One quest-pool cause with the killer's name filled in."""
    return rng.choice(QUEST_DEATH_CAUSES).format(enemy=enemy_name)


def king_death_causes(rng, count: int) -> list[str]:
    """`count` causes from the King's pool, without repeats while
    the pool can supply them (a wave's kill feed never tells the
    same joke twice)."""
    pool = list(KING_DEATH_CAUSES)
    rng.shuffle(pool)
    return [pool[i % len(pool)] for i in range(count)]


# ---------- levels & stats ----------

def xp_to_next(level: int) -> int:
    """Character XP needed to go from `level` to level + 1."""
    return 100 + 45 * level + 5 * level * level


def quest_win_faces(party_power: float, enemy_power: float, loss_streak: int) -> int:
    """The quest fortune gate (Grimm, 2026-12-06): how many faces of
    a hidden d6 a won quest fight needs to actually clear. Stats tilt
    the die: a dominant party starts at 5 faces, an even match at 4,
    a stretched party at 3, an outmatched one at 2. Every consecutive
    defeat at the rank adds a face, so the win is guaranteed by the
    time the count reaches 6. Quests only; boss fights never roll."""
    if enemy_power <= 0:
        base = 5
    else:
        ratio = party_power / enemy_power
        if ratio >= 1.5:
            base = 5
        elif ratio >= 0.9:
            base = 4
        elif ratio >= 0.6:
            base = 3
        else:
            base = 2
    return max(1, min(6, base + max(0, loss_streak)))


def add_xp(level: int, xp: int, amount: int) -> tuple[int, int, int]:
    """Add XP; returns (new_level, new_xp_progress, levels_gained).
    XP progress is stored per-level (not cumulative); the cap eats any
    overflow so a level-50 character just stays full."""
    gained = 0
    xp += max(0, amount)
    while level < LEVEL_CAP and xp >= xp_to_next(level):
        xp -= xp_to_next(level)
        level += 1
        gained += 1
    if level >= LEVEL_CAP:
        xp = 0
    return level, xp, gained


def base_stats(class_id: str, rarity: str) -> dict:
    """A character's level-1 stats: the class block scaled by rarity."""
    base = CLASSES[class_id]
    mult = RARITIES[rarity]["mult"]
    return {
        "hp": round(base["hp"] * mult),
        "atk": round(base["atk"] * mult),
        "def": round(base["def"] * mult),
        "spd": round(base["spd"] * mult),
        "crit": base["crit"],
    }


def grown_stats(base: dict, level: int, fruit: float = 1.0) -> dict:
    """Stats at a level: per-level growth as a % of base (HP +8, ATK +6,
    DEF +5, SPD +2, CRIT +0.1 flat). `fruit` is the permanent base
    multiplier from the Fruit of Yggdrasil (1.2 once eaten)."""
    steps = max(0, level - 1)
    return {
        "hp": round(base["hp"] * fruit * (1 + 0.08 * steps)),
        "atk": round(base["atk"] * fruit * (1 + 0.06 * steps)),
        "def": round(base["def"] * fruit * (1 + 0.05 * steps)),
        "spd": round(base["spd"] * fruit * (1 + 0.02 * steps)),
        "crit": round(base["crit"] + 0.1 * steps, 1),
    }


def item_stats(item_id: str) -> dict:
    """The stat block of a gear or special item ({} for non-gear)."""
    entry = GEAR.get(item_id) or SPECIAL_ITEMS.get(item_id) or {}
    return dict(entry.get("stats", {}))


def gear_stats(equipment: dict) -> dict:
    """Sum the stats of a character's worn gear (slot -> item_id)."""
    total = {"hp": 0, "atk": 0, "def": 0, "spd": 0, "crit": 0, "dmg_pct": 0}
    for item_id in equipment.values():
        for key, value in item_stats(item_id).items():
            total[key] = total.get(key, 0) + value
    return total


def title_buff(worn_title: str | None) -> dict:
    """The buff of the one worn title: {"stat_pct", "exp_pct", "dmg_pct"}
    (missing keys read as 0). Titles below the top tier are cosmetic."""
    if not worn_title:
        return {}
    return dict(TITLES.get(worn_title, {}).get("buff", {}))


def character_stats(char: dict, equipment: dict, worn_title: str | None = None) -> dict:
    """A character's full battle stats: grown base + gear, with the
    worn title's party-wide stat % applied last. `char` needs class_id,
    rarity, level and fruit (a db row works). Returns max stats plus
    dmg_pct (extra damage against entities, from gear/title)."""
    stats = grown_stats(base_stats(char["class_id"], char["rarity"]),
                        char["level"], char["fruit"])
    gear = gear_stats(equipment)
    buff = title_buff(worn_title)
    stat_pct = 1 + buff.get("stat_pct", 0) / 100
    out = {
        "hp": round((stats["hp"] + gear["hp"]) * stat_pct),
        "atk": round((stats["atk"] + gear["atk"]) * stat_pct),
        "def": round((stats["def"] + gear["def"]) * stat_pct),
        "spd": round((stats["spd"] + gear["spd"]) * stat_pct),
        "crit": stats["crit"] + gear["crit"],
        "dmg_pct": gear["dmg_pct"] + buff.get("dmg_pct", 0),
    }
    return out


def effective_hp(stored_hp: float, hp_at: float, max_hp: int, now: float,
                 regen_per_minute: float = REGEN_PER_MINUTE) -> float:
    """Current HP with out-of-combat regen folded in: `regen_per_minute`
    of max HP per minute since the stored value was written (5% at the
    shipped default), capped at max. The cog passes the guild's rate."""
    if stored_hp >= max_hp:
        return float(max_hp)
    minutes = max(0.0, (now - hp_at) / 60.0)
    return min(float(max_hp), stored_hp + regen_per_minute * max_hp * minutes)


def party_slots(main_level: int) -> int:
    """How many party slots a main character's level unlocks (the main
    character plus teammates): slot 2 at 20, slot 3 at 40."""
    return 1 + (1 if main_level >= SLOT2_LEVEL else 0) + (1 if main_level >= SLOT3_LEVEL else 0)


# ---------- the daily market ----------

def market_for_date(day: datetime.date, swing_min: float = 0.7,
                    swing_max: float = 1.5) -> dict:
    """The day's market: one multiplier per category, seeded by the
    date so a restart can never reroll it mid-day. The swing bounds
    are the guild's market settings (0.7x-1.5x shipped).
    "index" is the average of the four — the number quest payouts use."""
    rng = random.Random(f"ahc-rpg-market-{day.isoformat()}")
    out = {cat: round(rng.uniform(swing_min, swing_max), 2) for cat in MARKET_CATEGORIES}
    out["index"] = round(sum(out[c] for c in MARKET_CATEGORIES) / len(MARKET_CATEGORIES), 3)
    return out


def market_today(now: datetime.datetime | None = None, swing_min: float = 0.7,
                 swing_max: float = 1.5) -> dict:
    return market_for_date((now or datetime.datetime.now()).date(), swing_min, swing_max)


def market_price(base_price: int, category: str, market: dict) -> int:
    return max(1, round(base_price * market[category]))


# ---------- monthly rotation ----------

def batch_for(when: datetime.datetime | None = None, override: int | None = None) -> int:
    """The active monster batch (1-6) for a moment in time: months
    since the anchor month, cycling. `override` (the test hook) wins."""
    if override:
        return int(override)
    when = when or datetime.datetime.now()
    anchor_year, anchor_month = CFG["rotation_anchor"]
    months = (when.year - anchor_year) * 12 + (when.month - anchor_month)
    return months % len(BATCHES) + 1


def enemy_for(batch: int, slot: int) -> dict:
    """One enemy: the template stats for the slot, wearing the batch's
    skin for that slot. `slot` is 1-8 (T1-T8)."""
    template = TEMPLATES[slot - 1]
    return {
        "name": BATCHES[batch - 1][slot - 1],
        "slot": slot,
        "batch": batch,
        "hp": template["hp"],
        "atk": template["atk"],
        "def": template["def"],
        "spd": 5 + slot,
        "crit": 5,
    }


# ---------- ranks, bosses, unlocks ----------

RANK_BOSS = {"E": "boss_e", "D": "boss_d", "C": "boss_c", "B": "boss_b",
             "A": "boss_a", "S": "boss_s", "S+": "dragon"}
BOSS_RANK = {v: k for k, v in RANK_BOSS.items()}


def rank_unlocked(main_level: int, rank: str, boss_kills: set[str]) -> tuple[bool, str]:
    """(unlocked, why_not). A rank needs its level band AND the
    previous rank's boss beaten (E needs nothing but level 1)."""
    spec = RANKS[rank]
    if main_level < spec["min_level"]:
        return False, f"needs character level {spec['min_level']}"
    idx = RANK_ORDER.index(rank)
    if idx > 0:
        prev = RANK_ORDER[idx - 1]
        if RANK_BOSS[prev] not in boss_kills:
            return False, f"beat the {prev}-rank boss ({BOSSES[RANK_BOSS[prev]]['name']}) first"
    return True, ""


# ---------- recruitment ----------

def roll_recruit(rng: random.Random, pity: int, pity_pulls: int = PITY_PULLS,
                 rarities: dict | None = None) -> tuple[dict, int, bool]:
    """One recruitment pull. Returns (roster_entry, new_pity, forced):
    when the pity counter says this pull is the `pity_pulls`-th dry one,
    the rarity is forced to Rare or better (odds renormalized inside
    the Rare+ pool). Pulling Rare+ resets the counter either way.
    `rarities` lets the cog pass the guild's rarity table; the shipped
    table is the default."""
    rarities = rarities if rarities is not None else RARITIES
    forced = pity >= pity_pulls - 1
    if forced:
        pool = [(r, rarities[r]["odds"]) for r in ("rare", "epic", "legendary")]
        total = sum(w for _, w in pool)
        roll = rng.uniform(0, total)
        rarity = pool[-1][0]
        acc = 0.0
        for name, weight in pool:
            acc += weight
            if roll <= acc:
                rarity = name
                break
    else:
        roll = rng.uniform(0, 100)
        acc = 0.0
        rarity = "common"
        for name in ("common", "uncommon", "rare", "epic", "legendary"):
            acc += rarities[name]["odds"]
            if roll <= acc:
                rarity = name
                break
    new_pity = 0 if rarity in ("rare", "epic", "legendary") else pity + 1
    choices = [c for c in CFG["roster"] if c["rarity"] == rarity]
    return rng.choice(choices), new_pity, forced


def dup_exp(rarity: str, rarities: dict | None = None) -> int:
    """A duplicate recruit converts into this much EXP for that character."""
    return (rarities if rarities is not None else RARITIES)[rarity]["dup_exp"]


# ---------- vendor hints & lore ----------

def hint_line(vendor: str, lifetime_purchases: int, stage_shown: int) -> tuple[str | None, int]:
    """The vendor aside owed at this purchase count, if a new stage was
    crossed since the last one shown: (line, new_stage). Lines are
    staged flavor — the second lands one threshold after the first."""
    thresholds = HINT_THRESHOLDS[vendor]
    stage = sum(1 for t in thresholds if lifetime_purchases >= t)
    if stage > stage_shown:
        return VENDOR_HINTS[vendor][stage - 1], stage
    return None, stage_shown


def shopkeeper_lore(batch: int, diary_owned: bool, day_of_year: int) -> str:
    """Marlow's rotating line for the shop's greeting slot. The beats
    loop until the book is found; the undead-month beat takes over
    while the third rotation runs."""
    if diary_owned:
        return "Back again? Shelves are full, and the market is the market. You know how it goes."
    if batch == 3:
        return ("Word is, a powerful undead has been spotted carrying a book. A book, on a "
                "corpse. I wonder if it's the one I've been looking for.")
    if day_of_year % 2 == 0:
        return ("Two hundred years ago, a brave hero banished the Demon King from this realm, "
                "all on his own. Lately the dead aren't staying in their graves. It makes a man think.")
    return ("If I had that hero's diary, I could tell you how he did it. "
            "With a book like that, a man could kill a king.")


# ---------- the worn book ----------

DIARY_OPENING = (
    "If you hold this book, it has chosen your hands the way it once chose mine. I have "
    "not written plainly. Plain speech is a door any fool may walk through, and what "
    "sleeps at the end of this road must not be woken by fools. Read as a lock is read "
    "by its key. And know this before all else: the book remembers the reader. What "
    "your hands have already done, it will not trouble to say in words. For two hundred "
    "years the realm has kept the peace I bought for it, since the night I drove him "
    "beneath the floor of the world. That peace is spent, every coin of it. He has come "
    "again, as winter comes again. And when he is driven back, mark this well: the peace "
    "he leaves behind him lasts two hundred years, and not one winter more. The circle "
    "always comes due."
)

# (gate_id, plain passage, sealed passage) — the sealed text is the
# passage as the book renders it for a reader who has DONE the deed.
DIARY_PASSAGES = [
    ("slimes",
     "For a season I reaped the wet fields, where the slimes breed like a slow tide. Day "
     "and night I cut them down, until my arms forgot how to tremble. On my door I carved "
     "the tally, that I would not lie to myself: two hundred notches, no fewer. He breaks "
     "bodies first, before he ever reaches for the soul. Mine would not break.",
     "ᛋᛚᛁᛗᛖᛋ ⁂ ᛏᚹᛟ ᚺᚢᚾᛞᚱᛖᛞ ☽ ᛖᚾᛞᚢᚱᚨᚾᚲᛖ †"),
    ("mutated",
     "Then came the twisted ones, the mutated and the demon-touched, wearing his corruption "
     "the way a man wears a second skin. One hundred and fifty of them I hunted through "
     "the ash and the fens, and I made their poison familiar to my blood, so that when his "
     "own reached for me at the last, it would find no stranger waiting.",
     "ᛞᛖᛗᚾᚾᛋ ⁂ ᚾᚾᛖ ᚺᚢᚾᛞᚱᛖᛞ ᚨᚾᛞ ᚠᛁᚠᛏᚤ ☽ ᚲᚾᚱᚱᚢᛈᛏᛁᚾᚾ †"),
    ("undead",
     "Then the dead stood up, as the dead now do, and I laid one hundred and fifty of them "
     "back into the ground that lent them. A man who fears graves ends kneeling in one, "
     "and I had an appointment with a king.",
     "ᚢᚾᛞᛖᚨᛞ ⁂ ᚾᚾᛖ ᚺᚢᚾᛞᚱᛖᛞ ᚨᚾᛞ ᚠᛁᚠᛏᚤ ☽ ᚾᚾ ᚠᛖᚨᚱ †"),
    ("dragon",
     "Twice I stood in the wyrm's fire, and twice I walked out of it with my shadow still "
     "attached. Once is luck, and luck is a debt. Twice is a lesson, and he is a diligent "
     "student of lessons. Let him learn mine.",
     "ᛞᚱᚨᚷᚾᚾ ⁂ ᛏᚹᛁᚲᛖ ☽ ᚠᛁᚱᛖ †"),
    ("knight_gear",
     "I bore the Knight's blade and wore the Knight's armor, the steel that held the line "
     "on the night he was banished. What his magic could not break then, it remembers now. "
     "It slides off that steel the way rain slides off a roof that has already survived "
     "the storm.",
     "ᛋᚹᚾᚱᛞ ᚨᚾᛞ ᛋᛏᛖᛖᛚ ⁂ ᛏᚺᛖ ᛚᛁᚾᛖ ᚺᛖᛚᛞ ☽ ᛋᚢᚱᚹᛁᚹᛖ †"),
    ("companion",
     "Before the end, I raised up a companion whose strength shamed the war itself, and "
     "bound them to my banner by blood and oath. Then I sent them home. Some doors a man "
     "must open alone. But hear me: no man arrives at such a door alone.",
     "ᚲᚾᛗᛈᚨᚾᛁᚾᚾ ⁂ ᛖᛈᛁᚲ ᛒᛚᚾᚾᛞ ☽ ᚨᛚᚾᚾᛖ ᚨᛏ ᛏᚺᛖ ᛞᚾᚾᚱ †"),
]

DIARY_FINAL_BODY = (
    "I called him myself; let no one say he caught me unready. I went down alone to the "
    "drowned chapel beneath the town, where the old circle sleeps beneath black water, on "
    "the very ground where he was banished. I set the Knight's steel at the circle's "
    "heart. I read my deeds aloud to the dark, every one, and hid nothing, for the circle "
    "weighs a man by what he has done and not by what he says. What I carried across "
    "that threshold: the Knight's blade, the Knight's armor, three red vials, and nothing "
    "I was not willing to lose. I have given my life to banish him. But I cannot promise "
    "you his death, and I cannot promise he will not return."
)
DIARY_FINAL_LINE_PLAIN = "Then I spoke his name backwards, and the floor of the world opened."
DIARY_FINAL_LINE_SEALED = "ᚾᚨᛗᛖ ⁂ ᛒᚨᚲᚲᚹᚨᚱᛞᛋ ☽ ᛏᚺᛖ ᚠᛚᚾᚾᚱ ᚾᛈᛖᚾᛋ †"


def gate_status(snapshot: dict) -> dict[str, bool]:
    """The six deed-gates, from a progress snapshot:
    {slime_kills, batch2_kills, batch3_kills, dragon_kills,
     knight_sword, knight_armor, epic_companion}."""
    return {
        "slimes": snapshot["slime_kills"] >= GATE_SLIMES,
        "mutated": snapshot["batch2_kills"] >= GATE_BATCH2,
        "undead": snapshot["batch3_kills"] >= GATE_BATCH3,
        "dragon": snapshot["dragon_kills"] >= GATE_DRAGONS,
        "knight_gear": bool(snapshot["knight_sword"] and snapshot["knight_armor"]),
        "companion": bool(snapshot["epic_companion"]),
    }


def render_diary(snapshot: dict) -> list[dict]:
    """The book as THIS reader sees it: one dict per page —
    {title, body, sealed}. A passage renders sealed the moment its
    gate is complete for this player, including deeds done before the
    book was ever found (the tracking was always running). The final
    page's last line stays sealed until every gate is complete, and
    only then does the page offer its action (can_summon: the reader
    is prepared — the book now confirms readiness for the Opening,
    per Amendment D, and the cog decides what the button does)."""
    gates = gate_status(snapshot)
    pages = [{"title": "The Hero's Diary", "body": DIARY_OPENING, "sealed": False}]
    for i, (gate_id, plain, sealed) in enumerate(DIARY_PASSAGES, start=1):
        done = gates[gate_id]
        pages.append({
            "title": f"Page {i + 1}",
            "body": sealed if done else plain,
            "sealed": done,
        })
    all_done = all(gates.values())
    pages.append({
        "title": "The Last Page",
        "body": DIARY_FINAL_BODY + "\n\n" + (DIARY_FINAL_LINE_PLAIN if all_done
                                             else DIARY_FINAL_LINE_SEALED),
        "sealed": not all_done,
        "can_summon": all_done,
    })
    return pages


# ---------- the guild hall (Amendment D) ----------

# The registration line, Grimm's pick (2026-12-06): the master greets
# every new adventurer with it. The four earlier clerk-voice
# candidates are superseded.
REGISTRATION_LINE = ("I wrote that board myself, every name on it. Count them sometime. "
                     "Then ask yourself why a man would leave the last page blank.")

GUILD_HALL_PORTRAITS = {"guildmaster": "guildmaster.png", "clerk": "clerk.png"}

# The hall after the Opening (Amendment D): the master is gone, the
# desk stays empty, and no one takes his chair. The portrait slot
# keeps his picture; the line is all the hall says now.
EMPTY_DESK_LINE = ("The desk stands empty. The ledger lies open where he left it, "
                   "the ink long dry. No one has taken his chair, and no one will.")

# The hall's voices, staged by the monthly rotation. Stage 1 is the
# normal hall, stage 2 is strained (batch 2), stage 3 is weakened
# (batch 3 onward; the cycle never rewinds him). None of these lines
# names the Demon King: the hall hints, Marlow's lore names.
GUILD_MASTER_LINES = {
    1: [
        "Welcome back. The board is full, the market is fair, and the kettle is on. "
        "A guild hall is just a house that happens to sell courage.",
        "Sign the ledger, sharpen your blade, and mind the vendors. Half of what they "
        "say is gossip. The other half is a map.",
        "Every legend in this hall started exactly where you stand, with a name and a "
        "borrowed sword. Yours is a fine start.",
    ],
    2: [
        "The board grows stranger by the week, and the dead are restless in their graves. "
        "If a quest feels wrong, it is wrong. Trust that.",
        "I have kept this desk a long time. Lately the nights feel shorter, as if "
        "something were pulling at the edges of the quiet. Mind your steps.",
        "The market sways, the monsters wear new skins, and my old bones know a storm "
        "before the sky does. Keep your party close.",
    ],
    3: [
        "You feel it too, don't you. The quiet is ending. Whatever the book still asks "
        "of you in plain words, finish it. I am so very tired of holding this door.",
        "My hands shake more now. Do not pity me. Pity the realm, when the day comes "
        "that this desk sits empty.",
        "Sleep is a rumor to me now. The circle under this town hums at night, and I "
        "have held it quiet for two hundred years. Hold it with me a little longer.",
    ],
}

CLERK_LINES = {
    1: [
        "Master is out back with the ledger. Sign in, pick a quest, and try not to "
        "track mud on the rug.",
        "The board is fresh, the prices are today's, and the Master's tea is still warm. "
        "A good morning to be an adventurer.",
        "If the Master asks about your knees, just say they are fine. He asks everyone. "
        "He worries like it is his job.",
    ],
    2: [
        "The Master has been staring out the window a lot. Says the quiet sounds wrong. "
        "I keep the tea coming and pretend not to hear.",
        "More strange postings on the board this month. If a job mentions the fens or "
        "the ash fields, read it twice before you take it.",
    ],
    3: [
        "Master barely sleeps now. He sits by the fire and counts the days on his "
        "fingers. Something is coming. Even I can feel it, and I feel nothing.",
        "He asked me to keep the hall open and the ledger ready. Whatever you are "
        "chasing, chase it soon. The old man is running out of time.",
    ],
}


def guild_master_progress_line(sealed: int) -> str:
    """The master's progress-aware line for a diary owner: he reads
    how many of the book's six passages have already turned to runes."""
    if sealed <= 0:
        return ("So. The book found you after all. I wrote it in plain words so a stranger "
                "could walk the same road. Tell me sometime which page still speaks in words.")
    if sealed < 4:
        return (f"Your book is changing. {sealed} of its six pages now speak in runes. "
                "The words that remain are the road you have not walked yet.")
    if sealed < 6:
        return (f"{sealed} pages sealed. The book is nearly done with you, and you are nearly "
                "done with the road. When the last page turns, come and find me.")
    return ("Every page sealed. The book has no more words for you. When you are ready for "
            "what comes after words, come and find me.")


def guild_hall_stage(when: datetime.date | datetime.datetime | None = None) -> int:
    """The hall's narrative stage: 1 while batch 1 runs, 2 while batch
    2 runs, 3 from the undead month on (the master keeps weakening;
    the cycle never rewinds him)."""
    if when is None:
        when = datetime.datetime.now()
    if isinstance(when, datetime.date) and not isinstance(when, datetime.datetime):
        when = datetime.datetime(when.year, when.month, when.day)
    return min(batch_for(when), 3)


def guild_hall_for(day: datetime.date, sealed_count: int | None = None,
                   master_only: bool = False) -> tuple[str, str, str]:
    """(speaker, portrait, line) for the Guild Hall card on a day.
    Speaker and line are seeded by the date, so restarts cannot
    reroll who is on duty: the master most days, the clerk on about
    a third. A diary owner always finds the master waiting, and his
    line reads how much of their book has already turned to runes.
    Once the King is loose there are no more clerk days: master_only
    keeps the master at the desk for every visitor."""
    rng = random.Random(day.toordinal())
    stage = guild_hall_stage(day)
    if sealed_count is not None:
        return ("guildmaster", GUILD_HALL_PORTRAITS["guildmaster"],
                guild_master_progress_line(sealed_count))
    speaker = "guildmaster" if (master_only or rng.random() < 0.7) else "clerk"
    pool = GUILD_MASTER_LINES[stage] if speaker == "guildmaster" else CLERK_LINES[stage]
    return speaker, GUILD_HALL_PORTRAITS[speaker], rng.choice(pool)
