"""Startup sync guard: a failing global command sync (a rate limit
after repeated restarts, a command over Discord's cap) must never
abort setup_hook — the bot boots on the previously registered
commands and shouts the failure to the console.

Standalone:  .venv/bin/python tools/test_startup_sync.py   (needs
discord.py + Pillow). Exits non-zero on any failed check.
"""
import asyncio
import contextlib
import io
import os
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
os.environ.pop("TEST_GUILD_ID", None)

import bot as bot_module  # noqa: E402

checks = 0
failures = []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


async def main():
    b = bot_module.AfterHoursBot()

    async def no_ext(name):
        return None

    async def bad_sync():
        raise RuntimeError("429 rate limited")

    async def no_test_sync():
        return None

    os.environ.pop("TEST_GUILD_ID", None)  # config loading may re-set it
    b.load_extension = no_ext
    b.tree.sync = bad_sync
    b._sync_test_guild = no_test_sync
    buf = io.StringIO()
    error = None
    with contextlib.redirect_stdout(buf):
        try:
            await b.setup_hook()
        except Exception as exc:  # the guard's whole point: never land here
            error = exc
    out = buf.getvalue()
    check("setup_hook survives a failing global sync", error is None, repr(error))
    check("the failure is shouted to the console",
          "GLOBAL SYNC FAILED" in out, out[-200:])
    try:
        await b.close()
    except Exception:
        pass


asyncio.run(main())

print(f"{checks - len(failures)}/{checks} checks passed")
for f in failures:
    print("FAIL:", f)
sys.exit(1 if failures else 0)
