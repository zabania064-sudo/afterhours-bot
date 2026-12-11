"""Per-server settings: staff can override economy tunables in Discord with
/edit, without touching config.json or restarting the bot.

Effective config = config.json defaults + the guild's overrides from the DB.
Overrides are stored as dotted keys (e.g. "daily.base") or "price:<item_id>"
for shop prices. Dotted keys walk dicts and, for a numeric segment, list
indices — so values inside config lists (a work job's pay range, a catch's
sell price, a quest rank's pay band) are addressable the same way.

The registry below is the /edit surface: every cooldown and economy value
in the bot is here. Bounds may be floats (market swing, pickaxe
multipliers); /edit parses those as decimals and everything else as whole
numbers. Entries whose value lives inside a config list are generated from
the list itself, so a new catch, ore, job, gear piece, achievement or
mission is editable the moment it exists in config.
"""
import copy
import datetime

import discord

from core import db, prices
from core.config import CONFIG

# key -> (label, min_value, max_value)
EDITABLE = {
    "chat_reward.min": ("Chat reward minimum (AHC)", 0, 100000),
    "chat_reward.max": ("Chat reward maximum (AHC)", 0, 100000),
    "chat_reward.cooldown_seconds": ("Chat reward cooldown (seconds)", 0, 86400),
    "chat_reward.min_message_length": ("Chat reward: minimum message length (characters)", 0, 2000),
    "xp_gain.min": ("Chat XP minimum", 0, 100000),
    "xp_gain.max": ("Chat XP maximum", 0, 100000),
    "xp_gain.cooldown_seconds": ("XP cooldown (seconds)", 0, 86400),
    "daily.base": ("Daily reward base (AHC)", 0, 10000000),
    "daily.streak_bonus_per_day": ("Daily streak bonus per day (AHC)", 0, 1000000),
    "daily.streak_bonus_cap_days": ("Daily streak bonus cap (days)", 0, 365),
    "weekly.amount": ("Weekly reward (AHC)", 0, 10000000),
    "weekly.cooldown_seconds": ("Weekly reward cooldown (seconds)", 0, 2592000),
    "work.cooldown_seconds": ("Work cooldown (seconds)", 0, 604800),
    "gambling.min_bet": ("Minimum bet (AHC)", 1, 10000000),
    "gambling.max_bet": ("Maximum bet (AHC)", 1, 100000000),
    "gambling.cooldown_seconds": ("Gambling cooldown (seconds)", 0, 3600),
    "fishing.cooldown_seconds": ("Fishing cooldown (seconds)", 0, 86400),
    "fishing.xp.min": ("Fishing XP minimum", 0, 100000),
    "fishing.xp.max": ("Fishing XP maximum", 0, 100000),
    "mining.cooldown_seconds": ("Mining cooldown, bare hands (seconds)", 0, 86400),
    "mining.xp.min": ("Mining XP minimum", 0, 100000),
    "mining.xp.max": ("Mining XP maximum", 0, 100000),
    "level_up_bonus_per_level": ("Level-up bonus per level (AHC)", 0, 1000000),
    "level_channel_id": ("Level-up announcements channel (channel ID, 0 = where it happened)", 0, 9223372036854775807),
    "notif_channel_id": ("Notification channel: bot announcements land there (channel ID, 0 = where it happened)", 0, 9223372036854775807),
    "games_channel_id": ("Games channel: gambling commands work only there (channel ID, 0 = anywhere)", 0, 9223372036854775807),
    "rpg_channel_id": ("RPG channel: /rpg commands work only there (channel ID, 0 = anywhere)", 0, 9223372036854775807),
    "rpg_role_id": ("RPG Adventurer role: granted on /rpg registration (role ID, 0 = none)", 0, 9223372036854775807),
    "profile.rep_cooldown_seconds": ("Reputation: /rep cooldown (seconds)", 0, 604800),
    "marriage.marry_level": ("Marriage: level both partners need", 0, 100),
    "marriage.marry_husband_bank": ("Marriage: husband's bank minimum (AHC)", 0, 100000000),
    "marriage.marry_wife_bank": ("Marriage: wife's bank minimum (AHC)", 0, 100000000),
    "marriage.adopt_level": ("Adoption: adopter level needed", 0, 100),
    "marriage.adopt_bank": ("Adoption: adopter bank minimum (AHC)", 0, 100000000),
    "marriage.sibling_level": ("Sibling bond: level both members need", 0, 100),
    "marriage.divorce_penalty": ("Divorce penalty paid by the requester (AHC)", 0, 100000000),
    "marriage.divorce_min_days": ("Divorce: days a marriage must last first", 0, 365),
    "marriage.divorce_remarry_cooldown_days": ("Divorce: remarriage wait (days)", 0, 365),
    "marriage.cheat_fine": ("Cheating fine (AHC)", 0, 100000000),
    "marriage.cheat_restrict_seconds": ("Cheating: games restriction length (30s / 15m / 2h / 1d)", 0, 31536000),
    "marriage.ceremony_timeout_seconds": ("Marriage: ceremony window (seconds)", 30, 3600),
    "marriage.consent_timeout_seconds": ("Marriage: consent window (seconds)", 30, 3600),
    # ---- minigames ----
    "minigames.solo_cooldown_seconds": ("Minigames: solo game cooldown (seconds)", 0, 86400),
    "minigames.quiz.tiers.easy.reward": ("Quiz Easy reward (AHC)", 0, 10000000),
    "minigames.quiz.tiers.easy.time_seconds": ("Quiz Easy time limit (seconds)", 5, 600),
    "minigames.quiz.tiers.medium.reward": ("Quiz Medium reward (AHC)", 0, 10000000),
    "minigames.quiz.tiers.medium.time_seconds": ("Quiz Medium time limit (seconds)", 5, 600),
    "minigames.quiz.tiers.hard.reward": ("Quiz Hard reward (AHC)", 0, 10000000),
    "minigames.quiz.tiers.hard.time_seconds": ("Quiz Hard time limit (seconds)", 5, 600),
    "minigames.riddle.reward": ("Riddle reward (AHC)", 0, 10000000),
    "minigames.riddle.time_seconds": ("Riddle time limit (seconds)", 10, 3600),
    "minigames.reaction.tier1_ms": ("Reaction: fastest bracket threshold (ms)", 50, 5000),
    "minigames.reaction.tier1_reward": ("Reaction: fastest bracket reward (AHC)", 0, 10000000),
    "minigames.reaction.tier2_ms": ("Reaction: second bracket threshold (ms)", 50, 5000),
    "minigames.reaction.tier2_reward": ("Reaction: second bracket reward (AHC)", 0, 10000000),
    "minigames.reaction.tier3_ms": ("Reaction: third bracket threshold (ms)", 50, 5000),
    "minigames.reaction.tier3_reward": ("Reaction: third bracket reward (AHC)", 0, 10000000),
    "minigames.reaction.tier4_ms": ("Reaction: fourth bracket threshold (ms)", 50, 5000),
    "minigames.reaction.tier4_reward": ("Reaction: fourth bracket reward (AHC)", 0, 10000000),
    "minigames.reaction.base_reward": ("Reaction: slowest bracket reward (AHC)", 0, 10000000),
    "minigames.tictactoe.prize": ("Tic-tac-toe winner prize (AHC)", 0, 10000000),
    "minigames.tictactoe.prize_cooldown_seconds": ("Tic-tac-toe prize cooldown (seconds)", 0, 86400),
    # ---- the RPG's public economy ----
    "rpg.recruit_cost": ("RPG: recruitment cost per pull (AHC)", 0, 100000000),
    "rpg.recruit_pity_pulls": ("RPG: recruitment pity (pulls until a Rare or better is guaranteed)", 1, 1000),
    "rpg.rarities.common.dup_exp": ("RPG: duplicate recruit EXP, Common", 0, 1000000),
    "rpg.rarities.uncommon.dup_exp": ("RPG: duplicate recruit EXP, Uncommon", 0, 1000000),
    "rpg.rarities.rare.dup_exp": ("RPG: duplicate recruit EXP, Rare", 0, 1000000),
    "rpg.rarities.epic.dup_exp": ("RPG: duplicate recruit EXP, Epic", 0, 1000000),
    "rpg.rarities.legendary.dup_exp": ("RPG: duplicate recruit EXP, Legendary", 0, 1000000),
    "rpg.boss_cooldown_seconds": ("RPG: boss attempt cooldown (seconds)", 0, 2592000),
    "rpg.regen_pct_per_minute": ("RPG: out-of-combat regen (% of max HP per minute)", 0, 100),
    "rpg.market.swing_min": ("RPG: daily market swing minimum (multiplier)", 0.1, 1.0),
    "rpg.market.swing_max": ("RPG: daily market swing maximum (multiplier)", 1.0, 5.0),
}

for _rank in ("E", "D", "C", "B", "A", "S", "S+"):
    EDITABLE[f"rpg.ranks.{_rank}.pay.0"] = (f"RPG rank {_rank} quest pay minimum (AHC)", 0, 100000000)
    EDITABLE[f"rpg.ranks.{_rank}.pay.1"] = (f"RPG rank {_rank} quest pay maximum (AHC)", 0, 100000000)
    EDITABLE[f"rpg.ranks.{_rank}.cooldown"] = (f"RPG rank {_rank} quest cooldown (seconds)", 0, 2592000)
    EDITABLE[f"rpg.ranks.{_rank}.exp"] = (f"RPG rank {_rank} quest EXP per fighter", 0, 1000000)


def _generated_editable() -> dict:
    """Registry entries for values that live inside config lists. The
    key carries the list index; the label carries the entry's name, so
    /settings and /edit read like a table of contents for the lists."""
    out = {}

    def add(key, label, lo, hi):
        out[key] = (label, lo, hi)

    for i, job in enumerate(CONFIG["work"]["jobs"]):
        add(f"work.jobs.{i}.min", f"Work job: {job['name']} pay minimum (AHC)", 0, 10000000)
        add(f"work.jobs.{i}.max", f"Work job: {job['name']} pay maximum (AHC)", 0, 10000000)
    for i, catch in enumerate(CONFIG["fishing"]["catches"]):
        add(f"fishing.catches.{i}.sell_price", f"Fishing catch: {catch['name']} sell price (AHC)", 0, 10000000)
    for i, ore in enumerate(CONFIG["mining"]["ores"]):
        add(f"mining.ores.{i}.sell_price", f"Mining ore: {ore['name']} sell price (AHC)", 0, 10000000)
    for i, tier in enumerate(CONFIG["mining"]["pickaxes"]):
        add(f"mining.pickaxes.{i}.cooldown_seconds", f"Pickaxe: {tier['name']} cooldown (seconds)", 0, 86400)
        add(f"mining.pickaxes.{i}.durability", f"Pickaxe: {tier['name']} durability (swings)", 1, 100000)
        add(f"mining.pickaxes.{i}.xp_mult", f"Pickaxe: {tier['name']} XP multiplier", 0.1, 10.0)
        add(f"mining.pickaxes.{i}.luck", f"Pickaxe: {tier['name']} luck multiplier", 0.1, 10.0)
    for i, gear in enumerate(CONFIG["rpg"]["gear"]):
        add(f"rpg.gear.{i}.price", f"RPG gear: {gear['name']} base price (AHC)", 0, 100000000)
    for i, ach in enumerate(CONFIG.get("achievements", [])):
        add(f"achievements.{i}.reward", f"Achievement: {ach['name']} reward (AHC)", 0, 10000000)
    for i, mission in enumerate(CONFIG.get("missions", {}).get("pool", [])):
        add(f"missions.pool.{i}.reward", f"Daily mission: {mission['name']} reward (AHC)", 0, 10000000)
    return out


EDITABLE.update(_generated_editable())

# The /edit economy selection's surface: cooldowns, rewards, bet
# limits and friends. RPG entries and item price entries are OUT of
# this list (Grimm, 2026-12-11) — prices live behind the rpg-price /
# server-price selections (core/prices.py), and the registry above
# stays whole only so cfg resolution and /settings keep working.
def _is_economy_key(key: str) -> bool:
    return not (key.startswith("rpg.")
                or key.endswith(".sell_price")
                or key.endswith(".price"))


ECONOMY_EDITABLE = {k: v for k, v in EDITABLE.items() if _is_economy_key(k)}


def resolve(cfg: dict, key: str):
    """Read a dotted key out of a config dict, walking list indices
    for numeric segments ("rpg.ranks.E.pay.0")."""
    node = cfg
    for part in key.split("."):
        node = node[int(part)] if isinstance(node, list) else node[part]
    return node


def _assign(cfg: dict, key: str, value) -> None:
    """Write a dotted key into a config dict (same walk as resolve)."""
    parts = key.split(".")
    node = cfg
    for part in parts[:-1]:
        node = node[int(part)] if isinstance(node, list) else node[part]
    last = parts[-1]
    if isinstance(node, list):
        node[int(last)] = value
    else:
        node[last] = value


_cfg_cache: dict[int, tuple[int, dict]] = {}


def gate_channel_id(channel) -> int:
    """The channel a gate should judge: a thread speaks with its
    parent channel's ID, any other channel with its own. Every
    channel gate (games, RPG, staff) resolves through here, so a
    thread of the gated channel is treated as the channel itself —
    and a thread of any other channel is not."""
    if isinstance(channel, discord.Thread):
        return channel.parent_id
    return channel.id


def log_gate_bounce(kind: str, guild_id: int, here_id: int, target_id: int):
    """One console line per gate refusal, in the interaction logger's
    style, so a bounce is evidence and not just a user's screenshot."""
    print(f"[{datetime.datetime.now():%H:%M:%S}] GATE-BOUNCE {kind} "
          f"guild={guild_id} from #{here_id} -> #{target_id}", flush=True)


def games_channel_block(guild_id: int, channel_id: int) -> int | None:
    """The games channel a guild's gambling must move to, or None when
    gambling may run in channel_id: no games channel named for the
    guild, or this channel is it. Shared by the slash gate on the
    Gambling cog and the prefix layer's gambling dispatch."""
    games = cfg_for(guild_id).get("games_channel_id")
    if games and channel_id != games:
        log_gate_bounce("games", guild_id, channel_id, games)
        return games
    return None


def cfg_for(guild_id: int) -> dict:
    """The effective config for a guild: defaults + that guild's overrides.

    Cached per guild and rebuilt only when an override is written (the
    db settings version bumps). The returned dict is SHARED — callers
    must treat it as read-only (nothing in the bot mutates it today;
    all writes go through set_override / clear_override)."""
    version = db.overrides_version()
    hit = _cfg_cache.get(guild_id)
    if hit is not None and hit[0] == version:
        return hit[1]
    cfg = _build_cfg(guild_id)
    _cfg_cache[guild_id] = (version, cfg)
    return cfg


def _build_cfg(guild_id: int) -> dict:
    cfg = copy.deepcopy(CONFIG)
    for key, raw in db.get_overrides(guild_id).items():
        if key == "staff_role_ids":
            cfg[key] = [int(x) for x in raw.split(",") if x.strip().isdigit()]
            continue
        try:
            value = int(raw)
        except ValueError:
            try:
                value = float(raw)
            except ValueError:
                continue
        if key.startswith("price:"):
            item_id = key[len("price:"):]
            for item in cfg["shop"]["items"]:
                if item["id"] == item_id:
                    item["price"] = value
        elif key == "staff_channel_id":
            cfg["shop"]["staff_channel_id"] = value
        elif key in ("key_role_id", "key_role2_id"):
            # Key Role slots: slot 1 (key_role_id) and slot 2
            # (key_role2_id, Grimm's alone — 2026-12-11).
            cfg[key] = value
        elif key in EDITABLE:
            try:
                _assign(cfg, key, value)
            except (KeyError, IndexError, TypeError):
                continue  # a stale override for a config entry that moved on
    # Final prices last: the namespaced price authority (core/prices)
    # wins over any legacy dotted price key applied above.
    prices.apply_to_cfg(cfg, db.get_overrides(guild_id))
    return cfg


def items_for(guild_id: int) -> dict:
    return {item["id"]: item for item in cfg_for(guild_id)["shop"]["items"]}
