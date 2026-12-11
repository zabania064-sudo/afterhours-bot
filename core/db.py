"""SQLite data layer for the After Hours economy bot.

One row per (guild_id, user_id). All money/XP mutations go through here so
balances can never be edited from two places at once.
"""
import sqlite3
import threading
import time
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent.parent / "data" / "economy.db"

_lock = threading.Lock()
_conn: sqlite3.Connection | None = None

# RPG add-on schema (kept as data so _connect stays readable). hp is the
# character's stored HP at time hp_at; regen is applied lazily on read by
# core.rpg (5% of max per minute out of combat).
_RPG_SCHEMA = (
    """
    CREATE TABLE IF NOT EXISTS rpg_characters (
        id         INTEGER PRIMARY KEY AUTOINCREMENT,
        guild_id   INTEGER NOT NULL,
        user_id    INTEGER NOT NULL,
        roster_id  TEXT    NOT NULL,
        class_id   TEXT    NOT NULL,
        rarity     TEXT    NOT NULL,
        level      INTEGER NOT NULL DEFAULT 1,
        xp         INTEGER NOT NULL DEFAULT 0,
        hp         REAL    NOT NULL DEFAULT 0,
        hp_at      REAL    NOT NULL DEFAULT 0,
        fruit      REAL    NOT NULL DEFAULT 1.0,
        atk_buff   INTEGER NOT NULL DEFAULT 0,
        is_main    INTEGER NOT NULL DEFAULT 0,
        died_at    REAL    NOT NULL DEFAULT 0,
        created_at REAL    NOT NULL DEFAULT 0
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_party (
        guild_id     INTEGER NOT NULL,
        user_id      INTEGER NOT NULL,
        slot         INTEGER NOT NULL,
        character_id INTEGER NOT NULL,
        PRIMARY KEY (guild_id, user_id, slot)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_equipment (
        guild_id     INTEGER NOT NULL,
        user_id      INTEGER NOT NULL,
        character_id INTEGER NOT NULL,
        slot         TEXT    NOT NULL,
        item_id      TEXT    NOT NULL,
        PRIMARY KEY (guild_id, user_id, character_id, slot)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_state (
        guild_id          INTEGER NOT NULL,
        user_id           INTEGER NOT NULL,
        pity              INTEGER NOT NULL DEFAULT 0,
        vendor_shopkeeper INTEGER NOT NULL DEFAULT 0,
        vendor_blacksmith INTEGER NOT NULL DEFAULT 0,
        hint_shopkeeper   INTEGER NOT NULL DEFAULT 0,
        hint_blacksmith   INTEGER NOT NULL DEFAULT 0,
        diary_owned       INTEGER NOT NULL DEFAULT 0,
        diary_read        INTEGER NOT NULL DEFAULT 0,
        worn_title        TEXT,
        dk_last_clear     REAL    NOT NULL DEFAULT 0,
        gate_open         INTEGER NOT NULL DEFAULT 0,
        dk_window_start   REAL    NOT NULL DEFAULT 0,
        dk_lockout_until  REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_cooldowns (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        key      TEXT    NOT NULL,
        until    REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, key)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_quest_streaks (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        rank     TEXT    NOT NULL,
        losses   INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, rank)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_kills (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        batch    INTEGER NOT NULL,
        slot     INTEGER NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, batch, slot)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_boss_kills (
        guild_id INTEGER NOT NULL,
        user_id  INTEGER NOT NULL,
        boss_id  TEXT    NOT NULL,
        count    INTEGER NOT NULL DEFAULT 0,
        last_at  REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, boss_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_titles (
        guild_id  INTEGER NOT NULL,
        user_id   INTEGER NOT NULL,
        title_id  TEXT    NOT NULL,
        earned_at REAL    NOT NULL DEFAULT 0,
        PRIMARY KEY (guild_id, user_id, title_id)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS rpg_server (
        guild_id INTEGER NOT NULL,
        key      TEXT    NOT NULL,
        value    TEXT    NOT NULL DEFAULT '',
        PRIMARY KEY (guild_id, key)
    )
    """,
)

# (guild_id, user_id) pairs this process has already inserted — get_user
# can skip its INSERT OR IGNORE + commit for rows it knows exist (rows
# are never deleted, so once known, always known in this process).
_known_users: set[tuple[int, int]] = set()

# Per-guild settings overrides, cached until any override is written.
# _settings_version is the invalidation counter settings.cfg_for keys
# its own cache on; every set/clear bumps it.
_overrides_cache: dict[int, dict[str, str]] = {}
_settings_version = 0


def _connect() -> sqlite3.Connection:
    global _conn
    if _conn is None:
        DB_PATH.parent.mkdir(parents=True, exist_ok=True)
        _conn = sqlite3.connect(DB_PATH, check_same_thread=False)
        _conn.row_factory = sqlite3.Row
        _conn.execute("PRAGMA journal_mode=WAL")
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                guild_id       INTEGER NOT NULL,
                user_id        INTEGER NOT NULL,
                wallet         INTEGER NOT NULL DEFAULT 0,
                bank           INTEGER NOT NULL DEFAULT 0,
                xp             INTEGER NOT NULL DEFAULT 0,
                level          INTEGER NOT NULL DEFAULT 0,
                msg_count      INTEGER NOT NULL DEFAULT 0,
                total_earned   INTEGER NOT NULL DEFAULT 0,
                total_gambled  INTEGER NOT NULL DEFAULT 0,
                total_won      INTEGER NOT NULL DEFAULT 0,
                last_chat      REAL    NOT NULL DEFAULT 0,
                last_xp        REAL    NOT NULL DEFAULT 0,
                daily_last     REAL    NOT NULL DEFAULT 0,
                daily_streak   INTEGER NOT NULL DEFAULT 0,
                weekly_last    REAL    NOT NULL DEFAULT 0,
                work_last      REAL    NOT NULL DEFAULT 0,
                rep            INTEGER NOT NULL DEFAULT 0,
                last_rep_given REAL    NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS requests (
                id          INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id    INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                item_id     TEXT    NOT NULL,
                details     TEXT    NOT NULL DEFAULT '',
                price       INTEGER NOT NULL DEFAULT 0,
                status      TEXT    NOT NULL DEFAULT 'pending',
                created_at  REAL    NOT NULL DEFAULT 0
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS personal_roles (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                role_id  INTEGER NOT NULL,
                PRIMARY KEY (guild_id, user_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS settings (
                guild_id INTEGER NOT NULL,
                key      TEXT    NOT NULL,
                value    TEXT    NOT NULL,
                PRIMARY KEY (guild_id, key)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS price_audit (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                actor_id   INTEGER NOT NULL,
                market     TEXT    NOT NULL,
                item_id    TEXT    NOT NULL,
                field      TEXT    NOT NULL,
                old_value  TEXT    NOT NULL,
                new_value  TEXT    NOT NULL,
                created_at REAL    NOT NULL DEFAULT 0
            )
            """
        )
        # Bot log (2026-12-11, Theo's ask): who used what from the
        # bot. One table, four categories (commands / moderation /
        # economy / errors); price_audit stays its own table.
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS bot_log (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL DEFAULT 0,
                category   TEXT    NOT NULL,
                user_id    INTEGER NOT NULL DEFAULT 0,
                user_name  TEXT    NOT NULL DEFAULT '',
                action     TEXT    NOT NULL,
                detail     TEXT    NOT NULL DEFAULT '',
                created_at REAL    NOT NULL DEFAULT 0
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_items (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                item_id  TEXT    NOT NULL,
                PRIMARY KEY (guild_id, user_id, item_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS user_achievements (
                guild_id      INTEGER NOT NULL,
                user_id       INTEGER NOT NULL,
                achievement_id TEXT   NOT NULL,
                unlocked_at   REAL    NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, achievement_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS mission_progress (
                guild_id  INTEGER NOT NULL,
                user_id   INTEGER NOT NULL,
                day       TEXT    NOT NULL,
                mission_id TEXT   NOT NULL,
                progress  INTEGER NOT NULL DEFAULT 0,
                done      INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, day, mission_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS level_badges (
                guild_id  INTEGER NOT NULL,
                user_id   INTEGER NOT NULL,
                level     INTEGER NOT NULL,
                earned_at REAL    NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, level)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS inventory (
                guild_id INTEGER NOT NULL,
                user_id  INTEGER NOT NULL,
                item_id  TEXT    NOT NULL,
                qty      INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, item_id)
            )
            """
        )
        # Phase 3 stat columns (added after the original schema shipped)
        cols = {r["name"] for r in _conn.execute("PRAGMA table_info(users)").fetchall()}
        for col in ("games_played", "games_won", "biggest_win", "missions_done",
                    "fish_caught", "ores_mined", "trades_done"):
            if col not in cols:
                _conn.execute(f"ALTER TABLE users ADD COLUMN {col} INTEGER NOT NULL DEFAULT 0")
        # Phase 4 cooldown timestamps (REAL, like work_last)
        for col in ("fish_last", "mine_last"):
            if col not in cols:
                _conn.execute(f"ALTER TABLE users ADD COLUMN {col} REAL NOT NULL DEFAULT 0")
        # Phase 5: games restriction expiry (cheating penalty)
        if "restricted_until" not in cols:
            _conn.execute("ALTER TABLE users ADD COLUMN restricted_until REAL NOT NULL DEFAULT 0")
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS marriages (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                husband_id INTEGER NOT NULL,
                wife_id    INTEGER NOT NULL,
                married_at REAL    NOT NULL DEFAULT 0,
                joint_bank INTEGER,
                status     TEXT    NOT NULL DEFAULT 'active',
                divorced_at REAL   NOT NULL DEFAULT 0
            )
            """
        )
        # Remarriage cooldown: when the marriage ended in divorce
        # (stamped by close_marriage; 0 while active / for old rows).
        mcols = {r["name"] for r in _conn.execute("PRAGMA table_info(marriages)").fetchall()}
        if "divorced_at" not in mcols:
            _conn.execute("ALTER TABLE marriages ADD COLUMN divorced_at REAL NOT NULL DEFAULT 0")
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS children (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                child_id   INTEGER NOT NULL,
                parent_a   INTEGER NOT NULL,
                parent_b   INTEGER,
                created_at REAL    NOT NULL DEFAULT 0
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS siblings (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                user_a     INTEGER NOT NULL,
                user_b     INTEGER NOT NULL,
                relation   TEXT    NOT NULL,
                created_at REAL    NOT NULL DEFAULT 0
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS family_requests (
                id         INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id   INTEGER NOT NULL,
                kind       TEXT    NOT NULL,
                user_id    INTEGER NOT NULL,
                partner_id INTEGER NOT NULL,
                status     TEXT    NOT NULL DEFAULT 'pending',
                created_at REAL    NOT NULL DEFAULT 0,
                ring_id    INTEGER
            )
            """
        )
        # Wedding rings: one row per physical ring, because a member can
        # hold several and each carries its provenance — source_id is who
        # gave it to the current owner (NULL = bought in the shop).
        # user_items can't hold this: it is unique per item per user.
        # prev_source_id remembers the source from before a proposal
        # transfer so a failed ceremony restores the ring exactly.
        # tier is the shop item id of the ring's tier (see
        # family.RING_TIERS); rings minted before tiers existed read as
        # the old single ring's price point, ring_azure_sapphire.
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS rings (
                id             INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id       INTEGER NOT NULL,
                owner_id       INTEGER NOT NULL,
                source_id      INTEGER,
                prev_source_id INTEGER,
                tier           TEXT    NOT NULL DEFAULT 'ring_azure_sapphire',
                created_at     REAL    NOT NULL DEFAULT 0
            )
            """
        )
        rcols = {r["name"] for r in _conn.execute("PRAGMA table_info(rings)").fetchall()}
        if "tier" not in rcols:
            _conn.execute("ALTER TABLE rings ADD COLUMN tier TEXT NOT NULL DEFAULT 'ring_azure_sapphire'")
        # The ring a marriage request moved (added after family_requests
        # shipped; old rows read NULL = no ring in flight).
        frcols = {r["name"] for r in _conn.execute("PRAGMA table_info(family_requests)").fetchall()}
        if "ring_id" not in frcols:
            _conn.execute("ALTER TABLE family_requests ADD COLUMN ring_id INTEGER")
        # Pickaxes: one row per member per tier — qty counts every
        # pickaxe of that tier they hold (the one in hand included) and
        # active_uses is the in-hand one's remaining durability. A stack
        # model, not user_items: pickaxes are consumables with quantity,
        # so they need their own table like rings did.
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS pickaxes (
                guild_id    INTEGER NOT NULL,
                user_id     INTEGER NOT NULL,
                tier_id     TEXT    NOT NULL,
                qty         INTEGER NOT NULL DEFAULT 0,
                active_uses INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, user_id, tier_id)
            )
            """
        )
        _conn.execute(
            """
            CREATE TABLE IF NOT EXISTS interact_counts (
                guild_id  INTEGER NOT NULL,
                actor_id  INTEGER NOT NULL,
                target_id INTEGER NOT NULL,
                action    TEXT    NOT NULL,
                count     INTEGER NOT NULL DEFAULT 0,
                PRIMARY KEY (guild_id, actor_id, target_id, action)
            )
            """
        )
        # RPG add-on tables (sealed feature: its own tables, keyed the
        # same (guild_id, user_id) way as everything else; the only
        # shared surface is the users.wallet balance).
        for stmt in _RPG_SCHEMA:
            _conn.execute(stmt)
        # Death state (Amendments G/H): when a character died; 0 while
        # alive. Added after the RPG schema first shipped.
        rpg_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(rpg_characters)").fetchall()}
        if "died_at" not in rpg_cols:
            _conn.execute("ALTER TABLE rpg_characters ADD COLUMN died_at REAL NOT NULL DEFAULT 0")
        # Endgame state (Amendments E/F): the personal gate and the
        # challenge window / lockout clocks. Added with Stage 2.
        state_cols = {r["name"] for r in _conn.execute("PRAGMA table_info(rpg_state)").fetchall()}
        if "gate_open" not in state_cols:
            _conn.execute("ALTER TABLE rpg_state ADD COLUMN gate_open INTEGER NOT NULL DEFAULT 0")
        if "dk_window_start" not in state_cols:
            _conn.execute("ALTER TABLE rpg_state ADD COLUMN dk_window_start REAL NOT NULL DEFAULT 0")
        if "dk_lockout_until" not in state_cols:
            _conn.execute("ALTER TABLE rpg_state ADD COLUMN dk_lockout_until REAL NOT NULL DEFAULT 0")
        # Indexes for the hot lookups: leaderboard sorts + rank position
        # (users), pending-request boards, and the family-tree queries.
        for stmt in (
            "CREATE INDEX IF NOT EXISTS idx_users_guild_xp ON users (guild_id, xp DESC)",
            "CREATE INDEX IF NOT EXISTS idx_users_guild_level ON users (guild_id, level DESC)",
            "CREATE INDEX IF NOT EXISTS idx_requests_guild_status ON requests (guild_id, status, id)",
            "CREATE INDEX IF NOT EXISTS idx_family_requests_guild_status "
            "ON family_requests (guild_id, status, id)",
            "CREATE INDEX IF NOT EXISTS idx_children_child ON children (guild_id, child_id)",
            "CREATE INDEX IF NOT EXISTS idx_children_parents ON children (guild_id, parent_a, parent_b)",
            "CREATE INDEX IF NOT EXISTS idx_marriages_husband ON marriages (guild_id, husband_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_marriages_wife ON marriages (guild_id, wife_id, status)",
            "CREATE INDEX IF NOT EXISTS idx_siblings_pair ON siblings (guild_id, user_a, user_b)",
            "CREATE INDEX IF NOT EXISTS idx_bot_log_guild_cat ON bot_log (guild_id, category, id DESC)",
        ):
            _conn.execute(stmt)
        _conn.commit()
    return _conn


def get_user(guild_id: int, user_id: int) -> sqlite3.Row:
    conn = _connect()
    with _lock:
        if (guild_id, user_id) not in _known_users:
            conn.execute(
                "INSERT OR IGNORE INTO users (guild_id, user_id) VALUES (?, ?)",
                (guild_id, user_id),
            )
            conn.commit()
            _known_users.add((guild_id, user_id))
        cur = conn.execute(
            "SELECT * FROM users WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        )
        return cur.fetchone()


def update(guild_id: int, user_id: int, **fields) -> None:
    if not fields:
        return
    conn = _connect()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn.execute(
            f"UPDATE users SET {cols} WHERE guild_id = ? AND user_id = ?",
            (*fields.values(), guild_id, user_id),
        )
        conn.commit()


def add_wallet(guild_id: int, user_id: int, amount: int, *, earned: bool = False) -> int:
    """Adjust wallet by amount (may be negative). Returns the new balance.
    Callers must check affordability before subtracting."""
    user = get_user(guild_id, user_id)
    new_balance = max(0, user["wallet"] + amount)
    fields = {"wallet": new_balance}
    if earned and amount > 0:
        fields["total_earned"] = user["total_earned"] + amount
    update(guild_id, user_id, **fields)
    if amount:
        try:
            add_bot_log(guild_id, "economy", user_id, "", "wallet",
                        f"{amount:+,} AHC -> wallet {new_balance:,}")
        except Exception:
            pass  # a log write must never break the movement it records
    return new_balance


def leaderboard(guild_id: int, column: str, limit: int = 10) -> list[sqlite3.Row]:
    allowed = {"wallet", "bank", "xp", "level", "total_earned", "rep", "total_won", "msg_count"}
    if column not in allowed:
        raise ValueError(f"bad leaderboard column: {column}")
    conn = _connect()
    with _lock:
        cur = conn.execute(
            f"SELECT * FROM users WHERE guild_id = ? ORDER BY {column} DESC, wallet + bank DESC LIMIT ?",
            (guild_id, limit),
        )
        return cur.fetchall()


def leaderboard_net_worth(guild_id: int, limit: int = 10) -> list[sqlite3.Row]:
    """Top members by wallet + bank, sorted in SQL. (The old richest
    board fetched the top 25 by wallet and re-sorted in Python, which
    could miss a member whose money sits mostly in the bank.)"""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "SELECT * FROM users WHERE guild_id = ? ORDER BY wallet + bank DESC, user_id LIMIT ?",
            (guild_id, limit),
        )
        return cur.fetchall()


def rank_position(guild_id: int, user_id: int) -> int:
    """The user's 1-based place on the guild's XP board. Ties break by
    user_id so the position is deterministic."""
    user = get_user(guild_id, user_id)
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT COUNT(*) AS ahead FROM users WHERE guild_id = ? "
            "AND (xp > ? OR (xp = ? AND user_id < ?))",
            (guild_id, user["xp"], user["xp"], user_id),
        ).fetchone()
        return int(row["ahead"]) + 1


def now() -> float:
    return time.time()


# ---------- Phase 2: shop requests, personal roles, owned items ----------

def create_request(guild_id: int, user_id: int, item_id: str, details: str, price: int) -> int:
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO requests (guild_id, user_id, item_id, details, price, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, item_id, details, price, now()),
        )
        conn.commit()
        return cur.lastrowid


def get_request(request_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute("SELECT * FROM requests WHERE id = ?", (request_id,)).fetchone()


def set_request_status(request_id: int, status: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute("UPDATE requests SET status = ? WHERE id = ?", (status, request_id))
        conn.commit()


def pending_requests(guild_id: int, limit: int = 20) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM requests WHERE guild_id = ? AND status = 'pending' ORDER BY id LIMIT ?",
            (guild_id, limit),
        ).fetchall()


def set_personal_role(guild_id: int, user_id: int, role_id: int) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO personal_roles (guild_id, user_id, role_id) VALUES (?, ?, ?)",
            (guild_id, user_id, role_id),
        )
        conn.commit()


def get_personal_role(guild_id: int, user_id: int) -> int | None:
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT role_id FROM personal_roles WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()
        return row["role_id"] if row else None


def add_user_item(guild_id: int, user_id: int, item_id: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO user_items (guild_id, user_id, item_id) VALUES (?, ?, ?)",
            (guild_id, user_id, item_id),
        )
        conn.commit()


def overrides_version() -> int:
    """Bumps on every override write; settings.cfg_for caches on it."""
    return _settings_version


def _bump_settings_version() -> None:
    global _settings_version
    _settings_version += 1
    _overrides_cache.clear()


def get_overrides(guild_id: int) -> dict[str, str]:
    """The guild's settings overrides. Cached in memory (the revive
    listener reads these on every message); any write invalidates."""
    cached = _overrides_cache.get(guild_id)
    if cached is not None:
        return dict(cached)
    conn = _connect()
    with _lock:
        rows = conn.execute("SELECT key, value FROM settings WHERE guild_id = ?", (guild_id,)).fetchall()
        result = {r["key"]: r["value"] for r in rows}
    _overrides_cache[guild_id] = result
    return dict(result)


def set_override(guild_id: int, key: str, value: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
            (guild_id, key, value),
        )
        conn.commit()
    _bump_settings_version()


def clear_override(guild_id: int, key: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute("DELETE FROM settings WHERE guild_id = ? AND key = ?", (guild_id, key))
        conn.commit()
    _bump_settings_version()


def record_price_audit(guild_id: int, actor_id: int, market: str,
                       item_id: str, field: str, old_value: str,
                       new_value: str) -> None:
    """One audit line per price/economy edit: who, market, item (or
    ALL), field, old -> new. Append-only; never updated."""
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO price_audit (guild_id, actor_id, market, item_id,"
            " field, old_value, new_value, created_at)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, actor_id, market, item_id, field, old_value,
             new_value, now()),
        )
        conn.commit()


def apply_price_writes(guild_id: int, writes: list, audits: list) -> None:
    """One transaction for a whole price edit: override writes
    ((key, value) sets, (key, None) clears) plus their audit rows
    land together or not at all — an All-items stamp can never
    half-apply."""
    conn = _connect()
    with _lock:
        try:
            for key, value in writes:
                if value is None:
                    conn.execute(
                        "DELETE FROM settings WHERE guild_id = ? AND key = ?",
                        (guild_id, key))
                else:
                    conn.execute(
                        "INSERT INTO settings (guild_id, key, value) VALUES (?, ?, ?)"
                        " ON CONFLICT(guild_id, key) DO UPDATE SET value = excluded.value",
                        (guild_id, key, value))
            for actor_id, market, item_id, field, old, new in audits:
                conn.execute(
                    "INSERT INTO price_audit (guild_id, actor_id, market, item_id,"
                    " field, old_value, new_value, created_at)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                    (guild_id, actor_id, market, item_id, field, old, new, now()))
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        _bump_settings_version()


def price_audit_rows(guild_id: int, limit: int = 200) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM price_audit WHERE guild_id = ?"
            " ORDER BY id DESC LIMIT ?",
            (guild_id, limit),
        ).fetchall()


def add_bot_log(guild_id: int, category: str, user_id: int,
                user_name: str, action: str, detail: str = "") -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO bot_log (guild_id, category, user_id, user_name,"
            " action, detail, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (guild_id or 0, category, user_id or 0, user_name or "",
             action, detail or "", now()),
        )
        conn.commit()


def bot_log_rows(guild_id: int, category: str, user_id: int | None = None,
                 limit: int = 20) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        if user_id:
            return conn.execute(
                "SELECT * FROM bot_log WHERE guild_id = ? AND category = ?"
                " AND user_id = ? ORDER BY id DESC LIMIT ?",
                (guild_id, category, user_id, limit)).fetchall()
        return conn.execute(
            "SELECT * FROM bot_log WHERE guild_id = ? AND category = ?"
            " ORDER BY id DESC LIMIT ?",
            (guild_id, category, limit)).fetchall()


def get_user_items(guild_id: int, user_id: int) -> list[str]:
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT item_id FROM user_items WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchall()
        return [r["item_id"] for r in rows]


# ---------- Phase 3: gambling stats, achievements, missions ----------

def record_game(guild_id: int, user_id: int, wager: int, payout: int) -> None:
    """Track gambling stats for achievements/leaderboards. payout is the
    TOTAL returned to the player (0 on a loss)."""
    user = get_user(guild_id, user_id)
    net = payout - wager
    update(guild_id, user_id,
           games_played=user["games_played"] + 1,
           games_won=user["games_won"] + (1 if payout > wager else 0),
           biggest_win=max(user["biggest_win"], net if net > 0 else 0))
    try:
        add_bot_log(guild_id, "economy", user_id, "", "gambling",
                    f"wager {wager:,} AHC, payout {payout:,} AHC (net {net:+,})")
    except Exception:
        pass


def get_unlocked(guild_id: int, user_id: int) -> set[str]:
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT achievement_id FROM user_achievements WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchall()
        return {r["achievement_id"] for r in rows}


def unlock(guild_id: int, user_id: int, achievement_id: str) -> bool:
    """Returns True only when this call newly unlocked it."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT OR IGNORE INTO user_achievements (guild_id, user_id, achievement_id, unlocked_at) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, user_id, achievement_id, now()),
        )
        conn.commit()
        return cur.rowcount > 0


def get_level_badges(guild_id: int, user_id: int) -> list[int]:
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT level FROM level_badges WHERE guild_id = ? AND user_id = ? ORDER BY level",
            (guild_id, user_id),
        ).fetchall()
    return [r["level"] for r in rows]


def add_level_badge(guild_id: int, user_id: int, level: int) -> bool:
    """Record a level badge. Returns True if it was newly earned."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT OR IGNORE INTO level_badges (guild_id, user_id, level, earned_at) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, level, now()),
        )
        conn.commit()
        return cur.rowcount > 0


def get_mission_rows(guild_id: int, user_id: int, day: str) -> dict[str, sqlite3.Row]:
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT * FROM mission_progress WHERE guild_id = ? AND user_id = ? AND day = ?",
            (guild_id, user_id, day),
        ).fetchall()
        return {r["mission_id"]: r for r in rows}


def bump_mission(guild_id: int, user_id: int, day: str, mission_id: str, amount: int) -> tuple[int, bool]:
    """Add progress; returns (new_progress, already_done)."""
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO mission_progress (guild_id, user_id, day, mission_id) VALUES (?, ?, ?, ?)",
            (guild_id, user_id, day, mission_id),
        )
        row = conn.execute(
            "SELECT progress, done FROM mission_progress WHERE guild_id = ? AND user_id = ? AND day = ? AND mission_id = ?",
            (guild_id, user_id, day, mission_id),
        ).fetchone()
        if row["done"]:
            conn.commit()
            return row["progress"], True
        new_progress = row["progress"] + amount
        conn.execute(
            "UPDATE mission_progress SET progress = ? WHERE guild_id = ? AND user_id = ? AND day = ? AND mission_id = ?",
            (new_progress, guild_id, user_id, day, mission_id),
        )
        conn.commit()
        return new_progress, False


def complete_mission(guild_id: int, user_id: int, day: str, mission_id: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "UPDATE mission_progress SET done = 1 WHERE guild_id = ? AND user_id = ? AND day = ? AND mission_id = ?",
            (guild_id, user_id, day, mission_id),
        )
        conn.commit()


# ---------- Phase 4: stackable inventory + atomic trades ----------

def _inv_add(conn, guild_id: int, user_id: int, item_id: str, qty: int) -> None:
    conn.execute(
        "INSERT INTO inventory (guild_id, user_id, item_id, qty) VALUES (?, ?, ?, ?) "
        "ON CONFLICT (guild_id, user_id, item_id) DO UPDATE SET qty = qty + excluded.qty",
        (guild_id, user_id, item_id, qty),
    )


def _inv_sub(conn, guild_id: int, user_id: int, item_id: str, qty: int) -> None:
    conn.execute(
        "UPDATE inventory SET qty = qty - ? WHERE guild_id = ? AND user_id = ? AND item_id = ?",
        (qty, guild_id, user_id, item_id),
    )
    conn.execute(
        "DELETE FROM inventory WHERE guild_id = ? AND user_id = ? AND item_id = ? AND qty <= 0",
        (guild_id, user_id, item_id),
    )


def _inv_qty(conn, guild_id: int, user_id: int, item_id: str) -> int:
    row = conn.execute(
        "SELECT qty FROM inventory WHERE guild_id = ? AND user_id = ? AND item_id = ?",
        (guild_id, user_id, item_id),
    ).fetchone()
    return row["qty"] if row else 0


def add_inventory(guild_id: int, user_id: int, item_id: str, qty: int = 1) -> None:
    if qty <= 0:
        return
    conn = _connect()
    with _lock:
        _inv_add(conn, guild_id, user_id, item_id, qty)
        conn.commit()


def remove_inventory(guild_id: int, user_id: int, item_id: str, qty: int = 1) -> bool:
    """Take qty of an item out of a user's inventory. Returns False (and
    takes nothing) when they hold less than qty."""
    if qty <= 0:
        return False
    conn = _connect()
    with _lock:
        if _inv_qty(conn, guild_id, user_id, item_id) < qty:
            return False
        _inv_sub(conn, guild_id, user_id, item_id, qty)
        conn.commit()
        return True


def inventory_qty(guild_id: int, user_id: int, item_id: str) -> int:
    conn = _connect()
    with _lock:
        return _inv_qty(conn, guild_id, user_id, item_id)


def get_inventory(guild_id: int, user_id: int) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT item_id, qty FROM inventory WHERE guild_id = ? AND user_id = ? AND qty > 0 "
            "ORDER BY item_id",
            (guild_id, user_id),
        ).fetchall()


def execute_trade(guild_id: int, giver_id: int, receiver_id: int,
                  giver_items: dict | None = None, receiver_items: dict | None = None,
                  giver_ahc: int = 0, receiver_ahc: int = 0) -> tuple[bool, str]:
    """Move both sides of a trade in ONE transaction, or nothing at all.

    Everything is re-validated inside the transaction (wallets and item
    stacks may have changed since the offer was made), so an accepted
    trade can never duplicate items or drive a balance negative.
    Returns (True, "") on success, (False, reason) when refused.
    """
    giver_items = dict(giver_items or {})
    receiver_items = dict(receiver_items or {})
    if giver_id == receiver_id:
        return False, "You can't trade with yourself."
    if giver_ahc < 0 or receiver_ahc < 0:
        return False, "Trade amounts can't be negative."
    if any(qty <= 0 for qty in giver_items.values()) or any(qty <= 0 for qty in receiver_items.values()):
        return False, "Item quantities must be positive."
    if not giver_items and not receiver_items and giver_ahc == 0 and receiver_ahc == 0:
        return False, "That trade is empty — offer something."
    conn = _connect()
    with _lock:
        for uid in (giver_id, receiver_id):
            conn.execute(
                "INSERT OR IGNORE INTO users (guild_id, user_id) VALUES (?, ?)",
                (guild_id, uid),
            )
        conn.commit()
        try:
            wallets = {
                uid: conn.execute(
                    "SELECT wallet FROM users WHERE guild_id = ? AND user_id = ?",
                    (guild_id, uid),
                ).fetchone()["wallet"]
                for uid in (giver_id, receiver_id)
            }
            if wallets[giver_id] < giver_ahc:
                return False, "The offer no longer holds: the giver doesn't have that much AHC."
            if wallets[receiver_id] < receiver_ahc:
                return False, "The offer no longer holds: the other side doesn't have that much AHC."
            for item_id, qty in giver_items.items():
                if _inv_qty(conn, guild_id, giver_id, item_id) < qty:
                    return False, f"The offer no longer holds: the giver is short on {item_id}."
            for item_id, qty in receiver_items.items():
                if _inv_qty(conn, guild_id, receiver_id, item_id) < qty:
                    return False, f"The offer no longer holds: the other side is short on {item_id}."
            if giver_ahc:
                conn.execute(
                    "UPDATE users SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?",
                    (giver_ahc, guild_id, giver_id),
                )
                conn.execute(
                    "UPDATE users SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?",
                    (giver_ahc, guild_id, receiver_id),
                )
            if receiver_ahc:
                conn.execute(
                    "UPDATE users SET wallet = wallet - ? WHERE guild_id = ? AND user_id = ?",
                    (receiver_ahc, guild_id, receiver_id),
                )
                conn.execute(
                    "UPDATE users SET wallet = wallet + ? WHERE guild_id = ? AND user_id = ?",
                    (receiver_ahc, guild_id, giver_id),
                )
            for item_id, qty in giver_items.items():
                _inv_sub(conn, guild_id, giver_id, item_id, qty)
                _inv_add(conn, guild_id, receiver_id, item_id, qty)
            for item_id, qty in receiver_items.items():
                _inv_sub(conn, guild_id, receiver_id, item_id, qty)
                _inv_add(conn, guild_id, giver_id, item_id, qty)
            conn.execute(
                "UPDATE users SET trades_done = trades_done + 1 WHERE guild_id = ? AND user_id IN (?, ?)",
                (guild_id, giver_id, receiver_id),
            )
            conn.commit()
            return True, ""
        except Exception:
            conn.rollback()
            raise


# ---------- Phase 5: marriages, children, family requests, interact ----------

def get_marriage(guild_id: int, user_id: int) -> sqlite3.Row | None:
    """The user's ACTIVE marriage, whichever side of it they're on."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM marriages WHERE guild_id = ? AND status = 'active' "
            "AND (husband_id = ? OR wife_id = ?) ORDER BY id LIMIT 1",
            (guild_id, user_id, user_id),
        ).fetchone()


def find_marriage_between(guild_id: int, a: int, b: int) -> sqlite3.Row | None:
    """Any marriage record between these two users (active first) — the
    family tree uses it to learn who held the husband/wife roles even
    after a divorce."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM marriages WHERE guild_id = ? AND "
            "((husband_id = ? AND wife_id = ?) OR (husband_id = ? AND wife_id = ?)) "
            "ORDER BY (status = 'active') DESC, id DESC LIMIT 1",
            (guild_id, a, b, b, a),
        ).fetchone()


def get_marriage_by_id(marriage_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute("SELECT * FROM marriages WHERE id = ?", (marriage_id,)).fetchone()


def create_marriage(guild_id: int, husband_id: int, wife_id: int, married_at: float) -> int:
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO marriages (guild_id, husband_id, wife_id, married_at) VALUES (?, ?, ?, ?)",
            (guild_id, husband_id, wife_id, married_at),
        )
        conn.commit()
        return cur.lastrowid


def set_joint_bank(marriage_id: int, value: int | None) -> None:
    conn = _connect()
    with _lock:
        conn.execute("UPDATE marriages SET joint_bank = ? WHERE id = ?", (value, marriage_id))
        conn.commit()


def close_marriage(marriage_id: int) -> None:
    """Close a marriage as divorced, stamping WHEN — the remarriage
    cooldown runs from divorced_at. Only the divorce flow calls this,
    so only divorces start a cooldown."""
    conn = _connect()
    with _lock:
        conn.execute("UPDATE marriages SET status = 'divorced', joint_bank = NULL, "
                     "divorced_at = ? WHERE id = ?",
                     (now(), marriage_id))
        conn.commit()


def last_divorced_at(guild_id: int, user_id: int) -> float:
    """When this user's most recent marriage ended in divorce
    (0.0 = never divorced in this guild)."""
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT MAX(divorced_at) AS d FROM marriages WHERE guild_id = ? "
            "AND status = 'divorced' AND (husband_id = ? OR wife_id = ?)",
            (guild_id, user_id, user_id),
        ).fetchone()
    return float(row["d"] or 0.0)


def add_child(guild_id: int, child_id: int, parent_a: int, parent_b: int | None) -> int:
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO children (guild_id, child_id, parent_a, parent_b, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, child_id, parent_a, parent_b, now()),
        )
        conn.commit()
        return cur.lastrowid


def get_parents(guild_id: int, child_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM children WHERE guild_id = ? AND child_id = ? ORDER BY id LIMIT 1",
            (guild_id, child_id),
        ).fetchone()


def get_children(guild_id: int, parent_id: int) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM children WHERE guild_id = ? AND (parent_a = ? OR parent_b = ?) ORDER BY id",
            (guild_id, parent_id, parent_id),
        ).fetchall()


def get_children_of_couple(guild_id: int, a: int, b: int) -> list[sqlite3.Row]:
    """Children whose TWO recorded parents are exactly this pair (either
    order). Single-parent rows (adoptions by one spouse) are not the
    couple's children and are never touched by a divorce."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM children WHERE guild_id = ? AND "
            "((parent_a = ? AND parent_b = ?) OR (parent_a = ? AND parent_b = ?)) ORDER BY id",
            (guild_id, a, b, b, a),
        ).fetchall()


def dissolve_children_of_couple(guild_id: int, a: int, b: int) -> int:
    """Delete the couple's child links outright. Returns rows removed."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "DELETE FROM children WHERE guild_id = ? AND "
            "((parent_a = ? AND parent_b = ?) OR (parent_a = ? AND parent_b = ?))",
            (guild_id, a, b, b, a),
        )
        conn.commit()
        return cur.rowcount


def reassign_children_to_parent(guild_id: int, a: int, b: int, keeper_id: int) -> int:
    """The couple's children stay under ONE parent: parent_a becomes the
    keeper, parent_b clears. Returns rows updated."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "UPDATE children SET parent_a = ?, parent_b = NULL WHERE guild_id = ? AND "
            "((parent_a = ? AND parent_b = ?) OR (parent_a = ? AND parent_b = ?))",
            (keeper_id, guild_id, a, b, b, a),
        )
        conn.commit()
        return cur.rowcount


def remove_child_links(guild_id: int, child_id: int) -> int:
    """Disown: delete the child's own parents row — the upward links to
    BOTH recorded parents — so the child leaves the family entirely.
    Rows where the child is a PARENT (their own children) are untouched.
    Returns rows removed."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "DELETE FROM children WHERE guild_id = ? AND child_id = ?",
            (guild_id, child_id),
        )
        conn.commit()
        return cur.rowcount


# ---------- siblings ----------

def add_sibling(guild_id: int, asker_id: int, target_id: int, relation: str) -> int:
    """Record a sibling bond: user_a is the asker, user_b the target,
    and `relation` is the word the asker chose FOR the target ("my
    brother" / "my sister")."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO siblings (guild_id, user_a, user_b, relation, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, asker_id, target_id, relation, now()),
        )
        conn.commit()
        return cur.lastrowid


def get_sibling_link(guild_id: int, a: int, b: int) -> sqlite3.Row | None:
    """The sibling bond between these two users, either direction."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM siblings WHERE guild_id = ? AND "
            "((user_a = ? AND user_b = ?) OR (user_a = ? AND user_b = ?)) ORDER BY id LIMIT 1",
            (guild_id, a, b, b, a),
        ).fetchone()


def get_siblings(guild_id: int, user_id: int) -> list[sqlite3.Row]:
    """Every sibling bond this user is part of, oldest first."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM siblings WHERE guild_id = ? AND (user_a = ? OR user_b = ?) ORDER BY id",
            (guild_id, user_id, user_id),
        ).fetchall()


def sibling_other(row, user_id: int) -> int:
    """The other side of a siblings row."""
    return row["user_b"] if row["user_a"] == user_id else row["user_a"]


def remove_sibling(guild_id: int, a: int, b: int) -> int:
    """Disown sibling: delete the pair's bond, either direction.
    Returns rows removed (0 when they weren't siblings)."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "DELETE FROM siblings WHERE guild_id = ? AND "
            "((user_a = ? AND user_b = ?) OR (user_a = ? AND user_b = ?))",
            (guild_id, a, b, b, a),
        )
        conn.commit()
        return cur.rowcount


def create_family_request(guild_id: int, kind: str, user_id: int, partner_id: int) -> int:
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO family_requests (guild_id, kind, user_id, partner_id, created_at) "
            "VALUES (?, ?, ?, ?, ?)",
            (guild_id, kind, user_id, partner_id, now()),
        )
        conn.commit()
        return cur.lastrowid


def get_family_request(request_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute("SELECT * FROM family_requests WHERE id = ?", (request_id,)).fetchone()


def set_family_request_status(request_id: int, status: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute("UPDATE family_requests SET status = ? WHERE id = ?", (status, request_id))
        conn.commit()


def pending_family_requests(guild_id: int, limit: int = 50) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM family_requests WHERE guild_id = ? AND status = 'pending' ORDER BY id LIMIT ?",
            (guild_id, limit),
        ).fetchall()


def family_board_number(guild_id: int, request_id: int) -> int | None:
    """The number the staff board shows for a pending family request:
    its 1-based position in the guild's pending queue, in filing
    order. The queue renumbers itself — when the board empties, the
    next request filed is #1 again. None when it is not pending."""
    for pos, row in enumerate(pending_family_requests(guild_id, limit=1000), 1):
        if row["id"] == request_id:
            return pos
    return None


def find_pending_family_request(guild_id: int, kind: str, a: int, b: int) -> sqlite3.Row | None:
    """A pending request of this kind between these two users, either
    direction — the duplicate guard for the board."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM family_requests WHERE guild_id = ? AND kind = ? AND status = 'pending' "
            "AND ((user_id = ? AND partner_id = ?) OR (user_id = ? AND partner_id = ?)) LIMIT 1",
            (guild_id, kind, a, b, b, a),
        ).fetchone()


def set_family_request_ring(request_id: int, ring_id: int | None) -> None:
    conn = _connect()
    with _lock:
        conn.execute("UPDATE family_requests SET ring_id = ? WHERE id = ?", (ring_id, request_id))
        conn.commit()


# ---------- wedding rings (per-instance items with provenance) ----------

def add_ring(guild_id: int, owner_id: int, source_id: int | None = None,
             tier: str = "ring_azure_sapphire") -> int:
    """Mint one ring for its owner. source_id is who gave it to them
    (None = bought in the shop); tier is the ring's tier item id (the
    default is the old single ring's price point — see
    family.RING_TIERS). Returns the ring's id."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO rings (guild_id, owner_id, source_id, tier, created_at) VALUES (?, ?, ?, ?, ?)",
            (guild_id, owner_id, source_id, tier, now()),
        )
        conn.commit()
        return cur.lastrowid


def get_ring(ring_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute("SELECT * FROM rings WHERE id = ?", (ring_id,)).fetchone()


def get_rings(guild_id: int, owner_id: int) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rings WHERE guild_id = ? AND owner_id = ? ORDER BY id",
            (guild_id, owner_id),
        ).fetchall()


def count_rings(guild_id: int, owner_id: int, tier: str | None = None) -> int:
    conn = _connect()
    with _lock:
        if tier is None:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM rings WHERE guild_id = ? AND owner_id = ?",
                (guild_id, owner_id),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS n FROM rings WHERE guild_id = ? AND owner_id = ? AND tier = ?",
                (guild_id, owner_id, tier),
            ).fetchone()
        return row["n"]


def pick_ring_to_give(guild_id: int, owner_id: int, tier: str | None = None) -> sqlite3.Row | None:
    """The ring a proposal sends. With a tier named, the oldest ring of
    that tier; otherwise a shop-bought one first (its label starts
    clean with the proposer), then the oldest held."""
    conn = _connect()
    with _lock:
        if tier is not None:
            return conn.execute(
                "SELECT * FROM rings WHERE guild_id = ? AND owner_id = ? AND tier = ? "
                "ORDER BY id LIMIT 1",
                (guild_id, owner_id, tier),
            ).fetchone()
        return conn.execute(
            "SELECT * FROM rings WHERE guild_id = ? AND owner_id = ? "
            "ORDER BY (source_id IS NOT NULL), id LIMIT 1",
            (guild_id, owner_id),
        ).fetchone()


def transfer_ring(ring_id: int, new_owner_id: int, source_id: int) -> None:
    """Hand a ring over: the receiver's copy is labeled with the giver.
    The previous source is kept on the row so return_ring can restore
    the ring exactly if the handover is undone."""
    conn = _connect()
    with _lock:
        conn.execute(
            "UPDATE rings SET prev_source_id = source_id, source_id = ?, owner_id = ? WHERE id = ?",
            (source_id, new_owner_id, ring_id),
        )
        conn.commit()


def return_ring(ring_id: int, owner_id: int) -> None:
    """Undo a transfer: the ring goes back to its owner with the
    source label it carried before the transfer."""
    conn = _connect()
    with _lock:
        conn.execute(
            "UPDATE rings SET owner_id = ?, source_id = prev_source_id, prev_source_id = NULL "
            "WHERE id = ?",
            (owner_id, ring_id),
        )
        conn.commit()


def settle_ring(ring_id: int) -> None:
    """The handover is final (the wedding happened): forget the
    pre-transfer source; the giver's label stays."""
    conn = _connect()
    with _lock:
        conn.execute("UPDATE rings SET prev_source_id = NULL WHERE id = ?", (ring_id,))
        conn.commit()


# ---------- pickaxes (per-tier stacks with an active one's durability) ----------

def get_pickaxes(guild_id: int, user_id: int) -> list[sqlite3.Row]:
    """Every pickaxe stack the member holds, emptiest tiers included
    only while qty > 0 (rows are deleted when a stack runs out)."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM pickaxes WHERE guild_id = ? AND user_id = ? AND qty > 0",
            (guild_id, user_id),
        ).fetchall()


def add_pickaxe(guild_id: int, user_id: int, tier_id: str, durability: int) -> sqlite3.Row:
    """Add one pickaxe of a tier to the member's stack. A fresh stack
    starts with the new pickaxe in hand at full durability; adding to
    an existing stack leaves the in-hand one's remaining uses alone
    (the new one is a spare). Returns the post-state row."""
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT * FROM pickaxes WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
            (guild_id, user_id, tier_id),
        ).fetchone()
        if row is None:
            conn.execute(
                "INSERT INTO pickaxes (guild_id, user_id, tier_id, qty, active_uses) "
                "VALUES (?, ?, ?, 1, ?)",
                (guild_id, user_id, tier_id, durability),
            )
        else:
            conn.execute(
                "UPDATE pickaxes SET qty = qty + 1 WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
                (guild_id, user_id, tier_id),
            )
        conn.commit()
        return conn.execute(
            "SELECT * FROM pickaxes WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
            (guild_id, user_id, tier_id),
        ).fetchone()


def consume_pickaxe(guild_id: int, user_id: int, tier_id: str, durability: int) -> dict:
    """Spend one swing on the in-hand pickaxe of a tier. Returns the
    post-state: {"broke": whether that swing broke it, "qty": stack
    size left, "active_uses": the in-hand pickaxe's remaining uses —
    a fresh one from the same stack is taken up at full durability
    when the old one breaks and spares remain}."""
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT * FROM pickaxes WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
            (guild_id, user_id, tier_id),
        ).fetchone()
        if row is None or row["qty"] <= 0:
            return {"broke": False, "qty": 0, "active_uses": 0}
        uses = row["active_uses"] - 1
        if uses > 0:
            conn.execute(
                "UPDATE pickaxes SET active_uses = ? WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
                (uses, guild_id, user_id, tier_id),
            )
            conn.commit()
            return {"broke": False, "qty": row["qty"], "active_uses": uses}
        qty = row["qty"] - 1
        if qty > 0:
            conn.execute(
                "UPDATE pickaxes SET qty = ?, active_uses = ? "
                "WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
                (qty, durability, guild_id, user_id, tier_id),
            )
        else:
            conn.execute(
                "DELETE FROM pickaxes WHERE guild_id = ? AND user_id = ? AND tier_id = ?",
                (guild_id, user_id, tier_id),
            )
        conn.commit()
        return {"broke": True, "qty": qty, "active_uses": durability if qty > 0 else 0}


def bump_interact(guild_id: int, actor_id: int, target_id: int, action: str) -> int:
    """Record one interact use; returns the new running count for the
    (actor, target, action) triple."""
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO interact_counts (guild_id, actor_id, target_id, action, count) "
            "VALUES (?, ?, ?, ?, 1) "
            "ON CONFLICT (guild_id, actor_id, target_id, action) DO UPDATE SET count = count + 1",
            (guild_id, actor_id, target_id, action),
        )
        conn.commit()
        row = conn.execute(
            "SELECT count FROM interact_counts WHERE guild_id = ? AND actor_id = ? "
            "AND target_id = ? AND action = ?",
            (guild_id, actor_id, target_id, action),
        ).fetchone()
        return row["count"]


def interact_count(guild_id: int, actor_id: int, target_id: int, action: str) -> int:
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT count FROM interact_counts WHERE guild_id = ? AND actor_id = ? "
            "AND target_id = ? AND action = ?",
            (guild_id, actor_id, target_id, action),
        ).fetchone()
        return row["count"] if row else 0


# ---------- RPG add-on: characters, party, gear, state ----------

def rpg_get_state(guild_id: int, user_id: int) -> sqlite3.Row:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO rpg_state (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
        conn.commit()
        return conn.execute(
            "SELECT * FROM rpg_state WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchone()


def rpg_update_state(guild_id: int, user_id: int, **fields) -> None:
    if not fields:
        return
    rpg_get_state(guild_id, user_id)
    conn = _connect()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn.execute(
            f"UPDATE rpg_state SET {cols} WHERE guild_id = ? AND user_id = ?",
            (*fields.values(), guild_id, user_id),
        )
        conn.commit()


def rpg_create_character(guild_id: int, user_id: int, roster_id: str, class_id: str,
                         rarity: str, hp: float, is_main: bool = False) -> int:
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT INTO rpg_characters (guild_id, user_id, roster_id, class_id, rarity, "
            "hp, hp_at, is_main, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (guild_id, user_id, roster_id, class_id, rarity, hp, now(),
             1 if is_main else 0, now()),
        )
        conn.commit()
        return cur.lastrowid


def rpg_get_characters(guild_id: int, user_id: int) -> list[sqlite3.Row]:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_characters WHERE guild_id = ? AND user_id = ? "
            "ORDER BY is_main DESC, id",
            (guild_id, user_id),
        ).fetchall()


def rpg_get_character(character_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_characters WHERE id = ?", (character_id,),
        ).fetchone()


def rpg_find_character(guild_id: int, user_id: int, roster_id: str) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_characters WHERE guild_id = ? AND user_id = ? AND roster_id = ?",
            (guild_id, user_id, roster_id),
        ).fetchone()


def rpg_main_character(guild_id: int, user_id: int) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_characters WHERE guild_id = ? AND user_id = ? AND is_main = 1",
            (guild_id, user_id),
        ).fetchone()


def rpg_update_character(character_id: int, **fields) -> None:
    if not fields:
        return
    conn = _connect()
    cols = ", ".join(f"{k} = ?" for k in fields)
    with _lock:
        conn.execute(
            f"UPDATE rpg_characters SET {cols} WHERE id = ?",
            (*fields.values(), character_id),
        )
        conn.commit()


def rpg_get_party(guild_id: int, user_id: int) -> dict[int, int]:
    """slot (2 or 3) -> character_id for the player's chosen teammates."""
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT slot, character_id FROM rpg_party WHERE guild_id = ? AND user_id = ?",
            (guild_id, user_id),
        ).fetchall()
        return {r["slot"]: r["character_id"] for r in rows}


def rpg_set_party_slot(guild_id: int, user_id: int, slot: int, character_id: int) -> None:
    conn = _connect()
    with _lock:
        # a character fills one slot only — clear it from any other slot
        conn.execute(
            "DELETE FROM rpg_party WHERE guild_id = ? AND user_id = ? AND character_id = ?",
            (guild_id, user_id, character_id),
        )
        conn.execute(
            "INSERT OR REPLACE INTO rpg_party (guild_id, user_id, slot, character_id) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, user_id, slot, character_id),
        )
        conn.commit()


def rpg_clear_party_slot(guild_id: int, user_id: int, slot: int) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "DELETE FROM rpg_party WHERE guild_id = ? AND user_id = ? AND slot = ?",
            (guild_id, user_id, slot),
        )
        conn.commit()


def rpg_get_equipment(guild_id: int, user_id: int, character_id: int) -> dict[str, str]:
    """slot -> item_id for one character's worn gear."""
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT slot, item_id FROM rpg_equipment WHERE guild_id = ? AND user_id = ? "
            "AND character_id = ?",
            (guild_id, user_id, character_id),
        ).fetchall()
        return {r["slot"]: r["item_id"] for r in rows}


def rpg_set_equipment(guild_id: int, user_id: int, character_id: int, slot: str,
                      item_id: str | None) -> None:
    conn = _connect()
    with _lock:
        if item_id is None:
            conn.execute(
                "DELETE FROM rpg_equipment WHERE guild_id = ? AND user_id = ? "
                "AND character_id = ? AND slot = ?",
                (guild_id, user_id, character_id, slot),
            )
        else:
            conn.execute(
                "INSERT OR REPLACE INTO rpg_equipment (guild_id, user_id, character_id, slot, item_id) "
                "VALUES (?, ?, ?, ?, ?)",
                (guild_id, user_id, character_id, slot, item_id),
            )
        conn.commit()


def rpg_cooldown_until(guild_id: int, user_id: int, key: str) -> float:
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT until FROM rpg_cooldowns WHERE guild_id = ? AND user_id = ? AND key = ?",
            (guild_id, user_id, key),
        ).fetchone()
        return float(row["until"]) if row else 0.0


def rpg_set_cooldown(guild_id: int, user_id: int, key: str, until: float) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO rpg_cooldowns (guild_id, user_id, key, until) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, user_id, key, until),
        )
        conn.commit()


def rpg_add_kill(guild_id: int, user_id: int, batch: int, slot: int, n: int = 1) -> None:
    """Record monster kills per (rotation batch, template slot) — the
    rotation reskins names monthly, but kills are counted against the
    template slot and the batch they were earned in, never the skin."""
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO rpg_kills (guild_id, user_id, batch, slot, count) VALUES (?, ?, ?, ?, ?) "
            "ON CONFLICT (guild_id, user_id, batch, slot) DO UPDATE SET count = count + excluded.count",
            (guild_id, user_id, batch, slot, n),
        )
        conn.commit()


def rpg_kill_count(guild_id: int, user_id: int, batch: int | None = None,
                   slot: int | None = None) -> int:
    """Total kills, optionally narrowed to one batch and/or one slot."""
    conn = _connect()
    query = "SELECT COALESCE(SUM(count), 0) AS n FROM rpg_kills WHERE guild_id = ? AND user_id = ?"
    params: list = [guild_id, user_id]
    if batch is not None:
        query += " AND batch = ?"
        params.append(batch)
    if slot is not None:
        query += " AND slot = ?"
        params.append(slot)
    with _lock:
        row = conn.execute(query, params).fetchone()
        return int(row["n"])


def rpg_quest_losses(guild_id: int, user_id: int, rank: str) -> int:
    """Consecutive quest defeats at one rank: the fortune gate's pity
    count. A clear at the rank resets it to zero."""
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT losses FROM rpg_quest_streaks "
            "WHERE guild_id = ? AND user_id = ? AND rank = ?",
            (guild_id, user_id, rank),
        ).fetchone()
        return int(row["losses"]) if row else 0


def rpg_set_quest_losses(guild_id: int, user_id: int, rank: str, losses: int) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO rpg_quest_streaks (guild_id, user_id, rank, losses) "
            "VALUES (?, ?, ?, ?) ON CONFLICT (guild_id, user_id, rank) "
            "DO UPDATE SET losses = excluded.losses",
            (guild_id, user_id, rank, max(0, int(losses))),
        )
        conn.commit()


def rpg_boss_record(guild_id: int, user_id: int, boss_id: str) -> sqlite3.Row | None:
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_boss_kills WHERE guild_id = ? AND user_id = ? AND boss_id = ?",
            (guild_id, user_id, boss_id),
        ).fetchone()


def rpg_record_boss_kill(guild_id: int, user_id: int, boss_id: str) -> int:
    """Stamp a boss kill (also the boss's daily-cooldown clock).
    Returns the new lifetime kill count for that boss."""
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT INTO rpg_boss_kills (guild_id, user_id, boss_id, count, last_at) "
            "VALUES (?, ?, ?, 1, ?) "
            "ON CONFLICT (guild_id, user_id, boss_id) DO UPDATE SET count = count + 1, last_at = excluded.last_at",
            (guild_id, user_id, boss_id, now()),
        )
        conn.commit()
        row = conn.execute(
            "SELECT count FROM rpg_boss_kills WHERE guild_id = ? AND user_id = ? AND boss_id = ?",
            (guild_id, user_id, boss_id),
        ).fetchone()
        return int(row["count"])


def rpg_boss_last_at(guild_id: int, user_id: int, boss_id: str) -> float:
    row = rpg_boss_record(guild_id, user_id, boss_id)
    return float(row["last_at"]) if row else 0.0


def rpg_add_title(guild_id: int, user_id: int, title_id: str) -> bool:
    """Grant a title. Returns True only when newly earned."""
    conn = _connect()
    with _lock:
        cur = conn.execute(
            "INSERT OR IGNORE INTO rpg_titles (guild_id, user_id, title_id, earned_at) "
            "VALUES (?, ?, ?, ?)",
            (guild_id, user_id, title_id, now()),
        )
        conn.commit()
        return cur.rowcount > 0


def rpg_get_titles(guild_id: int, user_id: int) -> list[str]:
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT title_id FROM rpg_titles WHERE guild_id = ? AND user_id = ? ORDER BY earned_at",
            (guild_id, user_id),
        ).fetchall()
        return [r["title_id"] for r in rows]


def rpg_players(guild_id: int) -> list[int]:
    """Every user id holding at least one RPG character in a guild —
    the population the King's waves roll against."""
    conn = _connect()
    with _lock:
        rows = conn.execute(
            "SELECT DISTINCT user_id FROM rpg_characters WHERE guild_id = ?",
            (guild_id,),
        ).fetchall()
        return [row["user_id"] for row in rows]


def rpg_close_all_windows(guild_id: int) -> None:
    """End every open challenge window and lockout in a guild: the
    purge closes all gates' clocks at once (Amendment E), and the
    farm era's own cooldown takes over from there."""
    conn = _connect()
    with _lock:
        conn.execute(
            "UPDATE rpg_state SET dk_window_start = 0, dk_lockout_until = 0 "
            "WHERE guild_id = ?",
            (guild_id,),
        )
        conn.commit()


def rpg_server_get(guild_id: int, key: str) -> str | None:
    conn = _connect()
    with _lock:
        row = conn.execute(
            "SELECT value FROM rpg_server WHERE guild_id = ? AND key = ?",
            (guild_id, key),
        ).fetchone()
        return row["value"] if row else None


def rpg_server_set(guild_id: int, key: str, value: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO rpg_server (guild_id, key, value) VALUES (?, ?, ?)",
            (guild_id, key, value),
        )
        conn.commit()


def rpg_leaderboard(guild_id: int, limit: int = 10) -> list[sqlite3.Row]:
    """Top main characters by level, then XP progress."""
    conn = _connect()
    with _lock:
        return conn.execute(
            "SELECT * FROM rpg_characters WHERE guild_id = ? AND is_main = 1 "
            "ORDER BY level DESC, xp DESC, id LIMIT ?",
            (guild_id, limit),
        ).fetchall()
