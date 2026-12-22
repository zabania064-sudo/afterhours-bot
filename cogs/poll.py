"""Poll system (Theo's request, Grimm's design 2026-12-22).

- /poll create question options [duration] [allow_change]
  options comma-separated, 2-10. duration in MINUTES only; blank or 0
  means manual reveal. allow_change default true.
- /poll reveal [reveal] [poll] — reveal:true closes your most recent
  open poll immediately; poll picker for several open polls.
  Creator or staff only.

Votes are button presses, hidden while open (only total votes shown).
Reveal edits the message into Grimm's Result format: bars + numbers.
Storage in the shared SQLite (polls + poll_votes, PK poll+user).
Persistent views survive restarts; a 30s loop auto-reveals timed polls.
"""
import json
import time

import discord
from discord import app_commands
from discord.ext import commands, tasks

from core import db, staff, ui

MAX_OPTIONS = 10
MAX_DURATION_MIN = 10080  # 7 days
BAR_WIDTH = 20


def _ensure_tables():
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
                PRIMARY KEY (poll_id, user_id, option_index)
            );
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
            "SELECT option_index, COUNT(*) c FROM poll_votes WHERE poll_id=? GROUP BY option_index",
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
            "SELECT COUNT(*) c FROM poll_votes WHERE poll_id=?", (poll_id,)).fetchone()["c"]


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
            mine = [r["option_index"] for r in conn.execute(
                "SELECT option_index FROM poll_votes WHERE poll_id=? AND user_id=?",
                (poll_id, interaction.user.id))]
            if mine and not row["allow_change"] and (
                    row["poll_type"] == "single" or index in mine):
                # Locked: single-pick cannot change; multiple-pick can
                # still add new picks, just never remove one.
                msg = "Your vote is locked for this poll."
            elif index in mine:
                conn.execute("DELETE FROM poll_votes WHERE poll_id=? AND user_id=? AND option_index=?",
                             (poll_id, interaction.user.id, index))
                conn.commit()
                msg = f"Vote removed: {label}"
            elif (row["poll_type"] == "multiple" and row["pick_limit"]
                    and len(mine) >= row["pick_limit"]):
                msg = f"Pick limit reached: max {row['pick_limit']}."
            else:
                if row["poll_type"] == "single":
                    conn.execute("DELETE FROM poll_votes WHERE poll_id=? AND user_id=?",
                                 (poll_id, interaction.user.id))
                conn.execute(
                    "INSERT OR REPLACE INTO poll_votes (poll_id, user_id, option_index) VALUES (?,?,?)",
                    (poll_id, interaction.user.id, index))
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
        counts = _counts(row["id"], len(options))
        conn = db._connect()
        with db._lock:
            conn.execute("UPDATE polls SET status='closed' WHERE id=?", (row["id"],))
            conn.commit()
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
                " ends_at, allow_change, poll_type, pick_limit, created_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (interaction.guild_id, interaction.channel_id, interaction.user.id,
                 question, json.dumps(opts), ends_at, int(allow_change), type,
                 limit if type == "multiple" else 0, time.time()))
            poll_id = cur.lastrowid
            conn.commit()
        row = _get_poll(poll_id)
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
