"""The price authority: two independent markets, one resolver.

Grimm's design (2026-12-11): admins edit item prices through ONE
/edit command with a selection picker. Underneath, the markets are
structurally separate — different catalogs, different storage
namespaces — so editing one can never move the other:

- ``server-price``: the server shop catalog (config shop.items).
  Base price override ``price:<id>`` (the key /editprice always
  used), multiplier override ``servermult:<id>``.
- ``rpg-price``: RPG gear (buy base) plus fishing/mining loot (sell
  base). Base override ``rpgprice:<id>``, multiplier ``rpgmult:<id>``.

Final price = base x multiplier (the RPG shop then applies the daily
market swing on top for gear: base x swing x multiplier). The
multiplier is clamped to x2..x10; x1 means "no override" and clears
the key. Editing a base price rescales every derived final price.

Legacy fold: before this module, loot sell prices and RPG gear base
prices were edited through dotted /edit keys (``fishing.catches.N.
sell_price``, ``rpg.gear.N.price``). Those overrides still read as
the item's base price when no ``rpgprice:`` key exists, and editing
the item through the new editor writes ``rpgprice:`` and clears the
legacy key — one price authority per item from then on.

settings.cfg_for applies final prices into the effective config, so
every existing surface (server shop, /sell, inventory, catch worth,
RPG shop/buy) shows and charges the final price with no per-surface
math.
"""
import math

from core import db
from core.config import CONFIG

ALL_ITEMS = "__all_items__"
MARKETS = ("rpg-price", "server-price")
MAX_PRICE = 100_000_000

_NAMESPACES = {
    "server-price": ("price:", "servermult:"),
    "rpg-price": ("rpgprice:", "rpgmult:"),
}


def _legacy_key(item_id: str) -> str | None:
    """The pre-2026-12-11 dotted /edit key for an RPG-market item."""
    for i, gear in enumerate(CONFIG.get("rpg", {}).get("gear", [])):
        if gear["id"] == item_id:
            return f"rpg.gear.{i}.price"
    for i, catch in enumerate(CONFIG.get("fishing", {}).get("catches", [])):
        if catch["id"] == item_id:
            return f"fishing.catches.{i}.sell_price"
    for i, ore in enumerate(CONFIG.get("mining", {}).get("ores", [])):
        if ore["id"] == item_id:
            return f"mining.ores.{i}.sell_price"
    return None


def legacy_item_id(key: str) -> str | None:
    """Reverse of _legacy_key: which RPG item a dotted price key
    belongs to, or None."""
    for entry in catalog("rpg-price"):
        if _legacy_key(entry["id"]) == key:
            return entry["id"]
    return None


def catalog(market: str) -> list[dict]:
    """The market's items in display order: {id, name, kind, default}
    where kind is "buy" or "sell" (which side the base price is) and
    default is the shipped base price."""
    if market == "server-price":
        return [{"id": i["id"], "name": i["name"], "kind": "buy",
                 "default": i["price"]} for i in CONFIG["shop"]["items"]]
    if market == "rpg-price":
        out = [{"id": g["id"], "name": g["name"], "kind": "buy",
                "default": g["price"]}
               for g in CONFIG.get("rpg", {}).get("gear", [])]
        for table in ("fishing", "mining"):
            key = "catches" if table == "fishing" else "ores"
            out += [{"id": e["id"], "name": e["name"], "kind": "sell",
                     "default": e["sell_price"]}
                    for e in CONFIG.get(table, {}).get(key, [])]
        return out
    return []


def _parse_number(raw, fallback):
    try:
        value = float(raw)
    except (TypeError, ValueError):
        return fallback
    # A hand-edited or corrupt row must never take cfg_for down
    # guild-wide: non-finite or negative stored values read as the
    # shipped default instead.
    if not math.isfinite(value) or value < 0:
        return fallback
    return value


def state(guild_id: int, market: str, item_id: str,
          overrides: dict | None = None) -> dict | None:
    """One item's price state in one market, or None when the item is
    not in that market: {id, name, kind, base, multiplier, final}.
    Base resolution: namespaced override, then legacy dotted
    override (RPG market only), then the shipped default."""
    entry = next((i for i in catalog(market) if i["id"] == item_id), None)
    if entry is None:
        return None
    if overrides is None:
        overrides = db.get_overrides(guild_id)
    base_key, mult_key = _NAMESPACES[market]
    base = entry["default"]
    if base_key + item_id in overrides:
        base = int(_parse_number(overrides[base_key + item_id], base))
    elif market == "rpg-price":
        legacy = _legacy_key(item_id)
        if legacy and legacy in overrides:
            base = int(_parse_number(overrides[legacy], base))
    multiplier = _parse_number(overrides.get(mult_key + item_id), 1)
    if multiplier == int(multiplier):
        multiplier = int(multiplier)
    return {**entry, "base": base, "multiplier": multiplier,
            "final": max(0, round(base * multiplier))}


def apply_to_cfg(cfg: dict, overrides: dict) -> None:
    """Fold final prices into an effective-config dict in place:
    server shop items, RPG gear, and loot sell prices. Called by
    settings.cfg_for after dotted overrides land, so the namespaced
    price authority always wins over a legacy dotted key."""
    for item in cfg.get("shop", {}).get("items", []):
        st = state(0, "server-price", item["id"], overrides)
        if st:
            item["price"] = st["final"]
    for gear in cfg.get("rpg", {}).get("gear", []):
        st = state(0, "rpg-price", gear["id"], overrides)
        if st:
            gear["price"] = st["final"]
    for table, key in (("fishing", "catches"), ("mining", "ores")):
        for entry in cfg.get(table, {}).get(key, []):
            st = state(0, "rpg-price", entry["id"], overrides)
            if st:
                entry["sell_price"] = st["final"]


def validate_multiplier(multiplier: float) -> str | None:
    """None when acceptable (x1 clears, x2..x10 sets), else the
    refusal line."""
    if multiplier == 1 or 2 <= multiplier <= 10:
        return None
    return ("Multiplier must be **x1** (clears the override) or "
            "between **x2** and **x10**.")


def apply_edit(guild_id: int, actor_id: int, market: str, item_id: str,
               price: int | None, multiplier: float | None) -> tuple[str, bool]:
    """Apply one market edit (one item or ALL_ITEMS). Returns
    (text, refused). Validation lives here so every caller shares
    it; the slash command is a thin wrapper."""
    if market not in MARKETS:
        return "Pick a selection first: rpg-price, server-price, or economy.", True
    items = catalog(market)
    if item_id == ALL_ITEMS:
        targets = items
    else:
        targets = [i for i in items if i["id"] == item_id]
        if not targets:
            return "Pick an item from the list that pops up while you type.", True
    if price is None and multiplier is None:
        return "Give a **price**, a **multiplier**, or both.", True
    if price is not None and not 0 <= price <= MAX_PRICE:
        return f"Price must be between 0 and {MAX_PRICE:,}.", True
    if multiplier is not None:
        refusal = validate_multiplier(multiplier)
        if refusal:
            return refusal, True
    base_key, mult_key = _NAMESPACES[market]
    market_name = "RPG market" if market == "rpg-price" else "server market"
    writes, audits = [], []
    for entry in targets:
        before = state(guild_id, market, entry["id"])
        suffix = " (ALL)" if item_id == ALL_ITEMS else ""
        if price is not None:
            writes.append((base_key + entry["id"], str(price)))
            if market == "rpg-price":
                legacy = _legacy_key(entry["id"])
                if legacy:
                    writes.append((legacy, None))
            audits.append((actor_id, market, entry["id"],
                           "price" + suffix, str(before["base"]), str(price)))
        if multiplier is not None:
            shown = int(multiplier) if multiplier == int(multiplier) else multiplier
            writes.append((mult_key + entry["id"],
                           None if multiplier == 1 else str(shown)))
            audits.append((actor_id, market, entry["id"],
                           "multiplier" + suffix, str(before["multiplier"]),
                           str(shown)))
    db.apply_price_writes(guild_id, writes, audits)
    lines = []
    if item_id == ALL_ITEMS:
        what = f"all {len(targets)} {market_name} items"
        bits = []
        if price is not None:
            bits.append(f"base price **{price:,}**")
        if multiplier is not None:
            bits.append("multiplier cleared (x1)" if multiplier == 1
                        else f"multiplier **x{multiplier:g}**")
        lines.append(f"⚙️ **{what}**: " + ", ".join(bits) + ".")
    else:
        after = state(guild_id, market, targets[0]["id"])
        side = "sells for" if after["kind"] == "sell" else "costs"
        lines.append(
            f"⚙️ **{after['name']}** ({market_name}): base **{after['base']:,}**, "
            f"multiplier **x{after['multiplier']:g}** — {side} **{after['final']:,}**"
            + (" before the daily market swing." if market == "rpg-price"
               and after["kind"] == "buy" else "."))
    return "\n".join(lines), False
