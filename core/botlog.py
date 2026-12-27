"""Bot log — who used what from the bot (Theo's ask, 2026-12-11).

One bot_log table, five categories, prefix-tagged display lines:
[CMD] commands, [MOD] moderation, [ECO] economy, [ERR] errors,
[POLL] polls (create/reveal; voter history lives in poll_vote_log
and is read through /log only after a poll is revealed).
Price edits keep their own price_audit table.

Every write is failure-proof: a log error must never break the
command, movement, or handler being logged.
"""
import datetime

from core import db

CATEGORIES = ("commands", "moderation", "economy", "errors", "polls")
TAGS = {"commands": "[CMD]", "moderation": "[MOD]",
        "economy": "[ECO]", "errors": "[ERR]", "polls": "[POLL]"}


def log_event(category: str, guild_id, user_id=0, user_name: str = "",
              action: str = "", detail: str = "") -> None:
    """Record one event. Never raises."""
    try:
        if category not in TAGS:
            category = "errors"
        db.add_bot_log(int(guild_id or 0), category, int(user_id or 0),
                       str(user_name or "")[:64], str(action)[:128],
                       str(detail or "")[:512])
    except Exception:
        pass


def recent(guild_id: int, category: str, user_id: int | None = None,
           limit: int = 20) -> list:
    return db.bot_log_rows(guild_id, category, user_id=user_id,
                           limit=max(1, min(limit, 50)))


def format_row(row) -> str:
    """One display line: [TAG] time user action detail."""
    when = datetime.datetime.fromtimestamp(
        row["created_at"]).strftime("%m-%d %H:%M")
    who = row["user_name"] or (f"<@{row['user_id']}>" if row["user_id"]
                               else "system")
    line = f"{TAGS.get(row['category'], '[LOG]')} {when} {who} {row['action']}"
    if row["detail"]:
        line += f" — {row['detail']}"
    return line[:200]
