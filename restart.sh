#!/bin/bash
# Restart the After Hours bot on this dev VM (kills the old process by exact
# venv-path match, starts a fresh one, prints the log head).
cd "$(dirname "$0")"
PID=$(pgrep -f "workspace/afterhours-bot/.venv/bin/python" | head -1)
# fall back to matching the interpreter + script from the process list
if [ -z "$PID" ]; then
  PID=$(pgrep -f "bin/python -u bot.py" | head -1)
fi
if [ -n "$PID" ]; then
  echo "killing old bot pid $PID"
  kill "$PID"
  sleep 2
fi
setsid nohup .venv/bin/python -u bot.py > bot.log 2>&1 < /dev/null &
sleep 9
cat bot.log
