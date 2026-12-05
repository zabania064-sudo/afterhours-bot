"""Phase 5 family rules: bank routing for married couples, marriage /
adoption requirement checks, the cheating penalty, and the divorce
execution (penalty, joint-bank split, child links).

Money semantics that the rest of the bot relies on:
- A married couple can MERGE their personal banks into the marriage's
  joint_bank. While merged, effective_bank() reads the joint account
  for BOTH spouses and set_effective_bank() writes it; deposits,
  withdrawals and every bank check go through these two helpers.
- Divorce charges the requester first (wallet, then personal bank,
  then the joint account), THEN splits whatever joint money remains
  evenly — an odd remainder of 1 goes to the wife.
"""
import time

from core import db
from core.settings import cfg_for


def marriage_cfg(guild_id: int) -> dict:
    return cfg_for(guild_id)["marriage"]


def spouse_of(marriage, user_id: int) -> int:
    return marriage["wife_id"] if marriage["husband_id"] == user_id else marriage["husband_id"]


def is_merged(marriage) -> bool:
    return marriage is not None and marriage["joint_bank"] is not None


def effective_bank(guild_id: int, user_id: int) -> int:
    """The bank balance this user actually controls: the joint account
    when their marriage is merged, else their personal bank."""
    marriage = db.get_marriage(guild_id, user_id)
    if is_merged(marriage):
        return marriage["joint_bank"]
    return db.get_user(guild_id, user_id)["bank"]


def set_effective_bank(guild_id: int, user_id: int, amount: int) -> None:
    marriage = db.get_marriage(guild_id, user_id)
    if is_merged(marriage):
        db.set_joint_bank(marriage["id"], max(0, amount))
    else:
        db.update(guild_id, user_id, bank=max(0, amount))


def add_effective_bank(guild_id: int, user_id: int, delta: int) -> int:
    new_value = max(0, effective_bank(guild_id, user_id) + delta)
    set_effective_bank(guild_id, user_id, new_value)
    return new_value


# ---------------- restrictions (cheating penalty) ----------------

def restricted_seconds(guild_id: int, user_id: int) -> float:
    """Seconds left on the user's games restriction (0 = not restricted)."""
    user = db.get_user(guild_id, user_id)
    return max(0.0, user["restricted_until"] - time.time())


def is_restricted(guild_id: int, user_id: int) -> bool:
    return restricted_seconds(guild_id, user_id) > 0


def fmt_duration(seconds: float) -> str:
    """Human length from total seconds: "1d", "2h 15m", "45s". Seconds
    only show when nothing bigger does, so day-scale lengths stay terse."""
    seconds = int(seconds)
    days, rem = divmod(seconds, 86400)
    hours, rem = divmod(rem, 3600)
    mins, secs = divmod(rem, 60)
    parts = []
    if days:
        parts.append(f"{days}d")
    if hours:
        parts.append(f"{hours}h")
    if mins:
        parts.append(f"{mins}m")
    if secs and not parts:
        parts.append(f"{secs}s")
    return " ".join(parts) or "0s"


_DURATION_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400}


def parse_duration(text) -> int | None:
    """Parse a staff-typed duration into total seconds: "30s", "15m",
    "2h", "1d"; a bare number means seconds. None for anything else
    (empty, negative, decimal, unknown unit)."""
    if text is None:
        return None
    s = str(text).strip().lower()
    if not s:
        return None
    mult = 1
    if s[-1] in _DURATION_UNITS:
        mult = _DURATION_UNITS[s[-1]]
        s = s[:-1]
    if not s.isdigit():
        return None
    return int(s) * mult


def restriction_text(guild_id: int, user_id: int) -> str:
    return (f"🚫 You're restricted from games for "
            f"**{fmt_duration(restricted_seconds(guild_id, user_id))}** more "
            f"— the cheating penalty (marrying while already married).")


def clear_restriction(guild_id: int, user_id: int) -> float:
    """Staff reset of the cheating games restriction: clears the timer
    ONLY — the fine is never refunded. Returns how many seconds were
    remaining, 0 when there was no active restriction."""
    remaining = restricted_seconds(guild_id, user_id)
    if remaining > 0:
        db.update(guild_id, user_id, restricted_until=0)
    return remaining


def apply_cheat_penalty(guild_id: int, user_id: int) -> tuple[int, float]:
    """Fine + games restriction for trying to marry while married.
    The fine comes out of the wallet first, then the (effective) bank,
    taking only what is actually there. The restriction applies either
    way. Returns (fine_taken, restricted_until)."""
    cfg = marriage_cfg(guild_id)
    fine = cfg["cheat_fine"]
    user = db.get_user(guild_id, user_id)
    from_wallet = min(fine, user["wallet"])
    rest = fine - from_wallet
    from_bank = min(rest, effective_bank(guild_id, user_id)) if rest else 0
    if from_wallet:
        db.add_wallet(guild_id, user_id, -from_wallet)
    if from_bank:
        add_effective_bank(guild_id, user_id, -from_bank)
    until = time.time() + cfg["cheat_restrict_seconds"]
    db.update(guild_id, user_id, restricted_until=until)
    return from_wallet + from_bank, until


# ---------------- remarriage cooldown (after a divorce) ----------------

def remarry_cooldown_left(guild_id: int, user_id: int, at: float | None = None) -> float:
    """Seconds until this user may marry again after a divorce
    (0 = free to marry). Runs from the divorced_at stamp on their most
    recent divorced marriage; never-married users are never on it."""
    days = marriage_cfg(guild_id)["divorce_remarry_cooldown_days"]
    if days <= 0:
        return 0.0
    divorced_at = db.last_divorced_at(guild_id, user_id)
    if not divorced_at:
        return 0.0
    now_ts = time.time() if at is None else at
    return max(0.0, divorced_at + days * 86400 - now_ts)


def remarry_block_text(guild_id: int, user_id: int) -> str | None:
    """Why this user can't marry right now (cooldown only), or None."""
    left = remarry_cooldown_left(guild_id, user_id)
    if left <= 0:
        return None
    days = marriage_cfg(guild_id)["divorce_remarry_cooldown_days"]
    return (f"on a remarriage cooldown — **{fmt_duration(left)}** left of the "
            f"**{days}** day wait after a divorce")


# ---------------- requirement checks ----------------

def check_marry(guild_id: int, husband_id: int, wife_id: int) -> list[str]:
    """Unmet marriage requirements as plain sentences (empty = good to
    go). Already-married is NOT checked here — that is the cheating
    path, handled by the caller."""
    cfg = marriage_cfg(guild_id)
    problems = []
    husband = db.get_user(guild_id, husband_id)
    wife = db.get_user(guild_id, wife_id)
    if husband["level"] < cfg["marry_level"]:
        problems.append(f"the husband is level **{husband['level']}** — marriage needs level **{cfg['marry_level']}**")
    if wife["level"] < cfg["marry_level"]:
        problems.append(f"the wife is level **{wife['level']}** — marriage needs level **{cfg['marry_level']}**")
    h_bank = effective_bank(guild_id, husband_id)
    if h_bank < cfg["marry_husband_bank"]:
        problems.append(f"the husband's bank holds **{h_bank:,}** AHC — marriage needs **{cfg['marry_husband_bank']:,}**")
    w_bank = effective_bank(guild_id, wife_id)
    if w_bank < cfg["marry_wife_bank"]:
        problems.append(f"the wife's bank holds **{w_bank:,}** AHC — marriage needs **{cfg['marry_wife_bank']:,}**")
    return problems


def check_adopt(guild_id: int, adopter_id: int) -> list[str]:
    cfg = marriage_cfg(guild_id)
    problems = []
    user = db.get_user(guild_id, adopter_id)
    if user["level"] < cfg["adopt_level"]:
        problems.append(f"you're level **{user['level']}** — adoption needs level **{cfg['adopt_level']}**")
    bank = effective_bank(guild_id, adopter_id)
    if bank < cfg["adopt_bank"]:
        problems.append(f"your bank holds **{bank:,}** AHC — adoption needs **{cfg['adopt_bank']:,}**")
    return problems


def check_sibling(guild_id: int, asker_id: int, target_id: int) -> str | None:
    """Why these two can't become siblings, or None. The only price of
    a sibling bond is the level gate — BOTH members at sibling_level —
    and the pair must not already be directly related: spouses, a
    parent/child pair, or already siblings."""
    cfg = marriage_cfg(guild_id)
    need = cfg["sibling_level"]
    asker = db.get_user(guild_id, asker_id)
    if asker["level"] < need:
        return f"you're level **{asker['level']}** — sibling bonds need level **{need}** for both members"
    target = db.get_user(guild_id, target_id)
    if target["level"] < need:
        return f"they're level **{target['level']}** — sibling bonds need level **{need}** for both members"
    if db.get_sibling_link(guild_id, asker_id, target_id) is not None:
        return "You're already siblings."
    marriage = db.get_marriage(guild_id, asker_id)
    if marriage is not None and spouse_of(marriage, asker_id) == target_id:
        return "You're married to each other — spouses can't also be siblings."
    parents = db.get_parents(guild_id, target_id)
    if parents is not None and asker_id in (parents["parent_a"], parents["parent_b"]):
        return "They're your child — a parent and child can't also be siblings."
    parents = db.get_parents(guild_id, asker_id)
    if parents is not None and target_id in (parents["parent_a"], parents["parent_b"]):
        return "They're your parent — a parent and child can't also be siblings."
    return None


def check_child_candidate(guild_id: int, child_id: int, new_parent_ids) -> str | None:
    """Why this member can't become a child of these parents, or None.
    One recorded family per member keeps the tree a tree."""
    if child_id in new_parent_ids:
        return "A parent can't be their own child."
    if db.get_parents(guild_id, child_id) is not None:
        return "That member already has a recorded family in this server."
    return None


def family_fields(guild_id: int, user_id: int) -> list[tuple[str, str]]:
    """/profile fields for a member's recorded family (empty list when
    they have none, so profiles without family data stay unchanged)."""
    fields: list[tuple[str, str]] = []
    marriage = db.get_marriage(guild_id, user_id)
    if marriage is not None:
        from datetime import datetime, timezone
        since = datetime.fromtimestamp(marriage["married_at"], timezone.utc).strftime("%Y-%m-%d")
        value = f"💍 <@{spouse_of(marriage, user_id)}> (since {since})"
        if is_merged(marriage):
            value += " • banks merged"
        fields.append(("Spouse", value))
    children = db.get_children(guild_id, user_id)
    if children:
        fields.append(("Children", ", ".join(f"<@{r['child_id']}>" for r in children)))
    parents = db.get_parents(guild_id, user_id)
    if parents is not None:
        ps = [f"<@{parents['parent_a']}>"]
        if parents["parent_b"] is not None:
            ps.append(f"<@{parents['parent_b']}>")
        fields.append(("Parents", " & ".join(ps)))
    siblings = db.get_siblings(guild_id, user_id)
    if siblings:
        fields.append(("Siblings", ", ".join(
            f"<@{db.sibling_other(r, user_id)}>" for r in siblings)))
    return fields


def requirements_text(guild_id: int) -> str:
    cfg = marriage_cfg(guild_id)
    return (f"**Marriage requirements** — both partners level **{cfg['marry_level']}**; "
            f"husband's bank **{cfg['marry_husband_bank']:,}** AHC; "
            f"wife's bank **{cfg['marry_wife_bank']:,}** AHC. "
            f"The proposer needs a **Wedding Ring (any tier)** from the shop — it goes to the partner "
            f"on proposing. "
            f"After a divorce, both partners wait **{cfg['divorce_remarry_cooldown_days']} days** "
            f"before remarrying.")


def requirements_lines(guild_id: int) -> list[str]:
    """The same requirements as one clean line each — the marriage
    request embed lists them this way; requirements_text() above is
    the prose form the request text carries."""
    cfg = marriage_cfg(guild_id)
    return [
        f"Both partners: level **{cfg['marry_level']}** or higher",
        f"Husband's bank: **{cfg['marry_husband_bank']:,}** AHC",
        f"Wife's bank: **{cfg['marry_wife_bank']:,}** AHC",
        "Proposer needs a **Wedding Ring (any tier)** from the shop — it goes to the partner on proposing",
        f"After a divorce, both partners wait **{cfg['divorce_remarry_cooldown_days']} days** before remarrying",
    ]


# ---------------- wedding rings ----------------
# A proposal costs the proposer one wedding ring (bought in the shop).
# Filing moves the ring to the partner immediately, labeled with the
# proposer; the request row remembers WHICH ring it moved. A ceremony
# that completes settles the gift; one that doesn't (declined, timed
# out, called off) hands the ring back. Divorce never moves it — it
# was a gift — so remarrying takes a fresh ring like any proposal.
#
# Rings come in seven tiers, cheapest to grandest; ANY tier works for
# a proposal, and the proposal always sends the default pick — tiers
# are never named at propose time. The tier catalog lives here (item
# id, display name, gem word — the word is part of a tier's identity
# only, nothing picks by it) and mirrors the shop items in
# config.json — names and prices there are the staff-editable copy.

RING_TIERS = [
    ("ring_ivory_pearl", "Ivory Moon Pearl Ring", "pearl"),
    ("ring_azure_sapphire", "Azure Cascade Sapphire Ring", "sapphire"),
    ("ring_red_ruby", "Red Bloom Ruby Ring", "ruby"),
    ("ring_violet_amethyst", "Violet Hour Amethyst Ring", "amethyst"),
    ("ring_emerald_court", "Emerald Court Ring", "emerald"),
    ("ring_golden_topaz", "Golden Hour Topaz Ring", "topaz"),
    ("ring_obsidian_diamond", "Obsidian Crown Diamond Ring", "diamond"),
]
RING_TIER_IDS = [tier_id for tier_id, _name, _word in RING_TIERS]
RING_TIER_NAMES = {tier_id: name for tier_id, name, _word in RING_TIERS}
RING_TIER_WORDS = {word: tier_id for tier_id, _name, word in RING_TIERS}
# Rings minted before tiers existed (and db.add_ring's default) read
# as this tier — the old single Wedding Ring's slot in the ladder.
DEFAULT_RING_TIER = "ring_azure_sapphire"


def ring_tier_name(tier_id: str | None) -> str:
    return RING_TIER_NAMES.get(tier_id or "", "Wedding Ring")


def ring_tier_of(ring_row) -> str:
    """A ring row's tier, tolerating rows from before the column."""
    try:
        return ring_row["tier"] or DEFAULT_RING_TIER
    except (IndexError, KeyError, TypeError):
        return DEFAULT_RING_TIER


def ring_count(guild_id: int, user_id: int) -> int:
    return db.count_rings(guild_id, user_id)


def owns_ring(guild_id: int, user_id: int) -> bool:
    return ring_count(guild_id, user_id) > 0


def owns_ring_tier(guild_id: int, user_id: int, tier_id: str) -> bool:
    return db.count_rings(guild_id, user_id, tier_id) > 0


def _request_ring_id(request_row) -> int | None:
    try:
        return request_row["ring_id"]
    except (IndexError, KeyError, TypeError):
        return None


def give_proposal_ring(guild_id: int, request_row) -> int | None:
    """Move one of the proposer's rings to the partner and link it to
    the request — always the default pick (a shop-bought ring first,
    then the oldest held); a proposal cannot name a tier. Returns the
    ring id, or None when the proposer holds no ring (the filing gate
    normally refuses before this runs)."""
    ring = db.pick_ring_to_give(guild_id, request_row["user_id"])
    if ring is None:
        return None
    db.transfer_ring(ring["id"], request_row["partner_id"], request_row["user_id"])
    db.set_family_request_ring(request_row["id"], ring["id"])
    return ring["id"]


def return_proposal_ring(guild_id: int, request_row) -> bool:
    """Hand the request's ring back to the proposer (the ceremony
    didn't complete). True when a ring actually moved — it stays put
    if the partner no longer holds that ring."""
    ring_id = _request_ring_id(request_row)
    if ring_id is None:
        return False
    ring = db.get_ring(ring_id)
    if ring is None or ring["owner_id"] != request_row["partner_id"]:
        return False
    db.return_ring(ring_id, request_row["user_id"])
    return True


def settle_proposal_ring(guild_id: int, request_row) -> None:
    """The wedding completed: the ring stays with the recipient. If it
    had been handed back after an earlier failed ceremony and this
    retry completed, it is sent over again first — when the proposer
    still holds it."""
    ring_id = _request_ring_id(request_row)
    if ring_id is None:
        return
    ring = db.get_ring(ring_id)
    if ring is None:
        return
    if ring["owner_id"] == request_row["user_id"]:
        db.transfer_ring(ring_id, request_row["partner_id"], request_row["user_id"])
    if ring["owner_id"] in (request_row["user_id"], request_row["partner_id"]):
        db.settle_ring(ring_id)


def ring_labels(guild_id: int, user_id: int) -> list[str]:
    """Profile display lines for a member's rings: shop-bought rings
    group into one counted entry PER TIER, cheapest tier first; every
    gifted ring is its own entry labeled with its tier and who it
    came from."""
    rings = db.get_rings(guild_id, user_id)
    labels = []
    bought: dict[str, int] = {}
    for r in rings:
        if r["source_id"] is None:
            tier_id = ring_tier_of(r)
            bought[tier_id] = bought.get(tier_id, 0) + 1
    order = RING_TIER_IDS + [t for t in bought if t not in RING_TIER_NAMES]
    for tier_id in order:
        n = bought.get(tier_id, 0)
        if n == 1:
            labels.append(ring_tier_name(tier_id))
        elif n > 1:
            labels.append(f"{ring_tier_name(tier_id)} ×{n}")
    labels += [f"{ring_tier_name(ring_tier_of(r))} - <@{r['source_id']}>"
               for r in rings if r["source_id"] is not None]
    return labels


# ---------------- merge + divorce ----------------

def merge_banks(guild_id: int, marriage) -> int:
    """Move both personal banks into the joint account. Returns the
    joint total. No-op (returns the current joint) when already merged."""
    if is_merged(marriage):
        return marriage["joint_bank"]
    husband = db.get_user(guild_id, marriage["husband_id"])
    wife = db.get_user(guild_id, marriage["wife_id"])
    total = husband["bank"] + wife["bank"]
    db.update(guild_id, marriage["husband_id"], bank=0)
    db.update(guild_id, marriage["wife_id"], bank=0)
    db.set_joint_bank(marriage["id"], total)
    return total


def divorce_ready(marriage, cfg: dict) -> tuple[bool, int]:
    """(ready, whole days still to wait) against divorce_min_days."""
    try:
        married_at = marriage["married_at"]
    except TypeError:
        married_at = marriage.married_at
    age = time.time() - married_at
    need = cfg["divorce_min_days"] * 86400
    if age >= need:
        return True, 0
    remaining = need - age
    return False, int(remaining // 86400) + (1 if remaining % 86400 else 0)


def execute_divorce(guild_id: int, marriage, requester_id: int,
                    children_choice: str, keeper_id: int | None = None) -> dict:
    """Run the whole divorce money/link sequence in a fixed order:
    1. the requester pays the penalty — wallet, then personal bank,
       then the joint account; takes only what exists, never blocks;
    2. the remaining joint bank splits evenly (odd 1 to the wife);
    3. the couple's child links dissolve or move under the keeper;
    4. the marriage closes.
    children_choice is "dissolve", "keep" (keeper_id set) or "none"
    (the couple has no children). Returns a summary dict."""
    cfg = marriage_cfg(guild_id)
    husband_id, wife_id = marriage["husband_id"], marriage["wife_id"]

    penalty = cfg["divorce_penalty"]
    user = db.get_user(guild_id, requester_id)
    from_wallet = min(penalty, user["wallet"])
    rest = penalty - from_wallet
    from_bank = min(rest, user["bank"]) if rest else 0
    rest -= from_bank
    joint = marriage["joint_bank"]
    from_joint = min(rest, joint) if rest and joint is not None else 0
    if from_wallet:
        db.add_wallet(guild_id, requester_id, -from_wallet)
    if from_bank:
        db.update(guild_id, requester_id, bank=user["bank"] - from_bank)
    if joint is not None:
        joint -= from_joint

    split = {"husband": 0, "wife": 0}
    if joint is not None:
        half = joint // 2
        split = {"husband": half, "wife": joint - half}  # odd remainder to the wife
        if split["husband"]:
            h = db.get_user(guild_id, husband_id)
            db.update(guild_id, husband_id, bank=h["bank"] + split["husband"])
        if split["wife"]:
            w = db.get_user(guild_id, wife_id)
            db.update(guild_id, wife_id, bank=w["bank"] + split["wife"])

    children_moved = 0
    if children_choice == "dissolve":
        children_moved = db.dissolve_children_of_couple(guild_id, husband_id, wife_id)
    elif children_choice == "keep" and keeper_id is not None:
        children_moved = db.reassign_children_to_parent(guild_id, husband_id, wife_id, keeper_id)

    db.close_marriage(marriage["id"])
    return {
        "penalty_paid": from_wallet + from_bank + from_joint,
        "penalty_due": penalty,
        "split": split,
        "had_joint": marriage["joint_bank"] is not None,
        "children_moved": children_moved,
    }
