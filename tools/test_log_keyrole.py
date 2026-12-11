"""Bot log + second key slot harness (2026-12-11).

/log categories write/read/filter, prefix tags, failure-proof writes,
economy instrumentation, key check across both slots, bootstrap only
when BOTH slots empty, clear-slot behavior. Throwaway DB, never
production data/.
"""
import asyncio
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import botlog  # noqa: E402
from core.staff import holds_key, is_staff, key_check, key_role_ids  # noqa: E402
from cogs.admin import Admin  # noqa: E402

G = 999001
OWNER, KEY1, KEY2, STAFF, PLAIN = 1, 2, 3, 4, 5
ROLE1, ROLE2, STAFF_ROLE = 9101, 9102, 9103
checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


def interaction(uid, role_ids=(), manage_guild=False):
    user = SimpleNamespace(
        id=uid, roles=[SimpleNamespace(id=r) for r in role_ids],
        guild_permissions=SimpleNamespace(manage_guild=manage_guild))
    guild = SimpleNamespace(id=G, owner_id=OWNER)
    return SimpleNamespace(guild=guild, guild_id=G, user=user)


# --- bot log write/read/filter/order/tags
botlog.log_event("commands", G, 42, "theo", "/daily", "channel 7")
botlog.log_event("commands", G, 43, "grimm", "/edit", "channel 8")
botlog.log_event("moderation", G, 42, "theo", "ban", "target 99")
botlog.log_event("errors", G, 42, "theo", "/slots", "ValueError('x')")
rows = botlog.recent(G, "commands")
check("commands log reads back both entries", len(rows) == 2)
check("newest first", rows[0]["action"] == "/edit" and rows[1]["action"] == "/daily")
check("user filter narrows", len(botlog.recent(G, "commands", user_id=42)) == 1)
check("category isolation", len(botlog.recent(G, "moderation")) == 1
      and len(botlog.recent(G, "economy")) == 0)
check("prefix tags", botlog.format_row(rows[0]).startswith("[CMD]")
      and botlog.format_row(botlog.recent(G, "moderation")[0]).startswith("[MOD]")
      and botlog.format_row(botlog.recent(G, "errors")[0]).startswith("[ERR]"))
check("unknown category coerced, never raises",
      botlog.log_event("bogus", G, 1, "x", "y") is None
      and len(botlog.recent(G, "errors")) == 2)

# --- failure-proof: broken DB write must not raise
real = db.add_bot_log
db.add_bot_log = lambda *a, **k: (_ for _ in ()).throw(RuntimeError("boom"))
try:
    botlog.log_event("commands", G, 1, "x", "/daily")
    check("log write failure swallowed", True)
except Exception:
    check("log write failure swallowed", False)
finally:
    db.add_bot_log = real

# --- economy instrumentation
db.add_wallet(G, 42, 500)
db.add_wallet(G, 42, -200)
db.record_game(G, 42, 100, 250)
eco = botlog.recent(G, "economy", user_id=42)
check("wallet movements logged", any("+500" in r["detail"] for r in eco)
      and any("-200" in r["detail"] for r in eco))
check("gambling logged with net", any(r["action"] == "gambling"
      and "net +150" in r["detail"] for r in eco))
check("[ECO] tag", botlog.format_row(eco[0]).startswith("[ECO]"))

# --- /log command gate + shape
check("/log carries key_check", key_check in Admin.log.checks)
check("plain member fails key_check for /log",
      key_check(interaction(PLAIN)) is False)


class FakeResponse:
    def __init__(self):
        self.sent = []

    async def send_message(self, embed=None, ephemeral=False, **kw):
        self.sent.append(embed)


def run_log(category="commands", user=None):
    inter = interaction(OWNER)
    inter.response = FakeResponse()
    choice = SimpleNamespace(value=category)
    asyncio.run(Admin.log.callback(Admin(None), inter, category=choice,
                                   user=user, limit=20))
    return inter.response.sent[-1]


embed = run_log("commands")
body = " ".join(f.value for f in embed.fields)
check("/log renders [CMD] entries", "[CMD]" in body and "/edit" in body)
embed = run_log("commands", user=SimpleNamespace(id=42, display_name="theo",
                                                mention="<@42>"))
body = " ".join(f.value for f in embed.fields)
check("/log user filter renders only theirs",
      "/daily" in body and "/edit" not in body)

# --- key slots: bootstrap, either slot, clear
db.set_override(G, "staff_role_ids", str(STAFF_ROLE))
check("both slots empty: staff bootstrap edits",
      key_check(interaction(STAFF, [STAFF_ROLE])) is True)
db.set_override(G, "key_role2_id", str(ROLE2))
check("slot 2 only: its holder edits",
      key_check(interaction(KEY2, [ROLE2])) is True)
check("slot 2 only: staff bootstrap closed",
      key_check(interaction(STAFF, [STAFF_ROLE])) is False)
check("slot 2 holder also manages", is_staff(interaction(KEY2, [ROLE2])) is True)
check("slot 2 only: plain member refused",
      key_check(interaction(PLAIN)) is False)
db.set_override(G, "key_role_id", str(ROLE1))
check("both slots: slot 1 holder edits",
      key_check(interaction(KEY1, [ROLE1])) is True)
check("both slots: slot 2 holder still edits",
      key_check(interaction(KEY2, [ROLE2])) is True)
check("owner always passes", key_check(interaction(OWNER)) is True
      and holds_key(interaction(OWNER)) is True)
db.clear_override(G, "key_role_id")
check("slot 1 cleared: slot 2 still holds the key",
      key_check(interaction(KEY2, [ROLE2])) is True
      and key_check(interaction(KEY1, [ROLE1])) is False)
db.clear_override(G, "key_role2_id")
check("both cleared: bootstrap reopens for staff",
      key_check(interaction(STAFF, [STAFF_ROLE])) is True)
check("key_role_ids empty when both cleared",
      key_role_ids({"key_role_id": None, "key_role2_id": None}) == [])
check("key_role_ids reads both slots",
      key_role_ids({"key_role_id": ROLE1, "key_role2_id": str(ROLE2)})
      == [ROLE1, ROLE2])

print(f"{checks - len(failures)}/{checks} checks passed")
for f in failures:
    print("FAIL:", f)
sys.exit(1 if failures else 0)
