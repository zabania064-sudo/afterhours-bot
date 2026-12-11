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

CATEGORIES = ["Shop", "Rings", "Fishing", "Mining", "Tools", "RPG"]

# RPG gear emoji by equipment slot (special items override by id below).
_RPG_SLOT_EMOJI = {"weapon": "⚔️", "armor": "🛡️", "accessory": "💍", "consumable": "🧪"}
_RPG_SPECIAL_EMOJI = {"rpg_heros_diary": "📖", "rpg_fruit_yggdrasil": "🍎",
                      "rpg_demons_crown": "👑", "rpg_demon_king_sword": "🗡️"}


def _rpg_description(entry: dict) -> str:
    """One line for an RPG entry, built from its stat block the way the
    RPG shop shows it ("+35 ATK"); consumables describe their effect,
    and the one-off specials keep the flavor line config gives them."""
    stats = entry.get("stats", {})
    if stats:
        parts = []
        for key, value in stats.items():
            if key == "dmg_pct":
                parts.append(f"+{value}% damage")
            elif key == "crit":
                parts.append(f"+{value}% CRIT")
            else:
                parts.append(f"+{value} {key.upper()}")
        return ", ".join(parts)
    if entry.get("heal"):
        return f"Restores {entry['heal']} HP when used."
    if entry.get("atk_buff_pct"):
        return f"+{entry['atk_buff_pct']}% ATK for one battle when used."
    return entry.get("description", "")


def _rpg_entry(entry: dict, special: bool) -> dict:
    item_id = entry["id"]
    emoji = _RPG_SPECIAL_EMOJI.get(item_id) or _RPG_SLOT_EMOJI.get(entry.get("slot"), "")
    return {
        "id": item_id,
        "name": entry["name"],
        "category": "RPG",
        "description": _rpg_description(entry),
        "buy_price": None,
        "sell_price": None,
        "source": "RPG",
        "emoji": emoji,
        "tradeable": False,
        "rpg_special": special,
    }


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
        "tradeable": True,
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
        "tradeable": True,
    }


def registry(guild_id: int | None = None) -> dict[str, dict]:
    """item_id -> entry, for every item in the bot. Built fresh from
    config on each call (like loot.catalog()), so it can never go stale
    against the tables it aggregates. With a guild_id, prices resolve
    through that guild's effective config (final overridden prices);
    without one, shipped defaults. Each entry is stamped with its
    catalogue number before returning (see _ordered)."""
    if guild_id is not None:
        from core.settings import cfg_for
        cfg = cfg_for(guild_id)
        shop_items = cfg["shop"]["items"]
        loot_entries = loot.catalog_for(guild_id).values()
    else:
        shop_items = CONFIG["shop"]["items"]
        loot_entries = loot.catalog().values()
    items: dict[str, dict] = {}
    for item in shop_items:
        entry = _shop_entry(item)
        items[entry["id"]] = entry
    for entry in loot_entries:
        items[entry["id"]] = _loot_entry(entry)
    # RPG gear and specials ride LAST (the "RPG" bucket sorts last in
    # CATEGORIES), so every pre-RPG catalogue number stays exactly as
    # it was. They are soulbound: listed, never sold by /buy, never
    # tradeable — the RPG shop is their only storefront.
    rpg_cfg = CONFIG.get("rpg", {})
    for entry in rpg_cfg.get("gear", []):
        items[entry["id"]] = _rpg_entry(entry, special=False)
    for entry in rpg_cfg.get("special_items", []):
        items[entry["id"]] = _rpg_entry(entry, special=True)
    for number, entry in enumerate(_ordered(items.values()), start=1):
        entry["number"] = number
    return items


def _ordered(entries) -> list[dict]:
    """The catalogue order: grouped by category in CATEGORIES order,
    config order inside each group (the sort is stable and the registry
    is built in config order). Numbers follow this order."""
    return sorted(entries, key=lambda e: CATEGORIES.index(e["category"]))


def all_items(guild_id: int | None = None) -> list[dict]:
    """Every entry in catalogue order — the catalogue's default listing.
    Entry #n sits at index n-1."""
    return _ordered(registry(guild_id).values())


def get(item_id: str, guild_id: int | None = None) -> dict | None:
    """One entry by its exact id, or None."""
    return registry(guild_id).get(item_id)


def by_number(number: int, guild_id: int | None = None) -> dict | None:
    """One entry by its catalogue number (#1 is the first entry), or
    None when the number is out of range."""
    entries = all_items(guild_id)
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


def resolve(query, guild_id: int | None = None) -> tuple[dict | None, list[dict]]:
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
        return by_number(number, guild_id), []
    entries = all_items(guild_id)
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


def search(query: str | None = None, category: str | None = None,
           guild_id: int | None = None) -> list[dict]:
    """Entries filtered by catalogue bucket and/or a text query matched
    (case-insensitively) against name and id. No filters = everything."""
    entries = all_items(guild_id)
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
    if entry["source"] == "RPG":
        if entry.get("rpg_special"):
            return "Not sold anywhere"
        return "Sold at the RPG shop (/rpg shop)"
    return "Not sold — mine with /mining"


def buy_refusal(entry: dict) -> str:
    """Why this catalogue item can't be bought, and how it IS obtained
    — the refusal /buy and ahc buy share for ids that aren't sold
    (a fish, an ore)."""
    if entry["source"] == "RPG" and not entry.get("rpg_special"):
        return (f"**{entry['name']}** isn't sold in the shop — "
                f"buy it at the RPG shop with /rpg shop.")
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
