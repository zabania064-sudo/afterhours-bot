"""Pickaxe tiers: the stat rules behind mining's tool ladder.

The tier table itself (cooldown, XP multiplier, luck, durability) lives
in config.json under mining.pickaxes — this module only reads it.
Ownership (per-tier stacks + the in-hand one's remaining uses) lives in
core/db.py; the mining cog asks here which pickaxe swings, what stats
it carries, and how its luck bends the ore roll.
"""


def tiers(cfg: dict) -> list[dict]:
    """The tier table, lowest tier first."""
    return sorted(cfg["mining"].get("pickaxes", []), key=lambda t: t["tier"])


def tier_by_id(cfg: dict, tier_id: str) -> dict | None:
    for tier in tiers(cfg):
        if tier["id"] == tier_id:
            return tier
    return None


def best_owned(cfg: dict, rows) -> dict | None:
    """The tier dict of the best pickaxe in a member's stacks (the
    db.get_pickaxes rows), or None when they hold none — mining then
    goes bare-handed at the base rates. Highest tier wins; quantity
    never beats tier."""
    held = {row["tier_id"] for row in rows if row["qty"] > 0}
    for tier in reversed(tiers(cfg)):
        if tier["id"] in held:
            return tier
    return None


def stats(cfg: dict, tier: dict | None) -> tuple[int, float, float]:
    """(cooldown_seconds, xp_mult, luck) for a swing: the tier's own
    numbers, or the mining section's base rates bare-handed — exactly
    the pre-pickaxe behavior, no nerf for having no tool."""
    base = cfg["mining"]
    if tier is None:
        return base["cooldown_seconds"], 1.0, 1.0
    return tier["cooldown_seconds"], tier["xp_mult"], tier["luck"]


def ore_weights(ores: list[dict], luck: float) -> list[float]:
    """The luck mechanism: the weights of the BETTER HALF of the ore
    table scale by `luck`; the common half is untouched. "Better" is
    by sell price: an ore counts as better-half when its sell price is
    strictly above the table's median sell price (with the shipped
    10-ore table that is exactly the top 5: gold and up). At luck 1.0
    the result is the table's raw weights, so bare hands roll exactly
    as they always have."""
    if not ores:
        return []
    prices = sorted(ore["sell_price"] for ore in ores)
    n = len(prices)
    median = prices[n // 2] if n % 2 else (prices[n // 2 - 1] + prices[n // 2]) / 2
    return [ore["weight"] * luck if ore["sell_price"] > median else ore["weight"]
            for ore in ores]
