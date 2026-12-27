"""Poll voter log harness: permanent history, never-delete votes,
/log [POLL] staff view, open-poll privacy. Throwaway DB."""
import asyncio
import json
import sys
import tempfile
import time
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from core import db  # noqa: E402

SCRATCH = tempfile.mkdtemp(prefix="ahc-poll-test-", dir=str(Path.home() / "workspace"))
db.DB_PATH = Path(SCRATCH) / "test.db"

from core import botlog  # noqa: E402
from core.staff import key_check  # noqa: E402
from cogs import poll as poll_cog  # noqa: E402
from cogs.admin import Admin, resolve_poll_names  # noqa: E402

G, OWNER = 999002, 1
checks, failures = 0, []


def check(name, cond, extra=""):
    global checks
    checks += 1
    if not cond:
        failures.append(f"{name} {extra}")


poll_cog._ensure_tables()
conn = db._connect()
with db._lock:
    cur = conn.execute(
        "INSERT INTO polls (guild_id, channel_id, creator_id, question,"
        " options, allow_change, poll_type, pick_limit, status, created_at)"
        " VALUES (?,?,?,?,?,1,'single',0,'open',?)",
        (G, 7, OWNER, "Mod selection?", json.dumps(["Theo", "Rie"]),
         time.time()))
    PID = cur.lastrowid
    conn.commit()


class Resp:
    def __init__(self):
        self.sent = []

    async def send_message(self, content=None, embed=None, ephemeral=False, **kw):
        self.sent.append((content, embed, ephemeral))

    async def send(self, content=None, embed=None, ephemeral=False, **kw):
        self.sent.append((content, embed, ephemeral))

    async def defer(self, ephemeral=False):
        self.deferred = ephemeral


def vote(uid, index, label):
    inter = SimpleNamespace(
        user=SimpleNamespace(id=uid, __str__=lambda s: f"user{uid}"),
        response=Resp())
    # SimpleNamespace __str__ trick does not bind; set plain attrs instead
    inter.user = type("U", (), {"id": uid, "__str__": lambda s: f"user{uid}"})()
    cog = poll_cog.Poll.__new__(poll_cog.Poll)
    cog.bot = SimpleNamespace(get_channel=lambda cid: None)
    asyncio.run(cog.handle_vote(inter, PID, index, label))
    return inter.response.sent[-1][0]


check("vote Theo", vote(42, 0, "Theo") == "Voted: Theo")
check("change to Rie", vote(42, 1, "Rie") == "Voted: Rie")
check("second voter Theo", vote(43, 0, "Theo") == "Voted: Theo")
check("remove vote", vote(43, 0, "Theo") == "Vote removed: Theo")

with db._lock:
    rows = conn.execute(
        "SELECT * FROM poll_votes WHERE poll_id=? ORDER BY user_id, option_index",
        (PID,)).fetchall()
    hist = conn.execute(
        "SELECT * FROM poll_vote_log WHERE poll_id=? ORDER BY id",
        (PID,)).fetchall()
check("votes never deleted (3 user-option rows kept)", len(rows) == 3, str(len(rows)))
check("only current vote active",
      [(r["user_id"], r["option_index"]) for r in rows if r["active"]] == [(42, 1)])
check("history permanent 4 events", len(hist) == 4)
check("history actions systematic",
      [h["action"] for h in hist] == ["voted", "changed", "voted", "removed"])
check("history previous recorded",
      json.loads(hist[1]["previous"]) == [0])
check("counts active only", poll_cog._counts(PID, 2) == [0, 1])
check("open poll history hidden", poll_cog.poll_history(G, poll_id=PID) == [])
check("open poll not in picker", poll_cog.closed_polls(G) == [])

# /log open-poll privacy + staff gate
check("/log key_check gate", key_check in Admin.log.checks)


def person(uid, display, username):
    return SimpleNamespace(id=uid, display_name=display, name=username)


async def _fetch_member(uid):
    raise RuntimeError("not a member")  # left server: fetch_user next


async def _fetch_user(uid):
    if uid == 43:
        return person(43, "Rie Fan", "riefan")
    raise RuntimeError("unknown user")


FAKE_GUILD = SimpleNamespace(
    id=G, owner_id=OWNER,
    get_member=lambda uid: person(42, "Theo Voter", "theovoter")
    if uid == 42 else None,
    fetch_member=_fetch_member)
FAKE_BOT = SimpleNamespace(get_user=lambda uid: None,
                           fetch_user=_fetch_user)


def run_log(poll=None, user=None):
    inter = SimpleNamespace(
        guild=FAKE_GUILD, guild_id=G,
        user=SimpleNamespace(id=OWNER, roles=[],
                             guild_permissions=SimpleNamespace(manage_guild=True)),
        response=Resp(), followup=Resp())
    asyncio.run(Admin.log.callback(
        Admin(FAKE_BOT), inter, category=SimpleNamespace(value="polls"),
        user=user, limit=20, poll=poll))
    sent = inter.followup.sent or inter.response.sent
    run_log.last_ephemeral = sent[-1][2]
    run_log.last_deferred = getattr(inter.response, "deferred", None)
    return sent[-1][1]


embed = run_log(poll=PID)
check("open poll refused in /log",
      "still open" in (embed.description or ""))

with db._lock:
    conn.execute("UPDATE polls SET status='closed' WHERE id=?", (PID,))
    conn.commit()

embed = run_log(poll=PID)
body = "\n".join(f.value for f in embed.fields)
check("closed poll choice voter-list format with names not IDs",
      "**Choice 1: Theo**\n- —\n\n**Choice 2: Rie**\n"
      "- Theo Voter (@theovoter)" in body
      and "<@42>" not in body and "<@43>" not in body)
check("specific poll omits history below",
      "Vote history" not in body and "removed" not in body
      and "changed" not in body and "Rie Fan (@riefan)" not in body)
check("poll log visible persistent not ephemeral",
      run_log.last_ephemeral is False and run_log.last_deferred is False)
check("picker lists closed poll",
      [r["id"] for r in poll_cog.closed_polls(G)] == [PID])
embed = run_log()
body = " ".join(f.value for f in embed.fields)
check("recent poll history names",
      "[POLL]" in body and "Mod selection" in body
      and "Theo Voter" in body and "<@" not in body)
check("recent poll log visible persistent",
      run_log.last_ephemeral is False and run_log.last_deferred is False)

botlog.log_event("polls", G, OWNER, "grimm", f"poll #{PID} revealed", "1 votes")
rows = botlog.recent(G, "polls")
check("[POLL] botlog category", rows and botlog.format_row(rows[0]).startswith("[POLL]"))

# Existing-vote backfill idempotent on re-ensure
poll_cog._ensure_tables()
with db._lock:
    n = conn.execute("SELECT COUNT(*) c FROM poll_vote_log WHERE poll_id=?",
                     (PID,)).fetchone()["c"]
check("re-ensure adds no duplicate history", n == 4, str(n))

names = asyncio.run(resolve_poll_names(
    FAKE_BOT, FAKE_GUILD, [42, 43, 44, 45], {44: "Stored Name"}))
check("resolver member cache", names[42] == "Theo Voter (@theovoter)")
check("resolver fetch_user fallback", names[43] == "Rie Fan (@riefan)")
check("resolver stored fallback", names[44] == "Stored Name")
check("resolver unknown last resort", names[45] == "Unknown user (45)")

# Self-vote ban: stored mention mapping + legacy name-only option.
with db._lock:
    cur = conn.execute(
        "INSERT INTO polls (guild_id, channel_id, creator_id, question,"
        " options, option_user_ids, allow_change, poll_type, pick_limit,"
        " status, created_at) VALUES (?,?,?,?,?,?,1,'multiple',0,'open',?)",
        (G, 7, OWNER, "Mod selection 2?", json.dumps(["Theo", "Rie"]),
         json.dumps([[42], [43]]), time.time()))
    PID2 = cur.lastrowid
    # Pre-existing self-vote from before the rule.
    conn.execute("INSERT INTO poll_votes (poll_id,user_id,option_index,active)"
                 " VALUES (?,?,0,1)", (PID2, 42))
    conn.commit()

def vote2(uid, index, label, display=""):
    user = type("U", (), {"id": uid, "display_name": display,
                          "name": display.lower(),
                          "__str__": lambda s: display or f"user{uid}"})()
    inter = SimpleNamespace(user=user, response=Resp(), guild=None)
    cog = poll_cog.Poll.__new__(poll_cog.Poll)
    cog.bot = SimpleNamespace(get_channel=lambda cid: None)
    asyncio.run(cog.handle_vote(inter, PID2, index, label))
    return inter.response.sent[-1][0]

check("existing self-vote removed on click",
      "existing self-vote was removed" in vote2(42, 0, "Theo"))
check("self-vote rejected clear",
      vote2(42, 0, "Theo") == "You can't vote for yourself in this poll.")
check("contestant can vote for other", vote2(42, 1, "Rie") == "Voted: Rie")
check("other contestant self-vote rejected",
      "can't vote for yourself" in vote2(43, 1, "Rie"))
check("non-contestant can vote", vote2(44, 0, "Theo") == "Voted: Theo")
check("self-vote counts excluded", poll_cog._counts(PID2, 2) == [1, 1])
with db._lock:
    acts = [r["action"] for r in conn.execute(
        "SELECT action FROM poll_vote_log WHERE poll_id=? ORDER BY id",
        (PID2,))]
check("self-vote removal in permanent history",
      "self-vote removed" in acts, str(acts))

print(f"{checks - len(failures)}/{checks} checks pass")
for f in failures:
    print("FAIL", f)
sys.exit(1 if failures else 0)
