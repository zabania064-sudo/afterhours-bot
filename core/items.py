"""The item registry: every item in the bot, in one normalized list.

Item definitions live where they always have — shop goods (including
the seven wedding-ring tiers) in config.json under shop.items, catches
under fishing.catches, ores under mining.ores. This module only
AGGREGATES them; nothing is duplicated, so a price or sell value edited
in config shows up on every surface at once. The catalogue (/catalogue),
/buy's id resolution and — later — the RPG all read this one list.

Entry shape:
    id          the stable item id ("ring_red_ruby", "moonfish")
    name        display name
    category    the catalogue bucket: "Shop", "Rings", "Fishing", "Mining"
    description one line of flavor / what it does
    buy_price   AHC to buy one, or None when it isn't sold
    sell_price  AHC it sells for, or None when it can't be sold
    source      how you get it — the same token as category
    emoji       display emoji when the source table carries one, else ""
"""
from core import family, loot
from core.config import CONFIG

_CODE = CONFIG["currency_code"]

CATEGORIES = ["Shop", "Rings", "Fishing", "Mining"]


def _shop_entry(item: dict) -> dict:
    is_ring = item.get("kind") == "wedding_ring" or item["id"] in family.RING_TIER_IDS
    bucket = "Rings" if is_ring else "Shop"
    return {
        "id": item["id"],
        "name": item["name"],
        "category": bucket,
        "description": item.get("description", ""),
        "buy_price": item["price"],
        "sell_price": None,
        "source": bucket,
        "emoji": "💍" if is_ring else "",
    }


def _loot_entry(entry: dict) -> dict:
    bucket = "Fishing" if entry["source"] == "fishing" else "Mining"
    return {
        "id": entry["id"],
        "name": entry["name"],
        "category": bucket,
        "description": f"{entry['rarity'].capitalize()} {'catch' if bucket == 'Fishing' else 'ore'}.",
        "buy_price": None,
        "sell_price": entry["sell_price"],
        "source": bucket,
        "emoji": entry.get("emoji", ""),
    }


def registry() -> dict[str, dict]:
    """item_id -> entry, for every item in the bot. Built fresh from
    config on each call (like loot.catalog()), so it can never go stale
    against the tables it aggregates."""
    items: dict[str, dict] = {}
    for item in CONFIG["shop"]["items"]:
        entry = _shop_entry(item)
        items[entry["id"]] = entry
    for entry in loot.catalog().values():
        items[entry["id"]] = _loot_entry(entry)
    return items


def all_items() -> list[dict]:
    """Every entry, grouped by category in CATEGORIES order, config
    order inside each group — the catalogue's default listing."""
    reg = registry()
    return sorted(reg.values(), key=lambda e: CATEGORIES.index(e["category"]))


def get(item_id: str) -> dict | None:
    """One entry by its exact id, or None."""
    return registry().get(item_id)


def search(query: str | None = None, category: str | None = None) -> list[dict]:
    """Entries filtered by catalogue bucket and/or a text query matched
    (case-insensitively) against name and id. No filters = everything."""
    entries = all_items()
    if category is not None:
        entries = [e for e in entries if e["category"] == category]
    if query:
        q = query.strip().lower()
        entries = [e for e in entries if q in e["name"].lower() or q in e["id"].lower()]
    return entries


def obtain_text(entry: dict) -> str:
    """The short "how do you get it" phrase for a catalogue line."""
    if entry["source"] == "Rings":
        return "Buy in /shop (Rings shelf)"
    if entry["source"] == "Shop":
        return "Buy in /shop"
    if entry["source"] == "Fishing":
        return "Not sold — catch with /fish"
    return "Not sold — mine with /mining"


def buy_refusal(entry: dict) -> str:
    """Why this catalogue item can't be bought, and how it IS obtained
    — the refusal /buy and ahc buy share for ids that aren't sold
    (a fish, an ore)."""
    if entry["source"] == "Fishing":
        how = "catch it with /fish"
    elif entry["source"] == "Mining":
        how = "dig it up with /mining"
    else:
        how = "it isn't sold anywhere"
    text = f"**{entry['name']}** isn't sold in the shop — {how}."
    if entry["sell_price"] is not None:
        text += f" It sells for **{entry['sell_price']:,}** {_CODE}."
    return text
