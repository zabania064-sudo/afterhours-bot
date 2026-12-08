"""Channel-gate assertion harness: the games_channel_id setting, the
shared block helper, the Gambling cog's slash gate, the prefix layer's
gambling set, and the tree-wide staff-channel gate with its exemptions.

Standalone:  .venv/bin/python tools/test_gambling.py   (needs
discord.py). Uses a throwaway SQLite DB in a temp dir — never the
production data/. Exits non-zero on the first failed guarantee.
"""
import asyncio
import inspect
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from discord import app_commands  # noqa: E402

from core.config import CONFIG  # noqa: E402
from core.prefix import canonical  # noqa: E402
from core.settings import EDITABLE, cfg_for, games_channel_block  # noqa: E402
from core.staff import STAFF_CHECKS, key_check, purchase_check, staff_check  # noqa: E402
from bot import AfterHoursBot, GateTree  # noqa: E402
from cogs.admin import Admin  # noqa: E402
from cogs.gambling import Gambling  # noqa: E402
from cogs.prefix import GAMBLING_PREFIX, Prefix  # noqa: E402
import cogs.revive as revive_mod  # noqa: E402  (import registers its staff check)

G = 111
TABLES = 222
ELSEWHERE = 333
PASS = []


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


class FakeResponse:
    def __init__(self):
        self.sent = []

    async def send_message(self, **kwargs):
        self.sent.append(kwargs)


def interaction(channel_id, guild_id=G):
    guild = SimpleNamespace(id=guild_id) if guild_id is not None else None
    return SimpleNamespace(guild=guild, channel_id=channel_id,
                           channel=SimpleNamespace(id=channel_id),
                           response=FakeResponse())


def main():
    print("== the setting ==")
    check("games_channel_id defaults to anywhere", CONFIG["games_channel_id"] is None)
    check("games_channel_id is /edit-able", "games_channel_id" in EDITABLE)
    setup_cmd = [c for c in Admin.__cog_app_commands__ if c.name == "setup"][0]
    check("/setup takes a games_channel",
          "games_channel" in inspect.signature(setup_cmd.callback).parameters)

    print("== the block helper ==")
    check("unset: gambling runs anywhere",
          games_channel_block(G, ELSEWHERE) is None
          and games_channel_block(G, TABLES) is None)
    db.set_override(G, "games_channel_id", str(TABLES))
    check("the override lands as a channel id",
          cfg_for(G)["games_channel_id"] == TABLES)
    check("set: other channels are sent to the tables",
          games_channel_block(G, ELSEWHERE) == TABLES)
    check("set: the tables channel itself plays",
          games_channel_block(G, TABLES) is None)
    check("another guild is untouched",
          games_channel_block(999, ELSEWHERE) is None)

    print("== the slash gate ==")

    async def gate():
        cog = Gambling(None)
        it = interaction(ELSEWHERE)
        check("wrong channel is refused", await cog.interaction_check(it) is False)
        check("the refusal is private and points at the tables",
              len(it.response.sent) == 1 and it.response.sent[0].get("ephemeral") is True
              and f"<#{TABLES}>" in it.response.sent[0]["embed"].description)
        it = interaction(TABLES)
        check("the tables channel passes, silently",
              await cog.interaction_check(it) is True and it.response.sent == [])
        it = interaction(ELSEWHERE, guild_id=None)
        check("DMs pass (no guild, no gate)",
              await cog.interaction_check(it) is True)

    asyncio.run(gate())
    db.set_override(G, "games_channel_id", "0")
    check("zero clears the gate back to anywhere",
          games_channel_block(G, ELSEWHERE) is None)

    print("== the prefix gate set ==")
    for word in ("cf", "slots", "dice", "hl", "bj", "roulette", "mine"):
        check(f"ahc {word} is a gated gambling name",
              word in GAMBLING_PREFIX and canonical(word) == word
              and hasattr(Prefix, f"cmd_{word}"))
    check("aliases land on gated names too",
          canonical("coinflip") in GAMBLING_PREFIX
          and canonical("blackjack") in GAMBLING_PREFIX
          and canonical("highlow") in GAMBLING_PREFIX)
    check("socials stay ungated",
          all(canonical(w) not in GAMBLING_PREFIX
              for w in ("hug", "choke", "pay", "trade", "rep", "ttt")))

    print("== the staff-channel gate ==")
    G2, DESK = 777, 444

    class FakeGuild:
        def __init__(self, gid, channels):
            self.id = gid
            self._channels = channels

        def get_channel(self, cid):
            return SimpleNamespace(id=cid) if cid in self._channels else None

    def cmd(name, checks, parent=None):
        return SimpleNamespace(name=name, checks=checks, parent=parent)

    def at(command, channel_id, guild):
        return SimpleNamespace(guild=guild, guild_id=guild.id if guild else None,
                               channel_id=channel_id, command=command,
                               channel=SimpleNamespace(id=channel_id),
                               response=FakeResponse())

    async def staff_gate():
        bot = AfterHoursBot()
        check("the bot runs the gate tree", isinstance(bot.tree, GateTree))
        guild = FakeGuild(G2, {DESK})
        setup_cmd = cmd("setup", [staff_check])
        it = at(setup_cmd, ELSEWHERE, guild)
        check("no staff channel set: staff tools run anywhere",
              await bot.tree.interaction_check(it) is True and it.response.sent == [])
        db.set_override(G2, "staff_channel_id", str(DESK))
        it = at(setup_cmd, ELSEWHERE, guild)
        check("wrong channel: staff tools are refused",
              await bot.tree.interaction_check(it) is False)
        check("the refusal is private and points at the desk",
              len(it.response.sent) == 1 and it.response.sent[0].get("ephemeral") is True
              and f"<#{DESK}>" in it.response.sent[0]["embed"].description)
        it = at(setup_cmd, DESK, guild)
        check("the desk itself passes, silently",
              await bot.tree.interaction_check(it) is True and it.response.sent == [])
        check("the board view is exempt (opens anywhere for staff)",
              await bot.tree.interaction_check(
                  at(cmd("board", [staff_check]), ELSEWHERE, guild)) is True)
        check("marrying users is exempt (a public act, not desk work)",
              await bot.tree.interaction_check(
                  at(cmd("marryusers", [staff_check]), ELSEWHERE, guild)) is True
              and await bot.tree.interaction_check(
                  at(cmd("divorceusers", [staff_check]), ELSEWHERE, guild)) is True)
        check("plain member commands are never gated",
              await bot.tree.interaction_check(
                  at(cmd("hug", []), ELSEWHERE, guild)) is True)
        grouped = cmd("requests", [], parent=cmd("shop", [purchase_check]))
        check("a group carrying a staff predicate gates its children",
              await bot.tree.interaction_check(at(grouped, ELSEWHERE, guild)) is False)
        check("the key and revive-editor checks count as staff tools",
              await bot.tree.interaction_check(
                  at(cmd("keyrole", [key_check]), ELSEWHERE, guild)) is False
              and await bot.tree.interaction_check(
                  at(cmd("revivecooldown", [revive_mod.revive_edit_check]),
                     ELSEWHERE, guild)) is False)
        check("revive's check registered itself",
              revive_mod.revive_edit_check in STAFF_CHECKS)
        gone = FakeGuild(G2, set())
        check("staff channel deleted: the gate opens instead of locking staff out",
              await bot.tree.interaction_check(at(setup_cmd, ELSEWHERE, gone)) is True)
        check("DMs pass (no guild, no gate)",
              await bot.tree.interaction_check(at(setup_cmd, ELSEWHERE, None)) is True)

    asyncio.run(staff_gate())

    print("== the tree error handler ==")

    class FakeTreeResponse:
        def __init__(self, done):
            self._done = done
            self.sent = []

        def is_done(self):
            return self._done

        async def send_message(self, **kwargs):
            self.sent.append(kwargs)

    class FakeFollowup:
        def __init__(self):
            self.sent = []

        async def send(self, **kwargs):
            self.sent.append(kwargs)

    async def errors():
        bot = AfterHoursBot()
        err = app_commands.CheckFailure("gate said no")
        it = SimpleNamespace(command=cmd("slots", []),
                             response=FakeTreeResponse(done=True),
                             followup=FakeFollowup())
        await bot._on_tree_error(it, err)
        check("a gate's own pointer is the only refusal a member sees",
              it.response.sent == [] and it.followup.sent == [])
        it = SimpleNamespace(command=cmd("setup", []),
                             response=FakeTreeResponse(done=False),
                             followup=FakeFollowup())
        await bot._on_tree_error(it, err)
        check("a plain check failure still explains itself",
              len(it.response.sent) == 1)

    asyncio.run(errors())

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    main()
