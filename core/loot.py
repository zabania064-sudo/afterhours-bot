"""Phase 4 loot: the shared item catalog and the weighted rarity roll.

Item definitions (names, emoji, rarities, weights, sell prices) live in
config.json under fishing.catches and mining.ores. Inventory, selling and
trading all resolve item ids through catalog(), so a catch and an ore are
the same kind of thing everywhere they show up.
"""
import random

from core.config import CONFIG


def catalog() -> dict[str, dict]:
    """item_id -> definition (with a "source" of fishing or mining)."""
    items: dict[str, dict] = {}
    for entry in CONFIG.get("fishing", {}).get("catches", []):
        items[entry["id"]] = {**entry, "source": "fishing"}
    for entry in CONFIG.get("mining", {}).get("ores", []):
        items[entry["id"]] = {**entry, "source": "mining"}
    return items


def roll(table: list[dict], rng=None) -> dict:
    """Pick one entry from a config loot table by its weight.
    Pass a random.Random for a seeded (testable) roll."""
    rng = rng or random
    return rng.choices(table, weights=[entry["weight"] for entry in table], k=1)[0]
