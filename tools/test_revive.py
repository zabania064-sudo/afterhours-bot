"""Chat revive is mods/owner only (Grimm, 2026-12-24: members firing
/chatrevive was a bug — it shipped 2026-12-04 as anyone-can-fire).

Covers: the staff_check on /chatrevive, the staff-channel gate
exemption (the ping belongs in the channel being revived), the
@-mention listener deleting non-staff pings, and the cooldown lock
still binding mods while owner/Key fire through.

Standalone:  .venv/bin/python tools/test_revive.py   (needs
discord.py + Pillow). Uses a throwaway SQLite DB in a temp dir —
never the production data/. Exits non-zero on any failed check.
"""
import asyncio
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

import bot as bot_mod  # noqa: E402
import cogs.revive as revive_mod  # noqa: E402
from core.staff import is_staff_member, staff_check  # noqa: E402

G = 777002
OWNER, KEY_HOLDER, STAFF_HOLDER, PLAIN = 1, 2, 3, 5
KEY_ROLE, STAFF_ROLE, REVIVE_ROLE = 9001, 9002, 9003

checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


def member(uid, role_ids=()):
    return SimpleNamespace(
        id=uid, bot=False, mention=f"<@{uid}>",
        roles=[SimpleNamespace(id=r) for r in role_ids],
        guild_permissions=SimpleNamespace(manage_guild=False))


role_obj = SimpleNamespace(id=REVIVE_ROLE, mention=f"<@&{REVIVE_ROLE}>")
guild = SimpleNamespace(id=G, owner_id=OWNER,
                        get_role=lambda rid: role_obj if rid == REVIVE_ROLE else None)

db.set_override(G, "staff_role_ids", str(STAFF_ROLE))
db.set_override(G, "key_role_id", str(KEY_ROLE))
db.set_override(G, "chatrevive_role_id", str(REVIVE_ROLE))


def interaction(user):
    sent = []

    async def send_message(*args, **kwargs):
        sent.append((args, kwargs))

    it = SimpleNamespace(guild=guild, guild_id=G, user=user,
                         response=SimpleNamespace(send_message=send_message))
    it.sent = sent
    return it


# --- the gate itself
check("/chatrevive carries staff_check",
      staff_check in revive_mod.Revive.chatrevive.checks)
check("a plain member fails staff_check",
      staff_check(interaction(member(PLAIN))) is False)
check("staff, key and owner pass staff_check",
      staff_check(interaction(member(STAFF_HOLDER, [STAFF_ROLE]))) is True
      and staff_check(interaction(member(KEY_HOLDER, [KEY_ROLE]))) is True
      and staff_check(interaction(member(OWNER))) is True)
check("is_staff_member agrees for bare members",
      is_staff_member(guild, member(PLAIN)) is False
      and is_staff_member(guild, member(STAFF_HOLDER, [STAFF_ROLE])) is True
      and is_staff_member(guild, member(OWNER)) is True
      and is_staff_member(None, member(OWNER)) is False)
check("/chatrevive is exempt from the staff-channel gate",
      "chatrevive" in bot_mod.STAFF_GATE_EXEMPT)

cog = revive_mod.Revive(bot=None)
fire = revive_mod.Revive.chatrevive.callback


async def main():
    # --- unlocked: staff fires, timer starts
    db.set_override(G, "chatrevive_last_used", "0")
    it = interaction(member(STAFF_HOLDER, [STAFF_ROLE]))
    await fire(cog, it)
    check("unlocked: a mod fires the ping",
          len(it.sent) == 1 and "Chat revive!" in it.sent[0][0][0])
    check("unlocked: firing starts the cooldown timer",
          float(db.get_overrides(G)["chatrevive_last_used"]) > time.time() - 5)

    # --- locked: mod refused, owner fires through
    it = interaction(member(STAFF_HOLDER, [STAFF_ROLE]))
    await fire(cog, it)
    check("locked: a mod is refused with the cooldown notice",
          len(it.sent) == 1 and it.sent[0][1].get("ephemeral") is True)
    it = interaction(member(OWNER))
    await fire(cog, it)
    check("locked: the owner fires through",
          len(it.sent) == 1 and "Chat revive!" in it.sent[0][0][0])

    # --- @-mention listener
    def message(author):
        state = {"deleted": False, "notices": []}

        async def delete():
            state["deleted"] = True

        async def send(text, delete_after=None):
            state["notices"].append(text)

        msg = SimpleNamespace(author=author, guild=guild,
                              role_mentions=[role_obj], delete=delete,
                              channel=SimpleNamespace(send=send))
        msg.state = state
        return msg

    db.set_override(G, "chatrevive_last_used", "0")
    msg = message(member(PLAIN))
    await cog.on_message(msg)
    check("mention: a plain member's ping is deleted, mods-only notice",
          msg.state["deleted"] is True
          and any("mods and the owner only" in n for n in msg.state["notices"]))
    check("mention: a deleted member ping does not start the timer",
          float(db.get_overrides(G)["chatrevive_last_used"]) == 0)

    msg = message(member(STAFF_HOLDER, [STAFF_ROLE]))
    await cog.on_message(msg)
    check("mention: a mod's ping stands and starts the timer",
          msg.state["deleted"] is False
          and float(db.get_overrides(G)["chatrevive_last_used"]) > time.time() - 5)

    msg = message(member(STAFF_HOLDER, [STAFF_ROLE]))
    await cog.on_message(msg)
    check("mention: a mod's ping during the lock is deleted",
          msg.state["deleted"] is True
          and any("cooldown" in n for n in msg.state["notices"]))

    msg = message(member(OWNER))
    await cog.on_message(msg)
    check("mention: the owner's ping stands during the lock",
          msg.state["deleted"] is False)


asyncio.run(main())

print(f"{checks - len(failures)}/{checks} checks passed")
for failure in failures:
    print("FAIL:", failure)
sys.exit(1 if failures else 0)
