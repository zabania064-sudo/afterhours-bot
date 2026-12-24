"""Who may use AHC's staff commands — two tiers (Grimm's model, 2026-12-08).

- **Key Role** (/keyrole): the EDITING system. The highest key in the
  bot: settings, prices, setup, role assignment. Given only to
  members recognized as trustworthy. Its holders also pass every
  managing check: the highest key opens the lower doors too. Two
  slots (2026-12-11): slot 1 is the server's Key Role; slot 2 is
  Grimm's alone, so he can hold a key without sharing slot 1.
  Either slot passing means key access.
- **Staff Role** (/staffrole): the MANAGING system. Day-to-day staff
  work: give/take, setlevel, the boards, purchase duty. Holders do
  NOT pass editing checks once a Key Role exists.

Recovery is never lost: the server owner passes both tiers always,
and while BOTH key slots are empty the managing tier can still edit
(that is how the first key gets set). Once either slot is set, the
bootstrap closes. With nothing configured at all, the
Manage Server permission passes both, as it always has.
"""
from core.settings import cfg_for


def _holds(member, role_id: int) -> bool:
    return any(role.id == role_id for role in getattr(member, "roles", []))


def key_role_ids(cfg: dict) -> list[int]:
    """Both Key Role slots from effective config (slot 2 is Grimm's
    alone). Empty slots are simply absent."""
    ids = []
    for key in ("key_role_id", "key_role2_id"):
        raw = cfg.get(key)
        if raw:
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                continue
    return ids


def _holds_any_key(member, cfg: dict) -> bool:
    return any(_holds(member, rid) for rid in key_role_ids(cfg))


def _in_guild(interaction) -> bool:
    return interaction.guild is not None and interaction.guild_id is not None


def is_staff_member(guild, member) -> bool:
    """The MANAGING tier for a bare member (message listeners have no
    interaction): the server owner, Key Role holders, staff-role
    holders, or — with nothing configured at all — the Manage Server
    permission."""
    if guild is None or member is None:
        return False
    if member.id == guild.owner_id:
        return True
    cfg = cfg_for(guild.id)
    if _holds_any_key(member, cfg):
        return True
    role_ids = cfg.get("staff_role_ids") or []
    if any(_holds(member, int(rid)) for rid in role_ids):
        return True
    if not key_role_ids(cfg) and not role_ids:
        perms = getattr(member, "guild_permissions", None)
        return bool(perms and perms.manage_guild)
    return False


def is_staff(interaction) -> bool:
    """The MANAGING tier, interaction-shaped (see is_staff_member)."""
    if not _in_guild(interaction):
        return False
    return is_staff_member(interaction.guild, interaction.user)


def holds_key(interaction) -> bool:
    """The EDITING tier: the server owner, holders of either Key
    Role slot, or — while BOTH slots are empty — the managing tier,
    which is the bootstrap that sets the first key."""
    if not _in_guild(interaction):
        return False
    member = interaction.user
    if member.id == interaction.guild.owner_id:
        return True
    cfg = cfg_for(interaction.guild_id)
    if key_role_ids(cfg):
        return _holds_any_key(member, cfg)
    return is_staff(interaction)


def can_manage_key(interaction) -> bool:
    """Gate for /keyrole itself: the editing tier, which already
    carries the recovery paths (owner always; the managing tier
    while no key is set)."""
    return holds_key(interaction)


def staff_check(interaction) -> bool:
    """app_commands.check predicate for managing commands."""
    return is_staff(interaction)


def key_check(interaction) -> bool:
    """app_commands.check predicate for editing commands."""
    return holds_key(interaction)


# Every predicate that marks a command as a staff tool, either tier.
# The staff-channel gate in bot.py reads this registry; a module whose
# check predates the registry (revive's owner/Key-only editor) adds
# itself on import.
STAFF_CHECKS = [staff_check, key_check]


def is_staff_command(command) -> bool:
    """True when a slash command, or any group above it, carries one
    of the staff predicates — how the staff-channel gate tells desk
    work from everything else."""
    node = command
    while node is not None:
        for predicate in getattr(node, "checks", []):
            if predicate in STAFF_CHECKS:
                return True
        node = getattr(node, "parent", None)
    return False
