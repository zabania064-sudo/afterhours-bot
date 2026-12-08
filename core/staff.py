"""Who may use AHC's staff commands.

Gate order:
1. **Key Role** — if the server has set one (config "key_role_id" or
   /keyrole), ONLY its holders pass. Admins included: admin permissions
   do not substitute for the key. (Recovery is never lost: the server owner
   can always manage the key itself — see can_manage_key — and can simply
   re-grant the role, since the owner controls all roles.)
2. **Staff roles** — if any are configured (/staffrole), holders pass.
3. **Owner** — passes when no key is set.
4. **Fallback** — with nothing configured, the Manage Server permission.
"""
from core.settings import cfg_for


def _holds(member, role_id: int) -> bool:
    return any(role.id == role_id for role in getattr(member, "roles", []))


def is_staff(interaction) -> bool:
    if interaction.guild is None or interaction.guild_id is None:
        return False
    member = interaction.user
    cfg = cfg_for(interaction.guild_id)
    key_role = cfg.get("key_role_id")
    if key_role:
        return _holds(member, int(key_role))
    if member.id == interaction.guild.owner_id:
        return True
    role_ids = cfg.get("staff_role_ids") or []
    if role_ids:
        return any(_holds(member, int(rid)) for rid in role_ids)
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


def is_mod(interaction) -> bool:
    """The narrow tier: purchase-duty only (/requests, /approvepurchase,
    /deny). Full staff always qualify; mod-role holders qualify for these
    commands regardless of the Key Role, which governs FULL staff access."""
    if interaction.guild is None or interaction.guild_id is None:
        return False
    if is_staff(interaction):
        return True
    mod_ids = cfg_for(interaction.guild_id).get("mod_role_ids") or []
    return any(_holds(interaction.user, int(rid)) for rid in mod_ids)


def can_manage_key(interaction) -> bool:
    """Gate for /keyrole itself: the server owner
    always can (the recovery path), a current key holder can, and while no
    key is set any staff member can set the first one."""
    if interaction.guild is None or interaction.guild_id is None:
        return False
    member = interaction.user
    if member.id == interaction.guild.owner_id:
        return True
    key_role = cfg_for(interaction.guild_id).get("key_role_id")
    if key_role:
        return _holds(member, int(key_role))
    return is_staff(interaction)


def staff_check(interaction) -> bool:
    """app_commands.check predicate shared by every staff command."""
    return is_staff(interaction)


def key_check(interaction) -> bool:
    """app_commands.check predicate for the key-management commands."""
    return can_manage_key(interaction)


def purchase_check(interaction) -> bool:
    """app_commands.check predicate for the purchase-duty commands."""
    return is_mod(interaction)


# Every predicate that marks a command as a staff tool. The
# staff-channel gate in bot.py reads this registry; a module whose
# check predates the registry (revive's owner/Key-only editor) adds
# itself on import.
STAFF_CHECKS = [staff_check, key_check, purchase_check]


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
