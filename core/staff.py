"""Who may use AH's staff commands.

Rule, in order:
1. The server owner always passes (nobody can lock the owner out).
2. If staff roles are configured for the server (config.json "staff_role_ids",
   or set live with /addstaffrole), the member must hold at least one of them.
3. If no staff roles are configured, fall back to the Manage Server
   Discord permission.
"""
from core.settings import cfg_for


def is_staff(interaction) -> bool:
    if interaction.guild is None or interaction.guild_id is None:
        return False
    member = interaction.user
    if member.id == interaction.guild.owner_id:
        return True
    role_ids = cfg_for(interaction.guild_id).get("staff_role_ids") or []
    if role_ids:
        return any(role.id in role_ids for role in getattr(member, "roles", []))
    perms = getattr(member, "guild_permissions", None)
    return bool(perms and perms.manage_guild)


def staff_check(interaction) -> bool:
    """app_commands.check predicate shared by every staff command."""
    return is_staff(interaction)
