"""Channel-gate harness: the games, RPG and staff gates judge a
thread by its PARENT channel, every refusal leaves a GATE-BOUNCE
console line, and plain channels behave exactly as before.

Standalone:  .venv/bin/python tools/test_channel_gates.py   (needs
discord.py + Pillow). Uses a throwaway SQLite DB in a temp dir —
never the production data/. Exits non-zero on any failed check.
"""
import asyncio
import contextlib
import io
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

import discord  # noqa: E402
from discord import app_commands  # noqa: E402

import bot as bot_module  # noqa: E402
from core.settings import games_channel_block, gate_channel_id  # noqa: E402
from core.staff import staff_check  # noqa: E402

G = 424242
GAMES, STAFF, OTHER = 222, 555, 777

checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


def fake_channel(cid):
    return SimpleNamespace(id=cid)


def fake_thread(tid, parent_id):
    t = object.__new__(discord.Thread)
    t.id = tid
    t.parent_id = parent_id
    return t


# ---------- the resolver ----------
check("a plain channel judges by its own ID",
      gate_channel_id(fake_channel(OTHER)) == OTHER)
check("a thread judges by its parent channel",
      gate_channel_id(fake_thread(999, GAMES)) == GAMES)

# ---------- games gate (real settings machinery) ----------
db.set_override(G, "games_channel_id", str(GAMES))
check("gambling runs in the games channel itself",
      games_channel_block(G, gate_channel_id(fake_channel(GAMES))) is None)
check("gambling runs in a thread OF the games channel",
      games_channel_block(G, gate_channel_id(fake_thread(999, GAMES))) is None)
buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    block = games_channel_block(G, gate_channel_id(fake_thread(998, OTHER)))
check("gambling bounces in a thread of any other channel",
      block == GAMES, str(block))
check("the bounce leaves a GATE-BOUNCE console line",
      "GATE-BOUNCE games" in buf.getvalue(), buf.getvalue())


# ---------- staff gate (GateTree) ----------
class FakeResponse:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kw):
        self.sent.append(kw)


def fake_guild():
    staff_channel = fake_channel(STAFF)
    return SimpleNamespace(
        id=G, get_channel=lambda cid: staff_channel if cid == STAFF else None)


def fake_interaction(command, channel):
    return SimpleNamespace(command=command, guild=fake_guild(),
                           channel=channel, channel_id=channel.id,
                           response=FakeResponse())


@app_commands.command(name="givetest", description="staff probe")
@app_commands.check(staff_check)
async def _staff_probe(interaction):
    pass


@app_commands.command(name="plaintest", description="plain probe")
async def _plain_probe(interaction):
    pass


async def gate_run():
    bot_module.cfg_for = lambda gid: {"shop": {"staff_channel_id": str(STAFF)}}
    tree = bot_module.GateTree.__new__(bot_module.GateTree)

    ok = await bot_module.GateTree.interaction_check(
        tree, fake_interaction(_staff_probe, fake_channel(STAFF)))
    check("a staff command runs in the staff channel", ok is True)

    ok = await bot_module.GateTree.interaction_check(
        tree, fake_interaction(_staff_probe, fake_thread(999, STAFF)))
    check("a staff command runs in a thread OF the staff channel", ok is True)

    inter = fake_interaction(_staff_probe, fake_channel(OTHER))
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        ok = await bot_module.GateTree.interaction_check(tree, inter)
    check("a staff command bounces outside the staff channel",
          ok is False and len(inter.response.sent) == 1)
    check("the staff bounce leaves a GATE-BOUNCE console line",
          "GATE-BOUNCE staff" in buf.getvalue(), buf.getvalue())

    ok = await bot_module.GateTree.interaction_check(
        tree, fake_interaction(_staff_probe, fake_thread(998, OTHER)))
    check("a staff command bounces in a thread of another channel", ok is False)

    ok = await bot_module.GateTree.interaction_check(
        tree, fake_interaction(_plain_probe, fake_channel(OTHER)))
    check("a non-staff command is never gated", ok is True)


asyncio.run(gate_run())

print(f"{checks - len(failures)}/{checks} checks passed")
for f in failures:
    print("FAIL:", f)
sys.exit(1 if failures else 0)
