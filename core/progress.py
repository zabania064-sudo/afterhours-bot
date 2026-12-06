"""Phase 3 progress engines: achievements and daily missions.

Both are driven off the users-table stats, so any cog can call in:
- check_achievements(guild_id, user_id) after anything that changes stats
- bump_missions(guild_id, user_id, kind) after a mission-relevant action
Each returns what was newly earned so the caller can announce it.
"""
import hashlib
import random
from datetime import datetime
from zoneinfo import ZoneInfo

from core import db
from core.config import CONFIG
from core.settings import cfg_for

TZ = ZoneInfo("Asia/Manila")  # the community's day boundary


def today() -> str:
    return datetime.now(TZ).strftime("%Y-%m-%d")


def stat_value(user, stat: str) -> int:
    if stat == "balance":
        from core import family
        return user["wallet"] + family.effective_bank(user["guild_id"], user["user_id"])
    return int(user[stat])


def check_achievements(guild_id: int, user_id: int) -> list[dict]:
    """Unlock every achievement whose target the user now meets.
    Returns the newly unlocked definitions (rewards already credited)."""
    user = db.get_user(guild_id, user_id)
    already = db.get_unlocked(guild_id, user_id)
    newly = []
    for ach in cfg_for(guild_id).get("achievements", []):
        if ach["id"] in already:
            continue
        if stat_value(user, ach["stat"]) >= ach["target"]:
            if db.unlock(guild_id, user_id, ach["id"]):
                db.add_wallet(guild_id, user_id, ach["reward"], earned=True)
                newly.append(ach)
    return newly


def unlock_suffix(newly: list[dict]) -> str:
    if not newly:
        return ""
    lines = [f"🏆 Achievement unlocked: **{a['name']}** (+{a['reward']:,} {CONFIG['currency_code']})" for a in newly]
    return "\n" + "\n".join(lines)


# ---------------- daily missions ----------------

def daily_missions(day: str | None = None, guild_id: int | None = None) -> list[dict]:
    """Three missions per day, the same for everyone, picked deterministically
    from the pool so no state has to be stored about the selection itself.
    With a guild, the pool is that server's effective config (its /edit
    reward overrides ride along); without one, the shipped pool."""
    cfg = cfg_for(guild_id) if guild_id is not None else CONFIG
    pool = cfg.get("missions", {}).get("pool", [])
    if len(pool) <= 3:
        return list(pool)
    seed = int(hashlib.md5((day or today()).encode()).hexdigest()[:8], 16)
    return random.Random(seed).sample(pool, 3)


def bump_missions(guild_id: int, user_id: int, kind: str, amount: int = 1) -> list[dict]:
    """Advance today's missions of the given kind. Returns missions completed
    by this bump (rewards already credited)."""
    day = today()
    completed = []
    for mission in daily_missions(day, guild_id):
        if mission["kind"] != kind:
            continue
        progress, was_done = db.bump_mission(guild_id, user_id, day, mission["id"], amount)
        if was_done:
            continue
        if progress >= mission["target"]:
            db.complete_mission(guild_id, user_id, day, mission["id"])
            db.add_wallet(guild_id, user_id, mission["reward"], earned=True)
            user = db.get_user(guild_id, user_id)
            db.update(guild_id, user_id, missions_done=user["missions_done"] + 1)
            completed.append(mission)
    return completed


def mission_suffix(completed: list[dict]) -> str:
    if not completed:
        return ""
    lines = [f"🗺️ Mission complete: **{m['name']}** (+{m['reward']:,} {CONFIG['currency_code']})" for m in completed]
    return "\n" + "\n".join(lines)
