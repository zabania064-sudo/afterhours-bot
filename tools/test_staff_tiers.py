"""Two-tier staff model (2026-12-08): the Key Role holds the EDITING
system (key_check), the Staff Role holds the MANAGING system
(staff_check), the mod role is gone, and recovery can never be lost
(owner always passes; staff can edit until the first key is set).

Standalone:  .venv/bin/python tools/test_staff_tiers.py   (needs
discord.py + Pillow). Uses a throwaway SQLite DB in a temp dir —
never the production data/. Exits non-zero on any failed check.
"""
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core.staff import holds_key, is_staff, key_check, staff_check  # noqa: E402

G = 777001
OWNER, KEY_HOLDER, STAFF_HOLDER, MANAGER, PLAIN = 1, 2, 3, 4, 5
KEY_ROLE, STAFF_ROLE = 9001, 9002

checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


def interaction(uid, role_ids=(), manage_guild=False):
    user = SimpleNamespace(
        id=uid,
        roles=[SimpleNamespace(id=r) for r in role_ids],
        guild_permissions=SimpleNamespace(manage_guild=manage_guild))
    guild = SimpleNamespace(id=G, owner_id=OWNER)
    return SimpleNamespace(guild=guild, guild_id=G, user=user)


# --- nothing configured: Manage Server is the fallback for both tiers
check("nothing set: a Manage Server member manages",
      staff_check(interaction(MANAGER, manage_guild=True)) is True)
check("nothing set: a Manage Server member can edit (bootstrap)",
      key_check(interaction(MANAGER, manage_guild=True)) is True)
check("nothing set: a plain member does neither",
      staff_check(interaction(PLAIN)) is False
      and key_check(interaction(PLAIN)) is False)
check("the owner always passes both tiers",
      staff_check(interaction(OWNER)) is True
      and key_check(interaction(OWNER)) is True)

# --- staff role only: managing tier, and still the editing bootstrap
db.set_override(G, "staff_role_ids", str(STAFF_ROLE))
check("staff role set: its holder manages",
      staff_check(interaction(STAFF_HOLDER, [STAFF_ROLE])) is True)
check("staff role set, no key yet: its holder can still edit (bootstrap)",
      key_check(interaction(STAFF_HOLDER, [STAFF_ROLE])) is True)
check("staff role set: Manage Server alone no longer passes",
      staff_check(interaction(MANAGER, manage_guild=True)) is False)
check("staff role set: a plain member does neither",
      staff_check(interaction(PLAIN)) is False
      and key_check(interaction(PLAIN)) is False)

# --- key role set too: the tiers separate
db.set_override(G, "key_role_id", str(KEY_ROLE))
check("key set: the staff holder still manages",
      staff_check(interaction(STAFF_HOLDER, [STAFF_ROLE])) is True)
check("key set: the staff holder can NO longer edit",
      key_check(interaction(STAFF_HOLDER, [STAFF_ROLE])) is False)
check("key set: the key holder manages (highest key, lower doors too)",
      staff_check(interaction(KEY_HOLDER, [KEY_ROLE])) is True)
check("key set: the key holder edits",
      key_check(interaction(KEY_HOLDER, [KEY_ROLE])) is True)
check("key set: the owner still passes both (recovery is never lost)",
      staff_check(interaction(OWNER)) is True
      and key_check(interaction(OWNER)) is True)
check("is_staff / holds_key agree with the check predicates",
      is_staff(interaction(STAFF_HOLDER, [STAFF_ROLE])) is True
      and holds_key(interaction(STAFF_HOLDER, [STAFF_ROLE])) is False)

print(f"{checks - len(failures)}/{checks} checks passed")
for f in failures:
    print("FAIL:", f)
sys.exit(1 if failures else 0)
