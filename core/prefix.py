"""Prefix command parsing ("ahc cf 200"), shared by the prefix cog and
the levels cog (which must not pay chat XP for command invocations).

Pure text in, pure data out — no Discord objects, so the parser is
unit-testable and both cogs agree on exactly what counts as a command.
"""

PREFIX = "ahc"

# Every accepted word -> the canonical command name. Canonical names and
# their long forms both work ("cf" and "coinflip"); dispatch lives in
# cogs/prefix.py, keyed by the canonical name.
COMMANDS = {
    "cf": "cf",
    "coinflip": "cf",
    "bj": "bj",
    "blackjack": "bj",
    "roulette": "roulette",
    "slots": "slots",
    "dice": "dice",
    "hl": "hl",
    "highlow": "hl",
    "mine": "mine",
    "bal": "bal",
    "balance": "bal",
    "daily": "daily",
    "weekly": "weekly",
    "work": "work",
    "pay": "pay",
    "transfer": "pay",
    "deposit": "deposit",
    "dep": "deposit",
    "withdraw": "withdraw",
    "wd": "withdraw",
    "fish": "fish",
    "mining": "mining",
    "inv": "inv",
    "inventory": "inv",
    "sell": "sell",
    "sellall": "sellall",
    "trade": "trade",
    "ttt": "ttt",
    "tictactoe": "ttt",
    "quiz": "quiz",
    "reaction": "reaction",
    "riddle": "riddle",
    "profile": "profile",
    "rank": "rank",
    "testlevel": "testlevel",
    "lb": "lb",
    "leaderboard": "lb",
    "missions": "missions",
    "ach": "ach",
    "achievements": "ach",
    "colors": "colors",
    "rep": "rep",
    "help": "help",
    "shop": "shop",
    "buy": "buy",
    "catalogue": "catalogue",
    "catalog": "catalogue",
    # phase 5 — marriage & family (member commands; staff stay slash-only)
    "marry": "marryrequest",
    "marryrequest": "marryrequest",
    "havechild": "havechild",
    "adopt": "adopt",
    "divorce": "divorcerequest",
    "divorcerequest": "divorcerequest",
    "familytree": "familytree",
    "tree": "familytree",
    "mergebank": "mergebank",
    "disown": "disown",
    "sibling": "sibling",
    "disownsibling": "disownsibling",
    # phase 6 — RPG (subcommands ride along as args: "ahc rpg quest e")
    "rpg": "rpg",
    # phase 5 — interact actions (canonical name == the word)
    "kiss": "kiss",
    "hug": "hug",
    "cuddle": "cuddle",
    "iloveu": "iloveu",
    "handhold": "handhold",
    "feed": "feed",
    "pat": "pat",
    "slap": "slap",
    "punch": "punch",
    "kick": "kick",
    "bonk": "bonk",
    "bite": "bite",
    "bully": "bully",
    "yeet": "yeet",
    "poke": "poke",
    "tickle": "tickle",
    "highfive": "highfive",
    "wave": "wave",
    "wink": "wink",
    "stare": "stare",
    "choke": "choke",
    "cry": "cry",
    "blush": "blush",
    "laugh": "laugh",
    "dance": "dance",
    "pout": "pout",
    "smug": "smug",
    "facepalm": "facepalm",
    "sleep": "sleep",
}


def parse(content: str) -> tuple[str, list[str]] | None:
    """Split a message into (command word, args), or None when the
    message is not a prefix invocation at all. The word is lowercased
    but NOT resolved to a canonical name — an unknown word still parses
    (the prefix cog stays silent for it; it just isn't a command)."""
    parts = content.strip().split()
    if len(parts) < 2 or parts[0].lower() != PREFIX:
        return None
    return parts[1].lower(), parts[2:]


def canonical(word: str) -> str | None:
    """The canonical command name for a word, or None if unknown."""
    return COMMANDS.get(word)


def is_command(content: str) -> bool:
    """True when the message invokes a KNOWN prefix command — the
    levels cog uses this to keep command spam out of the chat rewards."""
    parsed = parse(content)
    return parsed is not None and parsed[0] in COMMANDS
