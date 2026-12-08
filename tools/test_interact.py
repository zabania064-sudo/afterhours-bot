"""Phase 5 interact assertion harness: config sanity, counters, target
guards, GIF failure handling, the no-repeat rule, embed shape, prefix
wiring.

Standalone:  .venv/bin/python tools/test_interact.py   (needs
discord.py). Uses a throwaway SQLite DB in a temp dir and a stubbed GIF
fetcher — no network, never the production data/. Exits non-zero on
the first failed guarantee.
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

from core.config import CONFIG  # noqa: E402
from core.prefix import canonical, is_command  # noqa: E402
from core import http  # noqa: E402
from cogs.interact import Interact  # noqa: E402

G = 333
PASS = []
ACTIONS = CONFIG["interact"]["actions"]
SOLO = {"cry", "blush", "laugh", "dance", "pout", "smug", "facepalm", "sleep"}


def check(name, cond, detail=""):
    if not cond:
        raise AssertionError(f"FAIL: {name} {detail}")
    PASS.append(name)
    print(f"  ok: {name}")


def member(uid, name="Tester", bot=False):
    return SimpleNamespace(id=uid, display_name=name, mention=f"<@{uid}>", bot=bot)


def main():
    print("== config sanity ==")
    check("29 actions configured", len(ACTIONS) == 29, str(len(ACTIONS)))
    check("solo set matches the brief",
          {a for a, s in ACTIONS.items() if s.get("solo")} == SOLO)
    check("bully comes from waifu.pics, bonk moved to nekos",
          ACTIONS["bully"]["source"] == "waifu" and ACTIONS["bonk"]["source"] == "nekos")
    check("everything else comes from nekos.best (choke is a static pool)",
          all(s["source"] == "nekos" for a, s in ACTIONS.items() if a not in ("bonk", "bully", "choke")))
    check("choke is a targeted static pool with a verb",
          ACTIONS["choke"]["source"] == "static" and ACTIONS["choke"]["verb"] == "choked"
          and len(ACTIONS["choke"]["urls"]) >= 3
          and all(u.startswith("https://") for u in ACTIONS["choke"]["urls"]))
    check("iloveu borrows the kiss pool", ACTIONS["iloveu"]["endpoint"] == "kiss")
    check("every targeted action has a verb, every solo a solo_text",
          all(("verb" in s) != ("solo_text" in s) for s in ACTIONS.values()))

    print("== GIF payload parsing ==")
    check("nekos payload", Interact.extract_url("nekos", {"results": [{"url": "https://x/1.gif"}]}) == "https://x/1.gif")
    check("waifu payload", Interact.extract_url("waifu", {"url": "https://x/2.gif"}) == "https://x/2.gif")
    check("junk payloads parse to None",
          Interact.extract_url("nekos", {}) is None and Interact.extract_url("waifu", {"nope": 1}) is None
          and Interact.extract_url("nekos", {"results": []}) is None)

    print("== counters + embed (stubbed fetcher) ==")
    cog = Interact(None)
    urls = iter(["https://gif/1", "https://gif/2", "https://gif/3", "https://gif/4", "https://gif/5"])

    async def fake_fetch(action, spec, avoid=None):
        return next(urls)

    cog._fetch_gif = fake_fetch
    A, B, C = member(6001, "Ann"), member(6002, "Bob"), member(6003, "Cat")

    async def run():
        embed, err = await cog.do_interact(G, A, B, "slap")
        check("first slap lands", err is None and embed is not None)
        check("embed carries the GIF", embed.image.url == "https://gif/1")
        check("caption carries the count",
              "has slapped" in embed.description and "1 time" in embed.description, embed.description)
        embed, err = await cog.do_interact(G, A, B, "slap")
        check("second slap counts 2", "2 times" in embed.description)
        embed, err = await cog.do_interact(G, A, C, "slap")
        check("a different target counts separately", "1 time" in embed.description)
        check("db agrees with the captions",
              db.interact_count(G, A.id, B.id, "slap") == 2 and db.interact_count(G, A.id, C.id, "slap") == 1)
        embed, err = await cog.do_interact(G, A, None, "dance")
        check("solo action needs no target", err is None and embed is not None)
        check("solo caption uses the solo text", "is dancing" in embed.description, embed.description)
        embed, err = await cog.do_interact(G, A, None, "dance")
        check("solo count is per-user", db.interact_count(G, A.id, A.id, "dance") == 2)

    asyncio.run(run())

    print("== target guards ==")

    async def guards():
        embed, err = await cog.do_interact(G, A, A, "hug")
        check("can't target yourself", embed is None and "yourself" in err)
        embed, err = await cog.do_interact(G, A, member(6009, "Robo", bot=True), "hug")
        check("can't target a bot", embed is None and err is not None)
        embed, err = await cog.do_interact(G, A, None, "hug")
        check("targeted actions need a target", embed is None and err is not None)
        embed, err = await cog.do_interact(G, A, B, "backflip")
        check("unknown actions refused", embed is None and err is not None)
        check("refusals never bump a counter", db.interact_count(G, A.id, A.id, "hug") == 0
              and db.interact_count(G, A.id, B.id, "hug") == 0)

    asyncio.run(guards())

    print("== GIF failure + no-repeat ==")

    async def flaky():
        cog2 = Interact(None)

        async def dead_fetch(action, spec, avoid=None):
            return None

        cog2._fetch_gif = dead_fetch
        embed, err = await cog2.do_interact(G, A, B, "kiss")
        check("a dead GIF service is a clean refusal, not a crash",
              embed is None and "hiccup" in err.lower(), str(err))
        check("failed fetches don't bump", db.interact_count(G, A.id, B.id, "kiss") == 0)

        cog4 = Interact(None)
        real_fetch = http.fetch_json

        async def waifu_down(url, timeout=6):
            if "waifu.pics" in url:
                return None
            return {"results": [{"url": "https://gif/fallback"}]}

        http.fetch_json = waifu_down
        try:
            url = await cog4._fetch_gif("bully", ACTIONS["bully"])
        finally:
            http.fetch_json = real_fetch
        check("a dead primary source falls back to the configured pool",
              url == "https://gif/fallback", str(url))
        check("bonk rides nekos now, bully keeps a fallback",
              ACTIONS["bonk"]["source"] == "nekos"
              and ACTIONS["bully"].get("fallback", {}).get("endpoint") == "baka")

        url = await cog4._fetch_gif("choke", ACTIONS["choke"])
        check("a static spec fetches straight from its own pool",
              url in ACTIONS["choke"]["urls"], str(url))
        embed, _ = await cog4.do_interact(G, A, B, "choke")
        check("choke lands as a targeted interact embed",
              embed is not None and embed.image.url in ACTIONS["choke"]["urls"])

        pool = ACTIONS["choke"]["urls"]
        avoided = pool[0]
        picks = set()
        for _ in range(60):
            picks.add(await cog4._fetch_gif("choke", ACTIONS["choke"], avoid=avoided))
        check("a static pick never returns the avoided (last-shown) URL",
              avoided not in picks and picks <= set(pool), str(picks))

        from cogs.help import SECTIONS
        listed = {cmd for _, _, cmds in SECTIONS for cmd in cmds}
        missing = [a for a in ACTIONS if f"/{a}" not in listed]
        check("help lists every interact action (none forgotten)",
              not missing, str(missing))

        cog3 = Interact(None)
        seq = iter(["https://gif/same", "https://gif/same", "https://gif/new"])

        async def repeat_fetch(action, spec, avoid=None):
            return next(seq)

        cog3._fetch_gif = repeat_fetch
        embed, _ = await cog3.do_interact(G, A, B, "pat")
        check("first pat uses the first GIF", embed.image.url == "https://gif/same")
        embed, _ = await cog3.do_interact(G, A, B, "pat")
        check("the same GIF twice in a row triggers one refetch", embed.image.url == "https://gif/new",
              embed.image.url)

    asyncio.run(flaky())

    print("== prefix wiring ==")
    for action in ACTIONS:
        check(f"ahc {action} resolves", canonical(action) == action)
    check("interact lines count as commands (no chat XP)",
          is_command("ahc kiss @x") and is_command("ahc dance"))
    check("all 29 slash commands registered on the cog",
          len(Interact(None).__cog_app_commands__) == 29,
          str(len(Interact(None).__cog_app_commands__)))

    print(f"\nALL {len(PASS)} CHECKS PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        import shutil
        shutil.rmtree(SCRATCH, ignore_errors=True)
