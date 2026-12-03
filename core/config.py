"""Loads config.json (tunable economy numbers) and .env (the bot token)."""
import json
import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


def _load_env() -> None:
    env_file = ROOT / ".env"
    if env_file.exists():
        for line in env_file.read_text().splitlines():
            line = line.strip()
            if line and not line.startswith("#") and "=" in line:
                key, value = line.split("=", 1)
                os.environ.setdefault(key.strip(), value.strip())


_load_env()

with open(ROOT / "config.json") as f:
    CONFIG = json.load(f)

TOKEN = os.environ.get("DISCORD_TOKEN", "")
