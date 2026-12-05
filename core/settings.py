"""Per-server settings: staff can override economy tunables in Discord with
/edit, without touching config.json or restarting the bot.

Effective config = config.json defaults + the guild's overrides from the DB.
Overrides are stored as dotted keys (e.g. "daily.base") or "price:<item_id>"
for shop prices.
"""
import copy

from core import db
from core.config import CONFIG

# key -> (label, min_value, max_value)
EDITABLE = {
    "chat_reward.min": ("Chat reward minimum (AHC)", 0, 100000),
    "chat_reward.max": ("Chat reward maximum (AHC)", 0, 100000),
    "chat_reward.cooldown_seconds": ("Chat reward cooldown (seconds)", 0, 86400),
    "xp_gain.min": ("Chat XP minimum", 0, 100000),
    "xp_gain.max": ("Chat XP maximum", 0, 100000),
    "xp_gain.cooldown_seconds": ("XP cooldown (seconds)", 0, 86400),
    "daily.base": ("Daily reward base (AHC)", 0, 10000000),
    "daily.streak_bonus_per_day": ("Daily streak bonus per day (AHC)", 0, 1000000),
    "weekly.amount": ("Weekly reward (AHC)", 0, 10000000),
    "work.cooldown_seconds": ("Work cooldown (seconds)", 0, 604800),
    "gambling.min_bet": ("Minimum bet (AHC)", 1, 10000000),
    "gambling.max_bet": ("Maximum bet (AHC)", 1, 100000000),
    "gambling.cooldown_seconds": ("Gambling cooldown (seconds)", 0, 3600),
    "fishing.cooldown_seconds": ("Fishing cooldown (seconds)", 0, 86400),
    "mining.cooldown_seconds": ("Mining cooldown (seconds)", 0, 86400),
    "level_up_bonus_per_level": ("Level-up bonus per level (AHC)", 0, 1000000),
    "marriage.marry_level": ("Marriage: level both partners need", 0, 100),
    "marriage.marry_husband_bank": ("Marriage: husband's bank minimum (AHC)", 0, 100000000),
    "marriage.marry_wife_bank": ("Marriage: wife's bank minimum (AHC)", 0, 100000000),
    "marriage.adopt_level": ("Adoption: adopter level needed", 0, 100),
    "marriage.adopt_bank": ("Adoption: adopter bank minimum (AHC)", 0, 100000000),
    "marriage.divorce_penalty": ("Divorce penalty paid by the requester (AHC)", 0, 100000000),
    "marriage.divorce_min_days": ("Divorce: days a marriage must last first", 0, 365),
    "marriage.cheat_fine": ("Cheating fine (AHC)", 0, 100000000),
    "marriage.cheat_restrict_seconds": ("Cheating: games restriction length (30s / 15m / 2h / 1d)", 0, 31536000),
}


_cfg_cache: dict[int, tuple[int, dict]] = {}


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
        if key in ("staff_role_ids", "mod_role_ids"):
            cfg[key] = [int(x) for x in raw.split(",") if x.strip().isdigit()]
            continue
        try:
            value = int(raw)
        except ValueError:
            continue
        if key.startswith("price:"):
            item_id = key[len("price:"):]
            for item in cfg["shop"]["items"]:
                if item["id"] == item_id:
                    item["price"] = value
        elif key == "staff_channel_id":
            cfg["shop"]["staff_channel_id"] = value
        elif key == "key_role_id":
            cfg["key_role_id"] = value
        elif key in EDITABLE:
            node = cfg
            parts = key.split(".")
            for part in parts[:-1]:
                node = node[part]
            node[parts[-1]] = value
    return cfg


def items_for(guild_id: int) -> dict:
    return {item["id"]: item for item in cfg_for(guild_id)["shop"]["items"]}
