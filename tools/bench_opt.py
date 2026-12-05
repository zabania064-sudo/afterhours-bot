"""Optimization benchmark (not a test harness): times the hot paths on a
throwaway DB so Part B changes can be measured honestly.

Run:  .venv/bin/python tools/bench_opt.py
"""
import statistics
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from core import db  # noqa: E402

db.DB_PATH = Path(tempfile.mkdtemp()) / "bench.db"

G = 424242
N_USERS = 2000


def seed():
    conn = db._connect()
    with db._lock:
        for uid in range(1, N_USERS + 1):
            conn.execute(
                "INSERT OR IGNORE INTO users (guild_id, user_id, wallet, bank, xp, level, msg_count) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (G, uid, uid * 7 % 5000, uid * 13 % 9000, uid * 37 % 200000, uid % 40, uid * 3 % 4000),
            )
        conn.commit()


def timeit(label, fn, reps):
    samples = []
    for _ in range(3):
        start = time.perf_counter()
        fn(reps)
        samples.append((time.perf_counter() - start) / reps * 1000)
    print(f"{label:38s} {statistics.median(samples):8.3f} ms/op")


def main():
    seed()
    from core.prefix import is_command
    from core.settings import cfg_for

    timeit("db.get_user (existing row)", lambda n: [db.get_user(G, 7) for _ in range(n)], 500)
    timeit("db.get_overrides", lambda n: [db.get_overrides(G) for _ in range(n)], 500)
    timeit("settings.cfg_for", lambda n: [cfg_for(G) for _ in range(n)], 300)
    timeit("db.leaderboard xp limit 25", lambda n: [db.leaderboard(G, "xp", 25) for _ in range(n)], 300)

    def msg_path(n):
        for i in range(n):
            user = db.get_user(G, 100 + (i % 50))
            db.update(G, user["user_id"], msg_count=user["msg_count"] + 1)
    timeit("message path (get_user+update)", msg_path, 500)
    timeit("prefix.is_command (chat msg)",
           lambda n: [is_command("just a normal chat message here") for _ in range(n)], 2000)
    timeit("prefix.is_command (command)",
           lambda n: [is_command("ahc cf 200") for _ in range(n)], 2000)


if __name__ == "__main__":
    main()
