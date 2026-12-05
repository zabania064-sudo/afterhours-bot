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
        _conn.commit()
    return _conn


def get_user(guild_id: int, user_id: int) -> sqlite3.Row:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR IGNORE INTO users (guild_id, user_id) VALUES (?, ?)",
            (guild_id, user_id),
        )
        conn.commit()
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
    return new_balance


def leaderboard(guild_id: int, column: str, limit: int = 10) -> list[sqlite3.Row]:
    allowed = {"wallet", "bank", "xp", "level", "total_earned", "rep", "total_won"}
    if column not in allowed:
        raise ValueError(f"bad leaderboard column: {column}")
    conn = _connect()
    with _lock:
        cur = conn.execute(
            f"SELECT * FROM users WHERE guild_id = ? ORDER BY {column} DESC, wallet + bank DESC LIMIT ?",
            (guild_id, limit),
        )
        return cur.fetchall()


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


def get_overrides(guild_id: int) -> dict[str, str]:
    conn = _connect()
    with _lock:
        rows = conn.execute("SELECT key, value FROM settings WHERE guild_id = ?", (guild_id,)).fetchall()
        return {r["key"]: r["value"] for r in rows}


def set_override(guild_id: int, key: str, value: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute(
            "INSERT OR REPLACE INTO settings (guild_id, key, value) VALUES (?, ?, ?)",
            (guild_id, key, value),
        )
        conn.commit()


def clear_override(guild_id: int, key: str) -> None:
    conn = _connect()
    with _lock:
        conn.execute("DELETE FROM settings WHERE guild_id = ? AND key = ?", (guild_id, key))
        conn.commit()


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
