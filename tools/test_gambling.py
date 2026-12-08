"""Games-channel gate assertion harness: the games_channel_id setting,
the shared block helper, the Gambling cog's slash gate and the prefix
layer's gambling set.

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

from core.config import CONFIG  # noqa: E402
from core.prefix import canonical  # noqa: E402
from core.settings import EDITABLE, cfg_for, games_channel_block  # noqa: E402
from cogs.admin import Admin  # noqa: E402
from cogs.gambling import Gambling  # noqa: E402
from cogs.prefix import GAMBLING_PREFIX, Prefix  # noqa: E402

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

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    main()
