"""Phase 4 loot: the shared item catalog and the weighted rarity roll.

Item definitions (names, emoji, rarities, weights, sell prices) live in
config.json under fishing.catches and mining.ores. Inventory, selling and
trading all resolve item ids through catalog(), so a catch and an ore are
the same kind of thing everywhere they show up.
"""
import random

from core.config import CONFIG


def catalog() -> dict[str, dict]:
    """item_id -> definition (with a "source" of fishing or mining),
    at the shipped default values."""
    return _catalog_from(CONFIG)


def catalog_for(guild_id: int) -> dict[str, dict]:
    """The catalog at one guild's effective config: same shape as
    catalog(), with that server's /edit overrides (sell prices)
    applied. Anything that MOVES money for a guild (selling, worth
    displays) resolves through here; id validation can use either."""
    from core.settings import cfg_for
    return _catalog_from(cfg_for(guild_id))


def _catalog_from(cfg: dict) -> dict[str, dict]:
    items: dict[str, dict] = {}
    for entry in cfg.get("fishing", {}).get("catches", []):
        items[entry["id"]] = {**entry, "source": "fishing"}
    for entry in cfg.get("mining", {}).get("ores", []):
        items[entry["id"]] = {**entry, "source": "mining"}
    return items


def roll(table: list[dict], rng=None, weights: list[float] | None = None) -> dict:
    """Pick one entry from a config loot table by its weight.
    Pass a random.Random for a seeded (testable) roll, and `weights`
    to override the table's own weights (mining's pickaxe luck passes
    its scaled weights here)."""
    rng = rng or random
    if weights is None:
        weights = [entry["weight"] for entry in table]
    return rng.choices(table, weights=weights, k=1)[0]
