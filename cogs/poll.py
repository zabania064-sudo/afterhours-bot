"""Poll system (Theo's request, Grimm's design 2026-12-22).

- /poll create question options [duration] [allow_change]
  options comma-separated, 2-10. duration in MINUTES only; blank or 0
  means manual reveal. allow_change default true.
- /poll reveal [reveal] [poll] — reveal:true closes your most recent
  open poll immediately; poll picker for several open polls.
  Creator or staff only.

Votes are button presses, hidden while open (only total votes shown).
Reveal edits the message into Grimm's Result format: bars + numbers.
Storage in the shared SQLite. poll_votes is permanent (removal/change
only deactivates a row) and poll_vote_log is append-only history:
every vote, change, and removal is kept forever. Staff read a closed
poll's who-voted-whom through /log category:[POLL] Polls.
Persistent views survive restarts; a 30s loop auto-reveals timed polls.
"""
import json
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import botlog, db, staff, ui

MAX_OPTIONS = 10
MAX_DURATION_MIN = 10080  # 7 days
BAR_WIDTH = 20


_tables_ready = False


def _ensure_tables():
    global _tables_ready
    if _tables_ready:
        return
    conn = db._connect()
    with db._lock:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS polls (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id     INTEGER NOT NULL,
                channel_id   INTEGER NOT NULL,
                message_id   INTEGER,
                creator_id   INTEGER NOT NULL,
                question     TEXT    NOT NULL,
                options      TEXT    NOT NULL,
                option_user_ids TEXT NOT NULL DEFAULT '[]',
                ends_at      REAL,
                allow_change INTEGER NOT NULL DEFAULT 1,
                poll_type    TEXT    NOT NULL DEFAULT 'single',
                pick_limit   INTEGER NOT NULL DEFAULT 0,
                status       TEXT    NOT NULL DEFAULT 'open',
                created_at   REAL    NOT NULL
            );
            CREATE TABLE IF NOT EXISTS poll_votes (
                poll_id      INTEGER NOT NULL,
                user_id      INTEGER NOT NULL,
                option_index INTEGER NOT NULL,
                active       INTEGER NOT NULL DEFAULT 1,
                voted_at     REAL,
                updated_at   REAL,
                PRIMARY KEY (poll_id, user_id, option_index)
            );
            CREATE TABLE IF NOT EXISTS poll_vote_log (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                poll_id      INTEGER NOT NULL,
                guild_id     INTEGER NOT NULL,
                user_id      INTEGER NOT NULL,
                user_name    TEXT    NOT NULL DEFAULT '',
                action       TEXT    NOT NULL,
                option_index INTEGER,
                previous     TEXT    NOT NULL DEFAULT '[]',
                created_at   REAL    NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_poll_vote_log_poll
                ON poll_vote_log (poll_id, id);
            CREATE INDEX IF NOT EXISTS idx_poll_vote_log_guild
                ON poll_vote_log (guild_id, id DESC);
            """
        )
        conn.commit()
        cols = [r[1] for r in conn.execute("PRAGMA table_info(polls)")]
        if "poll_type" not in cols:
            conn.execute("ALTER TABLE polls ADD COLUMN poll_type TEXT NOT NULL DEFAULT 'single'")
            conn.commit()
        if "pick_limit" not in cols:
            conn.execute("ALTER TABLE polls ADD COLUMN pick_limit INTEGER NOT NULL DEFAULT 0")
            conn.commit()
        if "option_user_ids" not in cols:
            conn.execute("ALTER TABLE polls ADD COLUMN option_user_ids TEXT NOT NULL DEFAULT '[]'")
            conn.commit()
        # Migrate poll_votes PK (poll_id, user_id) -> (poll_id, user_id,
        # option_index). CREATE TABLE IF NOT EXISTS above cannot change
        # an existing table, and with the old PK a multiple-pick vote
        # INSERT OR REPLACEs the voter's previous pick instead of
        # adding to it, so multiple silently behaves as single.
        pk = [r[1] for r in conn.execute("PRAGMA table_info(poll_votes)") if r[5]]
        if pk == ["poll_id", "user_id"]:
            conn.executescript(
                """
                ALTER TABLE poll_votes RENAME TO poll_votes_old;
                CREATE TABLE poll_votes (
                    poll_id      INTEGER NOT NULL,
                    user_id      INTEGER NOT NULL,
                    option_index INTEGER NOT NULL,
                    PRIMARY KEY (poll_id, user_id, option_index)
                );
                INSERT OR IGNORE INTO poll_votes
                    SELECT poll_id, user_id, option_index FROM poll_votes_old;
                DROP TABLE poll_votes_old;
                """
            )
            conn.commit()
        vote_cols = [r[1] for r in conn.execute("PRAGMA table_info(poll_votes)")]
        for col, ddl in (("active", "INTEGER NOT NULL DEFAULT 1"),
                         ("voted_at", "REAL"), ("updated_at", "REAL")):
            if col not in vote_cols:
                conn.execute(f"ALTER TABLE poll_votes ADD COLUMN {col} {ddl}")
        # Permanent history for votes cast before poll_vote_log existed.
        # Idempotent: only rows with no history event at all are seeded,
        # stamped at poll creation because the true vote time is unknown.
        conn.execute(
            """
            INSERT INTO poll_vote_log
                (poll_id, guild_id, user_id, user_name, action,
                 option_index, previous, created_at)
            SELECT v.poll_id, p.guild_id, v.user_id, '', 'existing vote',
                   v.option_index, '[]', p.created_at
            FROM poll_votes v JOIN polls p ON p.id = v.poll_id
            WHERE NOT EXISTS (
                SELECT 1 FROM poll_vote_log l
                WHERE l.poll_id = v.poll_id AND l.user_id = v.user_id)
            """)
        conn.commit()
    _tables_ready = True


def _log_vote(conn, row, user, action, index, previous):
    conn.execute(
        "INSERT INTO poll_vote_log (poll_id, guild_id, user_id, user_name,"
        " action, option_index, previous, created_at) VALUES (?,?,?,?,?,?,?,?)",
        (row["id"], row["guild_id"], user.id, str(user), action, index,
         json.dumps(previous), time.time()))


def closed_polls(guild_id: int):
    _ensure_tables()
    conn = db._connect()
    with db._lock:
        return conn.execute(
            "SELECT * FROM polls WHERE guild_id=? AND status='closed'"
            " ORDER BY id DESC", (guild_id,)).fetchall()


def poll_voters(poll_id: int):
    """Current (active) voters of one poll, grouped by option later."""
    _ensure_tables()
    conn = db._connect()
    with db._lock:
        return conn.execute(
            "SELECT * FROM poll_votes WHERE poll_id=? AND active=1"
            " ORDER BY option_index, user_id", (poll_id,)).fetchall()


def poll_history(guild_id: int, poll_id: int | None = None,
                 user_id: int | None = None, limit: int = 20):
    """Append-only vote history, closed polls only (open votes stay
    hidden until reveal). Newest first."""
    _ensure_tables()
    sql = ("SELECT l.*, p.question, p.options FROM poll_vote_log l"
           " JOIN polls p ON p.id = l.poll_id"
           " WHERE l.guild_id=? AND p.status='closed'")
    args = [guild_id]
    if poll_id is not None:
        sql += " AND l.poll_id=?"
        args.append(poll_id)
    if user_id is not None:
        sql += " AND l.user_id=?"
        args.append(user_id)
    sql += " ORDER BY l.created_at DESC, l.id DESC LIMIT ?"
    args.append(max(1, min(limit, 50)))
    conn = db._connect()
    with db._lock:
        return conn.execute(sql, args).fetchall()


def _get_poll(poll_id: int):
    conn = db._connect()
    with db._lock:
        return conn.execute("SELECT * FROM polls WHERE id=?", (poll_id,)).fetchone()


def _open_polls(guild_id: int, creator_id: int):
    conn = db._connect()
    with db._lock:
        return conn.execute(
            "SELECT * FROM polls WHERE guild_id=? AND creator_id=? AND status='open' ORDER BY id DESC",
            (guild_id, creator_id)).fetchall()


def _counts(poll_id: int, n_options: int) -> list[int]:
    conn = db._connect()
    with db._lock:
        rows = conn.execute(
            "SELECT option_index, COUNT(*) c FROM poll_votes WHERE poll_id=? AND active=1 GROUP BY option_index",
            (poll_id,)).fetchall()
    counts = [0] * n_options
    for r in rows:
        if 0 <= r["option_index"] < n_options:
            counts[r["option_index"]] = r["c"]
    return counts


def _total_votes(poll_id: int) -> int:
    conn = db._connect()
    with db._lock:
        return conn.execute(
            "SELECT COUNT(*) c FROM poll_votes WHERE poll_id=? AND active=1", (poll_id,)).fetchone()["c"]


def result_text(question: str, options: list[str], counts: list[int]) -> str:
    """Grimm's reveal format: question, Result, bar + number per option."""
    top = max(counts) if counts else 0
    lines = [question, "", "Result"]
    for opt, c in zip(options, counts):
        bar = "█" * round(BAR_WIDTH * c / top) if top and c else ""
        crown = " 👑" if top and c == top else ""
        # Name on its own line, bar below it: Discord mobile wraps
        # long names and the bar lands underneath anyway, so stack
        # it deliberately. One blank line of spacing per name.
        lines.append(opt)
        lines.append(f"{bar} {c}{crown}".strip())
        lines.append("")
    return "\n".join(lines).rstrip()


def _norm_name(text):
    return " ".join(str(text or "").casefold().split())


def contestant_ids(row, index, guild=None):
    """User IDs mapped to an option. New polls store mention IDs at
    creation; older name-only polls fall back to an exact unique guild
    member name match (display, username, or global name)."""
    try:
        stored = json.loads(row["option_user_ids"] or "[]")
    except (KeyError, IndexError, TypeError, ValueError):
        stored = []
    if index < len(stored) and stored[index]:
        ids = stored[index]
        return {int(i) for i in (ids if isinstance(ids, list) else [ids])}
    if guild is None:
        return set()
    options = json.loads(row["options"])
    if index >= len(options):
        return set()
    wanted = _norm_name(options[index])
    matches = set()
    for member in getattr(guild, "members", []) or []:
        names = {_norm_name(getattr(member, "display_name", "")),
                 _norm_name(getattr(member, "name", "")),
                 _norm_name(getattr(member, "global_name", ""))}
        if wanted and wanted in names:
            matches.add(member.id)
    return matches if len(matches) == 1 else set()


def is_self_vote(row, index, user, guild=None):
    if user.id in contestant_ids(row, index, guild):
        return True
    # Legacy polls stored only the contestant's name as option text.
    options = json.loads(row["options"])
    if index >= len(options):
        return False
    wanted = _norm_name(options[index])
    names = {_norm_name(getattr(user, "display_name", "")),
             _norm_name(getattr(user, "name", "")),
             _norm_name(getattr(user, "global_name", ""))}
    return bool(wanted and wanted in names)


class PollView(discord.ui.View):
    """Persistent buttons, one per option. custom_id poll:{id}:{index}."""

    def __init__(self, poll_id: int, options: list[str], disabled: bool = False):
        super().__init__(timeout=None)
        for i, opt in enumerate(options):
            btn = discord.ui.Button(
                label=opt[:80], style=discord.ButtonStyle.secondary,
                custom_id=f"poll:{poll_id}:{i}", row=i // 5, disabled=disabled)
            btn.callback = self._make_callback(poll_id, i, opt)
            self.add_item(btn)

    def _make_callback(self, poll_id, index, label):
        async def callback(interaction: discord.Interaction):
            cog = interaction.client.get_cog("Poll")
            if cog is not None:
                await cog.handle_vote(interaction, poll_id, index, label)
        return callback


class Poll(commands.Cog):
    poll = app_commands.Group(name="poll", description="Create and reveal polls")

    def __init__(self, bot: commands.Bot):
        self.bot = bot
        _ensure_tables()

    async def cog_load(self):
        # Re-register persistent views for open polls after a restart.
        conn = db._connect()
        with db._lock:
            rows = conn.execute("SELECT * FROM polls WHERE status='open'").fetchall()
        for r in rows:
            self.bot.add_view(PollView(r["id"], json.loads(r["options"])))
        self.timer_loop.start()

    async def cog_unload(self):
        self.timer_loop.cancel()

    # -- voting ----------------------------------------------------------
    async def handle_vote(self, interaction, poll_id, index, label):
        row = _get_poll(poll_id)
        if row is None or row["status"] != "open":
            await interaction.response.send_message("This poll is closed.", ephemeral=True)
            return
        conn = db._connect()
        with db._lock:
            fresh = conn.execute(
                "SELECT status FROM polls WHERE id=?", (poll_id,)).fetchone()
            if fresh is None or fresh["status"] != "open":
                await interaction.response.send_message(
                    "This poll is closed.", ephemeral=True)
                return
            mine = [r["option_index"] for r in conn.execute(
                "SELECT option_index FROM poll_votes WHERE poll_id=? AND user_id=? AND active=1",
                (poll_id, interaction.user.id))]
            now = time.time()
            if is_self_vote(row, index, interaction.user,
                            getattr(interaction, "guild", None)):
                if index in mine:
                    conn.execute(
                        "UPDATE poll_votes SET active=0, updated_at=?"
                        " WHERE poll_id=? AND user_id=? AND option_index=?",
                        (now, poll_id, interaction.user.id, index))
                    _log_vote(conn, row, interaction.user,
                              "self-vote removed", index, mine)
                    conn.commit()
                    msg = ("You can't vote for yourself. "
                           "Your existing self-vote was removed.")
                else:
                    msg = "You can't vote for yourself in this poll."
            elif mine and not row["allow_change"] and (
                    row["poll_type"] == "single" or index in mine):
                # Locked: single-pick cannot change; multiple-pick can
                # still add new picks, just never remove one.
                msg = "Your vote is locked for this poll."
            elif index in mine:
                # Never delete a vote: deactivate it, keep the row and
                # the append-only history event forever.
                conn.execute(
                    "UPDATE poll_votes SET active=0, updated_at=?"
                    " WHERE poll_id=? AND user_id=? AND option_index=?",
                    (now, poll_id, interaction.user.id, index))
                _log_vote(conn, row, interaction.user, "removed", index, mine)
                conn.commit()
                msg = f"Vote removed: {label}"
            elif (row["poll_type"] == "multiple" and row["pick_limit"]
                    and len(mine) >= row["pick_limit"]):
                msg = f"Pick limit reached: max {row['pick_limit']}."
            else:
                action = "changed" if mine and row["poll_type"] == "single" else "voted"
                if row["poll_type"] == "single":
                    conn.execute(
                        "UPDATE poll_votes SET active=0, updated_at=?"
                        " WHERE poll_id=? AND user_id=? AND active=1",
                        (now, poll_id, interaction.user.id))
                conn.execute(
                    "INSERT INTO poll_votes (poll_id, user_id, option_index,"
                    " active, voted_at, updated_at) VALUES (?,?,?,1,?,?)"
                    " ON CONFLICT(poll_id, user_id, option_index) DO UPDATE"
                    " SET active=1, voted_at=excluded.voted_at,"
                    " updated_at=excluded.updated_at",
                    (poll_id, interaction.user.id, index, now, now))
                _log_vote(conn, row, interaction.user, action, index, mine)
                conn.commit()
                msg = f"Voted: {label}"
        await interaction.response.send_message(msg, ephemeral=True)
        await self._refresh_total(row)

    async def _refresh_total(self, row):
        if not row["message_id"]:
            return
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            return
        try:
            message = await channel.fetch_message(row["message_id"])
        except discord.HTTPException:
            return
        options = json.loads(row["options"])
        await message.edit(embed=self._open_embed(row, options),
                           view=PollView(row["id"], options))

    def _open_embed(self, row, options):
        lines = [f"{i + 1}. {opt}" for i, opt in enumerate(options)]
        if row["ends_at"]:
            when = f"Results <t:{int(row['ends_at'])}:R>"
        else:
            when = "Manual reveal by the creator"
        e = ui.embed(title=f"📊 {row['question']}",
                     description="\n".join(lines))
        e.add_field(name="Votes cast", value=f"**{_total_votes(row['id'])}**", inline=True)
        if row["ends_at"]:
            e.add_field(name="Reveal", value=when, inline=True)
        if row["poll_type"] == "multiple":
            label = "Multiple pick"
            if row["pick_limit"]:
                label += f", max {row['pick_limit']}"
            e.add_field(name="Type", value=label, inline=True)
        if not row["allow_change"]:
            e.add_field(name="Votes", value="Locked once cast", inline=True)
        return e

    # -- reveal ----------------------------------------------------------
    async def reveal_poll(self, row, announce: bool = False):
        options = json.loads(row["options"])
        # Existing self-votes never count: deactivate (never delete)
        # and keep the append-only history event as evidence.
        guild = self.bot.get_guild(row["guild_id"]) if hasattr(self.bot, "get_guild") else None
        conn0 = db._connect()
        with db._lock:
            active = conn0.execute(
                "SELECT * FROM poll_votes WHERE poll_id=? AND active=1",
                (row["id"],)).fetchall()
            for vote in active:
                member = guild.get_member(vote["user_id"]) if guild else None
                user = member or type("U", (), {
                    "id": vote["user_id"],
                    "__str__": lambda s, uid=vote["user_id"]: str(uid)})()
                if is_self_vote(row, vote["option_index"], user, guild):
                    conn0.execute(
                        "UPDATE poll_votes SET active=0, updated_at=?"
                        " WHERE poll_id=? AND user_id=? AND option_index=?",
                        (time.time(), row["id"], vote["user_id"],
                         vote["option_index"]))
                    _log_vote(conn0, row, user, "self-vote removed",
                              vote["option_index"], [vote["option_index"]])
            conn0.commit()
        counts = _counts(row["id"], len(options))
        conn = db._connect()
        with db._lock:
            cur = conn.execute(
                "UPDATE polls SET status='closed' WHERE id=? AND status='open'",
                (row["id"],))
            conn.commit()
            if not cur.rowcount:
                return
        botlog.log_event("polls", row["guild_id"], row["creator_id"], "",
                         f"poll #{row['id']} revealed",
                         f"{sum(counts)} votes; voter history in /log")
        text = result_text(row["question"], options, counts)
        embed = ui.embed(title="📊 Poll Result", description=f"```\n{text}\n```")
        channel = self.bot.get_channel(row["channel_id"])
        if channel is None:
            return
        edited = False
        if row["message_id"]:
            try:
                message = await channel.fetch_message(row["message_id"])
                await message.edit(embed=embed,
                                   view=PollView(row["id"], options, disabled=True))
                edited = True
            except discord.HTTPException:
                edited = False
        if not edited:
            await channel.send(embed=embed)
        elif announce:
            await channel.send(f"📊 Poll #{row['id']} results are in.")

    @tasks.loop(seconds=5)
    async def timer_loop(self):
        conn = db._connect()
        with db._lock:
            rows = conn.execute(
                "SELECT * FROM polls WHERE status='open' AND ends_at IS NOT NULL AND ends_at<=?",
                (time.time(),)).fetchall()
        for row in rows:
            await self.reveal_poll(row, announce=True)

    @timer_loop.before_loop
    async def _before_timer(self):
        await self.bot.wait_until_ready()

    # -- commands --------------------------------------------------------
    @poll.command(name="create", description="Create a poll with button voting")
    @app_commands.describe(
        question="The poll question / message",
        options="Comma-separated options, 2 to 10 (e.g. Grimm, Myu, Astra)",
        duration="Minutes until auto-reveal. Blank or 0 = manual reveal",
        allow_change="Let voters change their vote (default true)",
        type="single = one pick, multiple = pick several",
        limit="Multiple only: max picks per user (blank = all options)")
    @app_commands.choices(type=[
        app_commands.Choice(name="single", value="single"),
        app_commands.Choice(name="multiple", value="multiple")])
    async def create(self, interaction: discord.Interaction, question: str,
                     options: str, duration: int = 0, allow_change: bool = True,
                     type: str = "single", limit: int = 0):
        if interaction.guild is None:
            await interaction.response.send_message(
                "Polls only work in a server channel.", ephemeral=True)
            return
        opts = [o.strip() for o in options.split(",") if o.strip()]
        import re as _re_ids
        option_user_ids = [
            [int(uid) for uid in _re_ids.findall(r"<@!?(\d+)>", o)]
            for o in opts]
        # Resolve mentions to display names anywhere in the option text:
        # buttons cannot render mentions, they show raw <@123...> text
        # (live bug 2026-12-22). Users, roles, and channels.
        import re as _re
        def _resolve(text):
            def sub(m):
                kind, ident = m.group(1), int(m.group(2))
                if kind == "@&":
                    role = interaction.guild.get_role(ident)
                    return role.name if role else m.group(0)
                if kind == "#":
                    chan = interaction.guild.get_channel(ident)
                    return f"#{chan.name}" if chan else m.group(0)
                member = interaction.guild.get_member(ident)
                return member.display_name if member else m.group(0)
            return _re.sub(r"<(@&|@!?|#)(\d+)>", sub, text)
        opts = [_resolve(o)[:80] for o in opts]
        if len(opts) < 2 or len(opts) > MAX_OPTIONS:
            await interaction.response.send_message(
                f"Need 2 to {MAX_OPTIONS} options, got {len(opts)}.", ephemeral=True)
            return
        if len(set(o.lower() for o in opts)) != len(opts):
            await interaction.response.send_message(
                "Options must be unique.", ephemeral=True)
            return
        if duration < 0 or duration > MAX_DURATION_MIN:
            await interaction.response.send_message(
                f"Duration is minutes, 0 (manual) to {MAX_DURATION_MIN} (7 days).",
                ephemeral=True)
            return
        if type == "multiple" and limit and not (1 <= limit <= len(opts)):
            await interaction.response.send_message(
                f"Limit must be 1 to {len(opts)} (total options).", ephemeral=True)
            return
        ends_at = time.time() + duration * 60 if duration else None
        conn = db._connect()
        with db._lock:
            cur = conn.execute(
                "INSERT INTO polls (guild_id, channel_id, creator_id, question, options,"
                " option_user_ids, ends_at, allow_change, poll_type, pick_limit, created_at)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                (interaction.guild_id, interaction.channel_id, interaction.user.id,
                 question, json.dumps(opts), json.dumps(option_user_ids),
                 ends_at, int(allow_change), type,
                 limit if type == "multiple" else 0, time.time()))
            poll_id = cur.lastrowid
            conn.commit()
        row = _get_poll(poll_id)
        botlog.log_event("polls", interaction.guild_id, interaction.user.id,
                         str(interaction.user), f"poll #{poll_id} created",
                         question)
        await interaction.response.send_message(
            embed=self._open_embed(row, opts), view=PollView(poll_id, opts))
        message = await interaction.original_response()
        with db._lock:
            conn.execute("UPDATE polls SET message_id=? WHERE id=?",
                         (message.id, poll_id))
            conn.commit()

    @poll.command(name="reveal", description="Reveal poll results now")
    @app_commands.describe(
        poll="Pick a specific open poll of yours (blank = most recent)")
    async def reveal(self, interaction: discord.Interaction,
                     poll: int | None = None):
        if poll is not None:
            row = _get_poll(poll)
            if row is None or row["status"] != "open" or row["guild_id"] != interaction.guild_id:
                await interaction.response.send_message(
                    "That poll is not open here.", ephemeral=True)
                return
        else:
            rows = _open_polls(interaction.guild_id, interaction.user.id)
            if not rows:
                await interaction.response.send_message(
                    "You have no open polls.", ephemeral=True)
                return
            row = rows[0]
        if row["creator_id"] != interaction.user.id and not staff.is_staff(interaction):
            await interaction.response.send_message(
                "Only the poll creator or staff can reveal it.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"Revealing poll #{row['id']}…", ephemeral=True)
        await self.reveal_poll(row)

    @reveal.autocomplete("poll")
    async def poll_autocomplete(self, interaction: discord.Interaction, current: str):
        rows = _open_polls(interaction.guild_id, interaction.user.id)
        return [app_commands.Choice(name=f"#{r['id']} {r['question']}"[:100], value=r["id"])
                for r in rows if current.lower() in r["question"].lower()][:25]


async def setup(bot: commands.Bot):
    await bot.add_cog(Poll(bot))
