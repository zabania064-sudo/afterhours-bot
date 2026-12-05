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
    category    the catalogue bucket: "Shop", "Rings", "Fishing",
                "Mining", "Tools"
    description one line of flavor / what it does
    buy_price   AHC to buy one, or None when it isn't sold
    sell_price  AHC it sells for, or None when it can't be sold
    source      how you get it — the same token as category
    emoji       display emoji when the source table carries one, else ""
    number      the catalogue number (#1, #2, …) — the entry's position
                in all_items() order (Shop, Rings, Fishing, Mining,
                Tools; config order inside each), so it is stable
                across restarts and /buy accepts it ("#3" or "3")
"""
from core import family, loot
from core.config import CONFIG

_CODE = CONFIG["currency_code"]

CATEGORIES = ["Shop", "Rings", "Fishing", "Mining", "Tools"]


def _shop_entry(item: dict) -> dict:
    is_ring = item.get("kind") == "wedding_ring" or item["id"] in family.RING_TIER_IDS
    is_tool = item.get("kind") == "pickaxe"
    bucket = "Rings" if is_ring else "Tools" if is_tool else "Shop"
    return {
        "id": item["id"],
        "name": item["name"],
        "category": bucket,
        "description": item.get("description", ""),
        "buy_price": item["price"],
        "sell_price": None,
        "source": bucket,
        "emoji": "💍" if is_ring else "⛏️" if is_tool else "",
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
    against the tables it aggregates. Each entry is stamped with its
    catalogue number before returning (see _ordered)."""
    items: dict[str, dict] = {}
    for item in CONFIG["shop"]["items"]:
        entry = _shop_entry(item)
        items[entry["id"]] = entry
    for entry in loot.catalog().values():
        items[entry["id"]] = _loot_entry(entry)
    for number, entry in enumerate(_ordered(items.values()), start=1):
        entry["number"] = number
    return items


def _ordered(entries) -> list[dict]:
    """The catalogue order: grouped by category in CATEGORIES order,
    config order inside each group (the sort is stable and the registry
    is built in config order). Numbers follow this order."""
    return sorted(entries, key=lambda e: CATEGORIES.index(e["category"]))


def all_items() -> list[dict]:
    """Every entry in catalogue order — the catalogue's default listing.
    Entry #n sits at index n-1."""
    return _ordered(registry().values())


def get(item_id: str) -> dict | None:
    """One entry by its exact id, or None."""
    return registry().get(item_id)


def by_number(number: int) -> dict | None:
    """One entry by its catalogue number (#1 is the first entry), or
    None when the number is out of range."""
    entries = all_items()
    if 1 <= number <= len(entries):
        return entries[number - 1]
    return None


def catalogue_number(query) -> int | None:
    """Parse a catalogue-number query — "#3" or "3" — into the number,
    or None when the query isn't one. Lets /buy tell an out-of-range
    number apart from a name that simply matches nothing."""
    if query is None:
        return None
    text = str(query).strip()
    if text.startswith("#"):
        text = text[1:].strip()
    if text.isdigit():
        return int(text)
    return None


def resolve(query) -> tuple[dict | None, list[dict]]:
    """Resolve a /buy query to one catalogue entry. Accepts, in order:
    a catalogue number ("#3" or "3"), an exact id, an exact name
    (case-insensitive), then a partial name match (falling back to a
    partial id match). Returns (entry, matches): entry is the one item
    when the query resolves cleanly; matches is the candidate list
    when a partial query fits several items (entry is None then), and
    both are empty/None when nothing fits at all."""
    if query is None:
        return None, []
    text = str(query).strip()
    if not text:
        return None, []
    number = catalogue_number(text)
    if number is not None:
        return by_number(number), []
    entries = all_items()
    low = text.lower()
    for entry in entries:
        if entry["id"].lower() == low:
            return entry, []
    for entry in entries:
        if entry["name"].lower() == low:
            return entry, []
    matches = [e for e in entries if low in e["name"].lower()]
    if not matches:
        matches = [e for e in entries if low in e["id"].lower()]
    if len(matches) == 1:
        return matches[0], []
    return None, matches


def ambiguous_text(query, matches: list[dict]) -> str:
    """The refusal for a buy query that fits several items: name them
    with their catalogue numbers and ask for the pick — nothing is
    charged on this path."""
    listing = " · ".join(f"**#{e['number']}** {e['name']}" for e in matches)
    return (f"`{query}` could be more than one item — pick by catalogue number:\n{listing}\n"
            f"Buy one with /buy #<number>.")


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
    if entry["source"] == "Tools":
        return "Buy in /shop (Tools shelf)"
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
