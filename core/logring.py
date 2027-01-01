"""In-memory log ring buffer (Grimm, 2027-01-02): Wispbyte console
does not show internal logs, so /watchdog logs reads from here.
Staff-only surface; lines are operational, never member content."""
import time
from collections import deque

_ring = deque(maxlen=200)


def log(msg):
    line = f"{time.strftime('%H:%M:%S')} {msg}"
    _ring.append(line)
    print(line, flush=True)


def tail(n=30):
    return list(_ring)[-n:]
